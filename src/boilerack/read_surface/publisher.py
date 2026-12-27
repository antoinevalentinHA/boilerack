"""Publisher of the MQTT read surface (lots C7-C3A and C7-C3B).

Implements:

- **§5**: will, `online` on connection, `offline` before a clean disconnection
  (C7-C3A);
- **§7.3 row 1** and **§8.2**: startup state and snapshot (C7-C3A);
- **§4.4, §4.5, §4.6**: reading of due measurements, scalar publication after
  success, per-measurement ordering (C7-C3B);
- **§7.2, §7.4**: per-measurement deadlines, periodic snapshot republication
  (C7-C3B);
- **§8.2**: cycle completion and derivation of `chain` (C7-C3B);
- **§9**: heartbeat, a `SHOULD`, can be disabled (C7-C3B).

Ownership of the connection cycle
    The MQTT client and the reader are **injected**, never constructed here: this
    component is not a composition root. It does own the `connect()` / `disconnect()`
    cycle, and has to: the will must be set at connection time, and its topic derives
    from the read surface prefix. Leaving the connection to the caller would make the
    guarantee conventional instead of structural.

No loop, no thread, no sleep
    The caller drives: it queries `due_at()` to know when to come back, then calls
    `run_due()`. There is no `run_forever()`, internal scheduler, signal handling or
    composition root here: all of that belongs to the program, not to this component.

The scalar value is ephemeral
    It goes from the `ReadResult` to the payload without ever entering the state:

        read -> scalar publication -> state projection -> snapshot

    The state is a projection of outcomes. Neither `value`, `raw` nor `detail` is
    retained.

Reconnection
    This component implements no reconnection policy, and the C7 contract defines none:
    §15.5 lists the broker's session policy among the unknowns. After an unexpected
    disconnection, the broker publishes the will and the retained `bridge/online` topic
    becomes `offline`. If the client then reconnects on its own, the connection
    notification (C11) arms a presence recovery, and the next `run_due()` republishes
    `online`.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Final, Protocol, Sequence

from boilerack.clock import Clock
from boilerack.read_surface.config import ReadSurfaceConfig
from boilerack.read_surface.measurements import (
    V1_MEASUREMENTS,
    MeasurementSpec,
    apply_projection,
    check_snapshot_period,
)
from boilerack.read_surface.payload import format_scalar
from boilerack.read_surface.snapshot import build_snapshot, snapshot_to_json
from boilerack.read_surface.state import ReadSurfaceState, complete_cycle, record_result
from boilerack.read_surface.topics import build_topic
from boilerack.connection_state import ConnectionState
from boilerack.transport.mqtt import MqttWill, PresenceMqttClient
from boilerack.transport.vclient import ReadResult, TransportStatus

__all__ = ["MeasurementReader", "ReadSurfacePublisher"]

#: Contractual suffixes used here (§11). A test checks that they belong to the closed
#: authority `V1_SUFFIXES`, which rules out any drift between these strings and the
#: ratified surface.
_ONLINE_SUFFIX: Final = "bridge/online"
_STATUS_SUFFIX: Final = "bridge/telemetry_status"
_HEARTBEAT_SUFFIX: Final = "bridge/heartbeat"

#: §4.4, §5 and §6.1: presence, telemetry and snapshot at QoS 1, retained.
_QOS: Final = 1
_RETAIN: Final = True

#: §9: the heartbeat is at QoS 0 and **not retained**.
_HEARTBEAT_QOS: Final = 0
_HEARTBEAT_RETAIN: Final = False

_ONLINE: Final = b"online"
_OFFLINE: Final = b"offline"

#: RFC 3339 UTC form with a `Z` suffix, identical to the snapshot's (§6.4). A test
#: checks that the heartbeat and the snapshot produce the same `ts` for the same
#: instant, which rules out any drift between the two formatters.
_TS_FORMAT: Final = "%Y-%m-%dT%H:%M:%SZ"

#: Error group messages. Not contractual: only the preservation of the original
#: exceptions matters.
_STOP_FAILED: Final = "clean MQTT shutdown failed"
_CYCLE_FAILED: Final = "MQTT publication failures during the cycle"


class MeasurementReader(Protocol):
    """The read boundary the publisher needs, and nothing more.

    Why a narrow protocol rather than an existing type:

    - `boilerack.transport.vclient.VClient` requires `read` **and** `write`, and C6
      established that its reader must not satisfy it. Annotating it that way would be
      wrong;
    - `boilerack.adapters.vclient_cli.VClientCliReader` is a concrete adapter class.
      Importing it would make `read_surface` depend on `adapters`, and would load
      `subprocess` transitively.

    Structural typing solves both: `VClientCliReader` satisfies this protocol without
    any import linking them.
    """

    def read(self, command: str) -> ReadResult:
        ...


class ReadSurfacePublisher:
    """Presence, reading of due measurements and publications of the v1 surface.

    Only publishes suffixes of the v1 surface (§11): the measurements, `bridge/online`,
    `bridge/telemetry_status` and, if enabled, `bridge/heartbeat`. Any other topic would
    be forbidden.
    """

    def __init__(
        self,
        mqtt: PresenceMqttClient,
        clock: Clock,
        connection: ConnectionState,
        reader: MeasurementReader | None = None,
        specs: Sequence[MeasurementSpec] = V1_MEASUREMENTS,
        config: ReadSurfaceConfig | None = None,
        announcements: Sequence[tuple[str, bytes]] = (),
    ) -> None:
        # `config=None` followed by internal construction, rather than an instance as
        # default value: the dataclass is frozen, so sharing would be safe, but building
        # it here avoids any work at module import and makes the "no configuration
        # supplied" case explicit.
        self._mqtt = mqtt
        self._clock = clock
        self._connection = connection
        self._reader = reader
        self._specs: tuple[MeasurementSpec, ...] = tuple(specs)
        self._config = config if config is not None else ReadSurfaceConfig()
        # Opt-in `(topic, payload)` pairs describing the surface to a third party, such as
        # MQTT Discovery. Opaque here, and empty by default: the contract's topics are then
        # the only ones published.
        self._announcements = tuple(announcements)

        # §7.4: republication must not exceed freshness. This check depends on the specs
        # actually injected, so it cannot live in the configuration alone. The rule is
        # delegated to `check_snapshot_period` so that it exists in one place only: a
        # caller validating a configuration before construction calls the same authority.
        check_snapshot_period(self._specs, self._config.snapshot_period_s)

        self._online_topic = build_topic(self._config.prefix, _ONLINE_SUFFIX)
        self._status_topic = build_topic(self._config.prefix, _STATUS_SUFFIX)
        self._heartbeat_topic = build_topic(self._config.prefix, _HEARTBEAT_SUFFIX)
        self._scalar_topics = {
            spec.role: build_topic(self._config.prefix, spec.suffix)
            for spec in self._specs
        }

        # The state is initialised at construction, not in `start()`: its lifetime is that
        # of the component, not of a connection. A later `start()` republishes the current
        # state without resetting it.
        self._state = ReadSurfaceState.initial(self._specs)
        self._started = False

        # Monotonic deadlines, set by `start()`.
        self._next_due: dict[str, float] = {}
        self._next_snapshot_due: float | None = None
        self._next_heartbeat_due: float | None = None

        # C11: the notification capability is required, never probed. The call is direct:
        # a client lacking it makes construction fail visibly. No `hasattr`, no fallback:
        # tolerating its absence would mean shipping a surface that claims to honour C7-B
        # §5 without being able to. Pure registration: no I/O here, and placed after
        # validation so as not to leave a callback wired to a publisher whose construction
        # fails.
        self._mqtt.set_connection_handler(self._connection.notify)

    # -- inspection ----------------------------------------------------------

    @property
    def state(self) -> ReadSurfaceState:
        """Current read state (C7-C2)."""
        return self._state

    @property
    def online_topic(self) -> str:
        return self._online_topic

    @property
    def status_topic(self) -> str:
        return self._status_topic

    @property
    def heartbeat_topic(self) -> str:
        return self._heartbeat_topic

    @property
    def started(self) -> bool:
        return self._started

    # -- lifecycle -----------------------------------------------------------

    def will(self) -> MqttWill:
        """Session will: `offline` retained on the presence topic (§5)."""
        return MqttWill(
            topic=self._online_topic, payload=_OFFLINE, qos=_QOS, retain=_RETAIN
        )

    def start(self) -> None:
        """Connect with a will, announce presence, publish the initial snapshot.

        Sequence, in this exact order:

        1. `connect(will=…)`: the will is set before the connection opens;
        2. `online` on `<prefix>/bridge/online`, QoS 1, retained (§5);
        3. initial snapshot on `<prefix>/bridge/telemetry_status`, QoS 1, retained.
           §7.3: "After startup, before the first read: no scalar publication; snapshot
           published with `has_value: false`, `fresh: false`, `last_result: null`";
           The announcements, if any were injected (none by default), follow it;
        4. **deadlines set**: all measurements become due immediately, the snapshot and
           the heartbeat are scheduled at `+ period`.

        Initial deadlines are an implementation decision, not a clause: the contract does
        not say when the first read must take place. Making measurements due immediately is
        the most faithful reading: §7.3 requires the initial snapshot to precede any read,
        which it does, and nothing requires waiting a whole period before the first data.
        Startup is the first wake-up.

        No heartbeat is published here: §9 does not require it, and publishing one would
        suggest a liveness that nothing has established yet.

        On failure: if a publication raises, the exception propagates as is, with no
        translation, no new taxonomy and no compensation outside the contract. The
        lifecycle flag is set as soon as the connection is established, before the
        publications: the client is then really connected, and `stop()` can still be called
        to close it cleanly. Deadlines are only set after the publications, so an
        interrupted `start()` leaves no half-armed deadlines.
        """
        if self._started:
            raise RuntimeError("start() has already been called: inconsistent lifecycle")

        # C11 §8.3: baseline set before the connection opens, not after the publications.
        # At this point no call has been made to the transport, so no callback is possible:
        # the placement is safe by construction, not by timing. Setting the baseline later
        # would overwrite a CONNACK failure already observed, and the following success would
        # no longer be a transition: the recovery would be lost.
        self._connection.mark_connected()

        self._mqtt.connect(will=self.will())
        # The client is connected: the lifecycle state reflects reality, even if a
        # publication fails right after.
        self._started = True

        self._publish(self._online_topic, _ONLINE)
        self._publish(self._status_topic, self._snapshot_bytes())
        for topic, payload in self._announcements:
            self._publish(topic, payload)

        now_mono = self._clock.monotonic()
        self._next_due = {spec.role: now_mono for spec in self._specs}
        self._next_snapshot_due = now_mono + self._config.snapshot_period_s
        self._next_heartbeat_due = (
            now_mono + self._config.heartbeat_period_s
            if self._config.heartbeat_period_s is not None
            else None
        )

    def stop(self) -> None:
        """Announce absence, then close the connection (§5).

        The explicit announcement is not redundant with the will: the MQTT protocol does not
        emit the will on a clean disconnection. The two mechanisms cover disjoint cases.

        `disconnect()` is always attempted, even if the announcement fails.

        Four outcomes, all explicit:

        | announcement | disconnection | what propagates |
        |---|---|---|
        | OK | OK | nothing |
        | failed | OK | the publication error, unchanged |
        | OK | failed | the disconnection error, unchanged |
        | failed | failed | an `ExceptionGroup` carrying **both**, in this order |

        The last case is why `finally` alone is not enough: Python semantics would let the
        disconnection error mask the announcement error, and real information would be lost.
        The original exceptions are kept as is: no conversion, no new business taxonomy, no
        additional attempt.

        Only `Exception` is caught, never `BaseException`: `KeyboardInterrupt`, `SystemExit`
        and `GeneratorExit` express control flow, not a shutdown failure. They propagate
        immediately and unchanged, without being grouped and without disconnection being
        attempted: an interruption must not be delayed for cleanup.

        This deliberately diverges from `engine._publish_terminal`, which absorbs any
        publication error. The situation differs: the engine protects a verdict already in
        cache, which a failed publication must neither lose nor propagate. Here there is no
        verdict to protect, and silencing the failure would suggest that the departure was
        announced.

        Deadlines are forgotten: they belong to a session, not to the component. The read
        state survives: a later `start()` republishes it without resetting it.
        """
        if not self._started:
            raise RuntimeError("stop() called without a prior start()")

        self._started = False
        self._next_due = {}
        self._next_snapshot_due = None
        self._next_heartbeat_due = None
        # C11: no pending recovery survives shutdown. Disarmed explicitly rather than
        # inferred from a disconnection notification: the transport is not required to emit
        # one for a voluntary `disconnect()`, and shutdown safety must not depend on any
        # callback.
        self._connection.disarm()

        announcement: Exception | None = None
        try:
            self._publish(self._online_topic, _OFFLINE)
        except Exception as exc:  # broad but not blind: kept, never absorbed
            announcement = exc

        try:
            self._mqtt.disconnect()
        except Exception as exc:
            if announcement is not None:
                raise ExceptionGroup(_STOP_FAILED, [announcement, exc]) from None
            raise

        if announcement is not None:
            raise announcement

    # -- deadlines -----------------------------------------------------------

    def due_at(self) -> float:
        """Monotonic instant of the next deadline, across all categories.

        Does not read the wall clock, changes no state, publishes nothing. The caller uses it
        to know when to call `run_due()` again.

        Raises before `start()`: no deadline exists until the session has started.
        """
        self._require_started("due_at()")
        deadlines = list(self._next_due.values())
        if self._next_snapshot_due is not None:
            deadlines.append(self._next_snapshot_due)
        if self._next_heartbeat_due is not None:
            deadlines.append(self._next_heartbeat_due)
        if not deadlines:
            # Unreachable once started: the snapshot always has a deadline from `start()`
            # onwards.
            raise RuntimeError("no deadline: the surface is empty")
        return min(deadlines)

    def due_measurements(self) -> tuple[MeasurementSpec, ...]:
        """Measurements due at this instant, in specs order.

        No alphabetical sorting: §4.2 sets an order, and `run_due` follows it.
        """
        self._require_started("due_measurements()")
        now_mono = self._clock.monotonic()
        return tuple(
            spec for spec in self._specs if self._next_due[spec.role] <= now_mono
        )

    # -- cycle ---------------------------------------------------------------

    def run_due(self) -> None:
        """Process everything due at this instant. Never loops.

        Order, fixed at the start of the call:

        0. presence recovery, if a connection has been re-established since the last
           consumption (C11): `online` is republished, followed by the injected
           announcements if any, and nothing else, with no deadline touched and no read
           state changed;
        1. monotonic instant captured **once**: the set of due tasks no longer changes during
           the call, even if reads take time;
        2. due measurements, in specs order, read **sequentially** (C6 accepts only one
           command per invocation);
        3. cycle completion, **only** if at least one measurement was due;
        4. end-of-cycle snapshot;
        5. periodic snapshot, **only** if none has been published in this call;
        6. due heartbeat, if enabled;
        7. `ExceptionGroup` of the collected publication errors, if any.

        Publication errors are collected, never absorbed. A failed publication does not
        interrupt the cycle: due reads are still processed, the state stays based on reads
        (§4.6: "`last_result` carries the outcome of the read, never that of the MQTT
        publication"), and no error is silenced. They propagate as a group at the end, in
        order of occurrence, with the original exceptions preserved.

        An unexpected reader exception propagates as is, immediately. C6 guarantees that no
        transport outcome raises: an exception therefore signals a defect, which converting to
        a `TransportStatus` would disguise. The cycle is not completed, `chain` is not
        fabricated from an incomplete cycle, measurements already processed stay projected and
        rescheduled, and the others stay due. Accepted consequence: publication errors already
        collected are then lost, since grouping them with a defect would bury it.
        """
        self._require_started("run_due()")
        now_mono = self._clock.monotonic()

        due_specs = tuple(
            spec for spec in self._specs if self._next_due[spec.role] <= now_mono
        )
        snapshot_due = (
            self._next_snapshot_due is not None and self._next_snapshot_due <= now_mono
        )
        heartbeat_due = (
            self._next_heartbeat_due is not None
            and self._next_heartbeat_due <= now_mono
        )

        errors: list[Exception] = []
        outcomes: dict[str, TransportStatus] = {}
        snapshot_published = False

        # C11, step 0: presence recovery. Placed here, it inherits two guarantees without any
        # scheduling code: the started check has preceded it, and the runner has already
        # consulted the stop signal before calling this method. Shutdown therefore always wins
        # over a recovery. `_attempt` applies the contractual QoS and retention, and a
        # publication error joins the cycle's group like any other.
        if self._connection.consume_recovery():
            self._attempt(errors, self._online_topic, _ONLINE)
            # Republished as well: a broker without persistence loses them on restart.
            for topic, payload in self._announcements:
                self._attempt(errors, topic, payload)

        # Per-cycle memoisation: two measurements may share a command (§4.3: both burner
        # quantities come from `getBrennerStatus`). Without this cache each would cost a
        # separate invocation, whereas the contract requires only one for the same command in
        # the same cycle. The cache is local to the cycle: nothing is kept from one cycle to
        # the next, and each role's freshness remains that of its own period.
        readings: dict[str, ReadResult] = {}

        for spec in due_specs:
            # An unexpected reader exception propagates from here, without completion.
            memoized = readings.get(spec.read)
            if memoized is None:
                outcome = self._reader_or_raise().read(spec.read)
                readings[spec.read] = outcome
            else:
                outcome = memoized

            if outcome.status is TransportStatus.OK:
                # §4.6: scalar, then state, then snapshot.
                assert outcome.value is not None  # enforced invariant of ReadResult
                self._attempt(
                    errors,
                    self._scalar_topics[spec.role],
                    format_scalar(apply_projection(spec.projection, outcome.value)),
                )
                self._state = record_result(
                    self._state, spec.role, TransportStatus.OK, self._clock
                )
                self._attempt(errors, self._status_topic, self._snapshot_bytes())
                snapshot_published = True
            else:
                # §4.4: nothing is published on failure, no sentinel.
                self._state = record_result(
                    self._state, spec.role, outcome.status, self._clock
                )

            outcomes[spec.role] = outcome.status
            # No catch-up: the next deadline restarts from the end of the attempt, never from
            # the theoretical deadline that was missed.
            self._next_due[spec.role] = self._clock.monotonic() + spec.period_s

        if outcomes:
            self._state = complete_cycle(self._state, outcomes)
            # Published even if every read failed: that is precisely when `chain` changes.
            self._attempt(errors, self._status_topic, self._snapshot_bytes())
            snapshot_published = True

        if snapshot_due and not snapshot_published:
            self._attempt(errors, self._status_topic, self._snapshot_bytes())
            snapshot_published = True

        if snapshot_published:
            # Any attempted snapshot publication pushes back the periodic deadline: §7.4
            # bounds the maximum interval, publishing more often remains conformant, and
            # republishing the same state twice in a row within one call would add nothing.
            self._next_snapshot_due = (
                self._clock.monotonic() + self._config.snapshot_period_s
            )

        if heartbeat_due:
            self._attempt(
                errors,
                self._heartbeat_topic,
                self._heartbeat_bytes(),
                qos=_HEARTBEAT_QOS,
                retain=_HEARTBEAT_RETAIN,
            )
            self._next_heartbeat_due = (
                self._clock.monotonic() + self._config.heartbeat_period_s  # type: ignore[operator]
            )

        if errors:
            raise ExceptionGroup(_CYCLE_FAILED, errors)

    # -- internals -----------------------------------------------------------

    def _require_started(self, what: str) -> None:
        if not self._started:
            raise RuntimeError(f"{what} called without a prior start()")

    def _reader_or_raise(self) -> MeasurementReader:
        if self._reader is None:
            raise RuntimeError("no reader injected: no measurement can be read")
        return self._reader

    def _attempt(
        self,
        errors: list[Exception],
        topic: str,
        payload: bytes,
        *,
        qos: int = _QOS,
        retain: bool = _RETAIN,
    ) -> None:
        """Publish and collect an ordinary error, never absorbing it."""
        try:
            self._publish(topic, payload, qos=qos, retain=retain)
        except Exception as exc:  # broad but not blind: kept and grouped
            errors.append(exc)

    def _publish(
        self, topic: str, payload: bytes, *, qos: int = _QOS, retain: bool = _RETAIN
    ) -> None:
        """Publish, never waiting for confirmation.

        The `PublishHandle` is deliberately ignored: §4.6 states that publications are not
        transactional, and the real adapter never waits for a PUBACK. Claiming to confirm
        delivery would promise a guarantee the boundary does not provide.
        """
        self._mqtt.publish(topic, payload, qos=qos, retain=retain)

    def _snapshot_bytes(self) -> bytes:
        return snapshot_to_json(build_snapshot(self._state, self._specs, self._clock))

    def _heartbeat_bytes(self) -> bytes:
        """§9: compact `{"ts":"…"}`, RFC 3339 UTC, no additional field.

        The heartbeat only attests to process activity. Nothing about the health of the boiler
        or of the read chain may be inferred from it.
        """
        return json.dumps(
            {"ts": self._now_iso()},
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")

    def _now_iso(self) -> str:
        """Wall-clock instant in RFC 3339 UTC, same form as the snapshot (§6.4)."""
        moment = self._clock.now()
        if not isinstance(moment, datetime):
            raise ValueError(f"expected an instant, got {type(moment).__name__}")
        if moment.tzinfo is None or moment.tzinfo.utcoffset(moment) is None:
            raise ValueError("an instant without a time zone cannot be published")
        return moment.astimezone(timezone.utc).strftime(_TS_FORMAT)
