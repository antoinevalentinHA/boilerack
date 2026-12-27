"""Generic transactional engine.

Orchestrates the contractual sequence for each command: validation, expiry,
identifier reservation, publication of `accepted`, write through the transport,
confirmation by read-back, terminal verdict, caching, and neutralisation of
duplicates. It knows no real transport: it only talks to the C2 interfaces
(`Clock`, `VClient`, `MqttClient`).

Two distinct phases, to stay deterministic and free of real waiting:

- `submit(message)`: admission. Decodes, validates, deduplicates, checks the
  bounded queue, reserves the identifier and publishes `accepted`. Never writes.
- `process_next()`: execution. Dequeues an admitted command, re-checks expiry,
  writes once, confirms by read-back, concludes.

This separation lets a test expire a command while it waits in the queue,
between admission and execution.

Doctrine applied:

- "The core never assumes that a command succeeded. Only a matching read-back
  allows `applied` to be emitted."
- Transport boundary (decisions 1.a / 1.b): only `DAEMON_UNREACHABLE` proves
  that no write was emitted (`bridge_unavailable`); `UNKNOWN_COMMAND` is a
  permanent fault (`unsupported_command`); `TIMEOUT`, `UNUSABLE_OUTPUT`,
  `TRANSPORT_ERROR` -- and any unforeseen status -- may have emitted the write
  -> never `bridge_unavailable`, but a read-back, then `applied`/`timeout`.
  Only a status explicitly shown to mean "not emitted" may yield
  `bridge_unavailable`.
- Publication of `accepted` (decision 2, fail-closed): if publishing the
  `accepted` ACK is known to have failed before the write, the command is not
  executed.
- A publication failure never turns a command into a success; the verdict is
  decided by the physical fact, and MQTT delivery is a separate fact, with no
  automatic retry.
- Guaranteed conclusion: every admitted transaction (identifier reserved in
  `in_flight`) produces a terminal verdict, caches it before any publication,
  and releases `in_flight`. No transport exception abandons a transaction in
  flight. The boundary before/after invoking the write is explicit
  (`write_invoked`), never inferred from an exception.
"""

from __future__ import annotations

import logging

from boilerack.clock import Clock
from boilerack.core.ack import Ack, Reason, ack_to_json
from boilerack.core.command import extract_request_id, is_canonical_uuid4
from boilerack.core.dedup import (
    DEFAULT_TERMINAL_TTL_SECONDS,
    InFlightRegistry,
    TerminalCache,
)
from boilerack.core.profile import CommandSpec, Profile
from boilerack.core.validation import Rejection, ValidatedCommand, validate
from boilerack.bounded_queue import BoundedQueue, QueueEmpty
from boilerack.transport.mqtt import Message, MqttClient, PublishHandle
from boilerack.transport.vclient import TransportStatus, VClient

# Minimal observability (C4): the conservative `except Exception` clauses below
# turn an error into a cautious verdict without ever fabricating a success. They
# are made visible through `logging`, without changing any verdict. No secret and
# no full payload is logged: only `request_id`, role, step and exception type.
# Logging can be captured in tests (`caplog`).
logger = logging.getLogger(__name__)

# Write statuses that prove, in a typed way, that no write was emitted. They
# alone allow `bridge_unavailable`. Any other known status (`OK`, `TIMEOUT`,
# `UNUSABLE_OUTPUT`, `TRANSPORT_ERROR`), or an unforeseen one, is treated as
# "possibly emitted": read-back, then `applied`/`timeout`.
_PROVEN_NOT_EMITTED = frozenset({TransportStatus.DAEMON_UNREACHABLE})

# Statuses explicitly mapped as "possibly emitted". Kept for documentation: the
# code does not rely on this set to decide (a status missing from it is treated as
# possibly emitted), so that a future status never falls into "not emitted" by
# default.
_MAYBE_EMITTED = frozenset(
    {
        TransportStatus.OK,
        TransportStatus.TIMEOUT,
        TransportStatus.UNUSABLE_OUTPUT,
        TransportStatus.TRANSPORT_ERROR,
    }
)

DEFAULT_QUEUE_CAPACITY = 16
DEFAULT_CONFIRM_BUDGET_SECONDS = 5.0
DEFAULT_CONFIRM_INTERVAL_SECONDS = 0.5
DEFAULT_ACK_TOPIC_PREFIX = "boilerack/ack"
_UNKNOWN_ROLE_TOPIC = "_unknown"

# Longest unvalidated `role` used as a topic segment. Brokers limit both the length
# and the number of levels (200 for Mosquitto).
_ROLE_TOPIC_MAX = 64

_ACK_QOS = 1
_ACK_RETAIN = False


class TransactionalCore:
    """Transactional core, driven by a declarative profile."""

    def __init__(
        self,
        *,
        clock: Clock,
        vclient: VClient,
        mqtt: MqttClient,
        profile: Profile,
        queue_capacity: int = DEFAULT_QUEUE_CAPACITY,
        confirm_budget_s: float = DEFAULT_CONFIRM_BUDGET_SECONDS,
        confirm_interval_s: float = DEFAULT_CONFIRM_INTERVAL_SECONDS,
        terminal_ttl_s: float = DEFAULT_TERMINAL_TTL_SECONDS,
        ack_topic_prefix: str = DEFAULT_ACK_TOPIC_PREFIX,
    ) -> None:
        if confirm_budget_s < 0:
            raise ValueError("confirm_budget_s must be >= 0.")
        if confirm_interval_s <= 0:
            raise ValueError("confirm_interval_s must be > 0.")
        self._clock = clock
        self._vclient = vclient
        self._mqtt = mqtt
        self._profile = profile
        self._queue: BoundedQueue[ValidatedCommand] = BoundedQueue(queue_capacity)
        self._in_flight = InFlightRegistry()
        self._terminal = TerminalCache(clock, terminal_ttl_s)
        self._confirm_budget_s = float(confirm_budget_s)
        self._confirm_interval_s = float(confirm_interval_s)
        self._ack_prefix = ack_topic_prefix

    # -- MQTT input seam ----------------------------------------------------

    def attach(self, mqtt: MqttClient | None = None) -> None:
        """Register `submit` as the incoming message handler.

        The input path stays minimal: each `Message` received is submitted for
        admission. Driving execution (`process_next`) remains explicit.
        """
        target = mqtt if mqtt is not None else self._mqtt
        # `submit` returns `Ack | None` where `MessageHandler` is typed
        # `Callable[[Message], None]`: the mismatch is deliberate. W1 §11.4 forbids
        # touching it -- "MUST NOT change the signature of `MessageHandler` to
        # retrieve it" -- since the transport ignores the returned value and the
        # acknowledgement travels over MQTT, never through a call's return value.
        target.set_message_handler(self.submit)  # type: ignore[arg-type]

    # -- admission -----------------------------------------------------------

    def submit(self, message: Message) -> Ack | None:
        """Admit (or reject) a command. Never writes.

        Returns the immediate ACK (`accepted` or a terminal rejection), the replayed
        verdict for an already concluded duplicate, or `None` for a duplicate still
        in flight.
        """
        payload = message.payload
        request_id = extract_request_id(payload)
        canonical = is_canonical_uuid4(request_id)

        # Deduplication applies only to a canonical request_id: without one, there
        # is no stable identity to deduplicate on.
        if canonical:
            replayed = self._terminal.get(request_id)
            if replayed is not None:
                # Replay the terminal verdict without re-executing. Best-effort
                # publication: the verdict is already cached, so an MQTT failure
                # neither loses it nor raises an exception.
                self._publish_terminal(replayed, self._topic_role(payload))
                return replayed
            if self._in_flight.contains(request_id):
                # In-flight duplicate: no second execution, no new `accepted`; the
                # verdict of the initial transaction is enough.
                return None

        result = validate(payload, self._profile, self._clock.now())

        if isinstance(result, Rejection):
            # Rejected at admission: no `in_flight` entry was reserved. Cache the
            # verdict (if canonical) before the best-effort publication.
            ack = Ack.rejected(request_id, result.reason)
            if canonical:
                self._terminal.put(request_id, ack)
            self._publish_terminal(ack, self._topic_role(payload))
            return ack

        return self._admit(result)

    def _admit(self, validated: ValidatedCommand) -> Ack:
        request_id = validated.command.request_id
        role = validated.spec.role

        # Saturation: do not reserve the identifier, and send no `accepted`.
        # `queue_full` is a terminal verdict, cached like any other.
        if self._queue.depth >= self._queue.capacity:
            return self._conclude(
                request_id, Ack.rejected(request_id, Reason.QUEUE_FULL), role
            )

        # Room available: reserve, publish `accepted`, then enqueue. From the
        # reservation on, every exit path goes through a terminal verdict and the
        # release of `in_flight`: the `try/except` guarantees that a transport
        # exception (e.g. MQTT unreachable while publishing `accepted`) never
        # leaves the identifier stuck in flight.
        self._in_flight.reserve(request_id)
        try:
            accepted = Ack.accepted(request_id)
            handle = self._publish_ack(accepted, role)

            # Decision 2 (fail-closed): `accepted` is known to have failed before
            # the write. A handle that is merely requested (neither confirmed nor
            # failed) is not a failure: we do not block waiting for the PUBACK.
            if handle is not None and handle.failed:
                return self._conclude(
                    request_id,
                    Ack.rejected(request_id, Reason.BRIDGE_UNAVAILABLE),
                    role,
                )

            self._queue.put(validated)
            return accepted
        except Exception as exc:
            # Exception after reservation but before any write invocation
            # (enqueuing writes nothing): the command is not executed. Fail-closed
            # verdict, `in_flight` released, no physical write.
            logger.warning(
                "exception during admission after reservation, fail-closed "
                "bridge_unavailable request_id=%s role=%s exc=%s",
                request_id,
                role,
                type(exc).__name__,
            )
            return self._conclude(
                request_id,
                Ack.rejected(request_id, Reason.BRIDGE_UNAVAILABLE),
                role,
            )

    # -- execution -----------------------------------------------------------

    def process_next(self) -> Ack | None:
        """Execute the next admitted command; return `None` if the queue is empty."""
        try:
            validated = self._queue.get()
        except QueueEmpty:
            return None

        request_id = validated.command.request_id
        role = validated.spec.role

        # `_run_transaction` never raises: it always returns a terminal verdict,
        # even on a transport exception. The conclusion (cache + release of
        # `in_flight` + best-effort publication) is centralised here.
        verdict = self._run_transaction(validated)
        return self._conclude(request_id, verdict, role)

    def drain(self) -> list[Ack]:
        """Execute all pending admitted commands, in FIFO order."""
        verdicts: list[Ack] = []
        while True:
            ack = self.process_next()
            if ack is None:
                break
            verdicts.append(ack)
        return verdicts

    def _run_transaction(self, validated: ValidatedCommand) -> Ack:
        """Run an admitted transaction and always return a terminal verdict.

        Never raises: any transport exception is converted into a verdict,
        according to the explicit `write_invoked` boundary:

        - exception before the write is invoked -> `bridge_unavailable` (not
          emitted);
        - exception from the invocation on (write or confirmation) -> the write is
          considered possibly emitted: confirmation is attempted, giving `applied`
          if it confirms, otherwise `timeout`.

        Exactly one write invocation per transaction, never a retry.
        """
        request_id = validated.command.request_id
        spec = validated.spec

        # Re-check expiry immediately before the write. No write has been invoked
        # yet: a command that has expired here is rejected.
        if self._clock.now() >= validated.command.expires_at:
            return Ack.rejected(request_id, Reason.EXPIRED)

        assert spec.write is not None  # guaranteed: a read-only role is rejected

        write_invoked = False
        try:
            write_command = spec.write
            write_value = float(validated.target)
            # --- BOUNDARY: anything below may have reached the boiler.
            write_invoked = True
            write = self._vclient.write(write_command, write_value)
            status = write.status

            if status in _PROVEN_NOT_EMITTED:
                # Typed proof that no write was emitted.
                return Ack.rejected(request_id, Reason.BRIDGE_UNAVAILABLE)
            if status is TransportStatus.UNKNOWN_COMMAND:
                # Permanent fault: declared command not recognised by the transport.
                return Ack.rejected(request_id, Reason.UNSUPPORTED_COMMAND)
            # Any other known status (`OK`, `TIMEOUT`, `UNUSABLE_OUTPUT`,
            # `TRANSPORT_ERROR`), or an unforeseen one: possibly emitted ->
            # read-back. The absence of a write is never assumed by default.
            return self._confirm(validated)
        except Exception as exc:
            if not write_invoked:
                # Exception before the write was invoked: nothing was emitted.
                logger.warning(
                    "exception before write invocation, not emitted -> "
                    "bridge_unavailable request_id=%s role=%s exc=%s",
                    request_id,
                    spec.role,
                    type(exc).__name__,
                )
                return Ack.rejected(request_id, Reason.BRIDGE_UNAVAILABLE)
            # Exception from the invocation on: the write may have been emitted.
            # Do not replay it; attempt a confirmation. If even the confirmation
            # fails, the verdict is `timeout` (never `bridge_unavailable`).
            logger.warning(
                "exception from write invocation onwards (possibly "
                "emitted), attempting confirmation request_id=%s role=%s exc=%s",
                request_id,
                spec.role,
                type(exc).__name__,
            )
            try:
                return self._confirm(validated)
            except Exception as exc2:
                logger.warning(
                    "confirmation failed after write exception -> timeout "
                    "request_id=%s role=%s exc=%s",
                    request_id,
                    spec.role,
                    type(exc2).__name__,
                )
                return Ack.timeout(request_id)

    def _confirm(self, validated: ValidatedCommand) -> Ack:
        request_id = validated.command.request_id
        spec = validated.spec
        target = validated.target

        deadline = self._clock.monotonic() + self._confirm_budget_s
        while True:
            try:
                read = self._vclient.read(spec.read)
                # Hardened `ReadResult`: OK implies a finite value; a non-OK read
                # (including NaN/unusable output) confirms nothing.
                confirmed = read.ok and _confirms(
                    read.value, target, spec.confirm_tolerance, spec
                )
            except Exception as exc:
                # A failing read confirms nothing: do not abandon confirmation,
                # exhaust the budget before concluding `timeout`.
                logger.warning(
                    "confirmation read failed (confirms nothing) "
                    "request_id=%s role=%s exc=%s",
                    request_id,
                    spec.role,
                    type(exc).__name__,
                )
                confirmed = False
            if confirmed:
                return Ack.applied(request_id)
            if self._clock.monotonic() >= deadline:
                return Ack.timeout(request_id)
            self._clock.sleep(self._confirm_interval_s)

    # -- conclusion and publication -----------------------------------------

    def _conclude(self, request_id: str, verdict: Ack, role: str) -> Ack:
        """Conclude a transaction: cache before publishing, release `in_flight`.

        The verdict is decided by the physical fact. It is stored and the
        identifier released before any publication attempt: a failed MQTT delivery
        -- known failure or exception -- neither changes nor loses the verdict, and
        is never retried (no MQTT retry in v1).

        `in_flight.release` is a `discard`: calling it for an identifier that was
        not reserved (`queue_full` rejection) is a no-op without side effects.

        Invariant (C3 cross-check, theoretical reservation): with the current
        in-memory implementations, `terminal_cache.put` (the verdict is always
        terminal here) and `in_flight.release` (`set.discard`) do not raise. This
        flow is therefore not wrapped in a `try/except`, which could hide internal
        corruption of the cache. An exception raised here would be a programming
        error, to be handled as such, not absorbed.
        """
        self._terminal.put(request_id, verdict)
        self._in_flight.release(request_id)
        self._publish_terminal(verdict, role)
        return verdict

    def _publish_terminal(self, ack: Ack, role: str) -> None:
        """Publish a terminal verdict, best effort: any error is absorbed.

        The verdict is already cached before this call: neither a known publication
        failure nor a transport exception may lose it or propagate to the
        requester.
        """
        # One line per verdict, for the operator. Values coming from the message go through
        # %r, so that they cannot forge a log line, and are truncated.
        logger.info(
            "verdict request_id=%.80r role=%.80r status=%s reason=%s",
            ack.request_id,
            role,
            ack.status.value,
            ack.reason.value if ack.reason is not None else "none",
        )
        try:
            self._publish_ack(ack, role)
        except Exception as exc:
            # Verdict already cached: a failed publication neither loses it nor
            # propagates. Make it visible without changing the verdict.
            logger.warning(
                "best-effort terminal publication failed, verdict kept "
                "request_id=%.80r role=%.80r exc=%s",
                ack.request_id,
                role,
                type(exc).__name__,
            )

    def _publish_ack(self, ack: Ack, role: str) -> PublishHandle:
        topic = f"{self._ack_prefix}/{role}"
        return self._mqtt.publish(
            topic, ack_to_json(ack), qos=_ACK_QOS, retain=_ACK_RETAIN
        )

    def _topic_role(self, payload: bytes) -> str:
        """Derive the topic role from the payload, for a rejection ACK.

        Uses the `role` field if it can be a topic segment, otherwise a neutral
        bucket: a form rejection may not expose any valid role.

        The field is not validated at this point. A broker closes the connection of
        a client publishing a topic with a control character or too many levels; the
        QoS 1 message would then be sent again at each reconnection, keeping the
        bridge offline for good. A wildcard is refused by Paho, which would leave the
        requester without a verdict.
        """
        from boilerack.core.command import decode_payload, CommandFormError

        try:
            obj = decode_payload(payload)
        except CommandFormError:
            return _UNKNOWN_ROLE_TOPIC
        role = obj.get("role")
        if (
            not isinstance(role, str)
            or not 0 < len(role) <= _ROLE_TOPIC_MAX
            or not role.isprintable()
            or "+" in role
            or "#" in role
        ):
            return _UNKNOWN_ROLE_TOPIC
        return role

    # -- inspection ----------------------------------------------------------

    @property
    def queue_depth(self) -> int:
        return self._queue.depth

    @property
    def max_queue_depth(self) -> int:
        return self._queue.max_depth_observed

    @property
    def in_flight_count(self) -> int:
        return len(self._in_flight)

    @property
    def terminal_cache_size(self) -> int:
        return len(self._terminal)

    def purge_terminal_cache(self) -> int:
        return self._terminal.purge()


def _confirms(
    read_value: float | None, target: float, tolerance: float, spec: CommandSpec
) -> bool:
    """Return true if the value read back confirms the target, by role type.

    - integer: exact equality (`read == target`);
    - float: `abs(read - target) <= confirm_tolerance`.

    `read_value` is finite by construction (OK `ReadResult`). The comparison
    applies no clamping and no default value.
    """
    from boilerack.core.profile import ValueType

    if read_value is None:
        return False
    if spec.type is ValueType.INTEGER:
        return read_value == target
    return abs(read_value - target) <= tolerance
