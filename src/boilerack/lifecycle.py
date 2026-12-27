"""Process lifecycle and stop on signal (lot C9).

Turns `SIGINT` or `SIGTERM` into a clean stop request for the C8 runner, and returns a
logical result that distinguishes a requested stop from a failure.

THIS MODULE IS NOT AN ENTRY POINT
    It offers no command, reads no configuration, names no public key, and does not
    configure logging: a function called programmatically does not impose its logging
    policy on the host process. The installed entry point and the user configuration
    live in `boilerack.cli` and `boilerack.config` (C10).

WHY A WAKEUP DESCRIPTOR AND NOT A `threading.Event`
    Two facts, measured before this module was written:

    1. `SystemClock.sleep()` delegates to `time.sleep()`, which CPython resumes after a
       signal handler that does not raise (PEP 475). Setting a flag from a handler
       therefore wakes nothing up;
    2. setting a `threading.Event` from a handler can deadlock the process:
       `Event.set()` takes a non-reentrant lock, and a second signal arriving in that
       window calls `set()` again on the same thread. The deadlock was reproduced
       deterministically, even with an `if not state.is_set()` guard, which is
       ineffective because the flag is only set after the lock has been acquired.

    `signal.set_wakeup_fd` makes the C level of CPython write the signal number as a
    byte. The Python handler can then be empty, and nothing in the signal path acquires
    a lock any more: the race becomes structurally impossible.

WHAT THIS LOT DOES NOT PROMISE
    No bound on the total exit time. A `run_due()` already under way is not cut short,
    and neither the publisher, nor the network, nor the broker is bounded by a contract.
    Only the wakeup is made prompt: see docs/design/c9-process-lifecycle.md.
"""

from __future__ import annotations

import selectors
import signal
import socket
import threading
from dataclasses import dataclass, replace
from datetime import datetime
from types import TracebackType
from typing import Any, Callable, Final, Iterable, Literal, Sequence

from boilerack._deprecation import renamed_parameter, resolve_renamed, warn_renamed
from boilerack.adapters.config import MqttConfig
from boilerack.clock import Clock, SystemClock, check_duration
from boilerack.read_surface.topics import build_topic
from boilerack.runtime import Runtime, RuntimeConfig, build_runtime
from boilerack.transport.mqtt import PresenceMqttClient

__all__ = [
    "WATCHED_SIGNALS",
    "CODE_NORMAL_STOP",
    "CODE_INTERRUPTED",
    "SignalStop",
    "WakeupClock",
    "Wakeup",
    "SignalScope",
    "logical_result",
    "run_lifecycle",
]

#: The only two signals C9 turns into a stop request.
WATCHED_SIGNALS: Final[tuple[signal.Signals, ...]] = (signal.SIGINT, signal.SIGTERM)

#: Logical results. These are not process exit codes: it is up to the caller to make
#: them so. `130` is the Unix convention for a stop requested by `SIGINT`.
CODE_NORMAL_STOP: Final = 0
CODE_INTERRUPTED: Final = 130

#: Read size when draining. Functionally irrelevant: draining loops until exhaustion.
_READ_SIZE: Final = 4096

#: Former French names, still resolved with a `DeprecationWarning`: (old, current).
_RENAMED: Final = (
    ("SIGNALS_SURVEILLES", "WATCHED_SIGNALS"),
    ("CODE_ARRET_NORMAL", "CODE_NORMAL_STOP"),
    ("CODE_INTERRUPTION", "CODE_INTERRUPTED"),
    ("resultat_logique", "logical_result"),
)

#: Exception group messages. Not contractual: only the preservation of the original
#: exceptions matters.
_ENTRY_AND_CLEANUP_FAILED: Final = "entry failed, then cleanup failed"
_BODY_AND_RESTORE_FAILED: Final = "body failed, then restoration failed"
_RESTORE_FAILED: Final = "signal scope restoration failed"


def __getattr__(name: str) -> Any:
    return resolve_renamed(__name__, globals(), _RENAMED, name)


def _noop_handler(signum: int, frame: object) -> None:
    """Deliberately empty signal handler.

    It sets nothing, writes nothing, acquires no lock and calls no business code. The C
    level of CPython writes the byte to the wakeup descriptor.

    It must exist nevertheless: under `SIG_IGN` no byte is written (measured, not assumed).
    Its sole purpose is to have CPython install the C handler, which does the writing.
    """


class SignalStop:
    """Stop state, set by draining the wakeup descriptor.

    Satisfies `boilerack.runtime.StopSignal`: `is_set() -> bool`.

    Keeps the first recognised cause. Later signals are drained but never replace it: the
    logical result must stay deterministic, and C9 has no second-signal policy. No priority
    between `SIGINT` and `SIGTERM` is introduced; order of arrival alone decides.

    Bytes for an unwatched signal are drained and ignored: `signal.set_wakeup_fd` is global
    to the process, so a handler installed by the host for another signal would write here
    too. Such a byte must neither set the stop nor provide a cause.

    Nothing is written from a signal handler: state and cause are modified only while
    draining, on the calling thread. No lock is therefore needed, and none is taken.
    """

    @renamed_parameter("surveilles", "watched")
    def __init__(
        self,
        receiver: socket.socket,
        watched: Iterable[int] = WATCHED_SIGNALS,
    ) -> None:
        self._receiver = receiver
        self._watched = frozenset(int(n) for n in watched)
        self._armed = False
        self._cause: signal.Signals | None = None
        self._ignored: list[int] = []

    # -- draining -------------------------------------------------------------

    def drain(self) -> None:
        """Consumes everything waiting in the descriptor, without ever blocking.

        The descriptor is non-blocking: `BlockingIOError` simply means that there is nothing
        left to read.
        """
        while True:
            try:
                raw_bytes = self._receiver.recv(_READ_SIZE)
            except BlockingIOError:
                return
            except OSError:
                # Descriptor closed or unusable: nothing left to drain. Never let a state
                # query fail because of this.
                return
            if not raw_bytes:
                return
            for byte in raw_bytes:
                self._store(byte)

    def _store(self, signum: int) -> None:
        if signum not in self._watched:
            self._ignored.append(signum)
            return
        self._armed = True
        if self._cause is None:
            self._cause = signal.Signals(signum)

    # -- queries --------------------------------------------------------------

    def is_set(self) -> bool:
        """Drains, then answers.

        `is_set()` is not a passive read: it drains the wakeup descriptor before answering, so
        that signals received outside a wait become visible.

        This is necessary, and measured: when the next deadline has already passed, C8 does not
        call `sleep()`, which is normal, tested behaviour. If only `sleep()` drained, the stop
        would go unnoticed and superfluous cycles would run, possibly in an endless loop.
        """
        self.drain()
        return self._armed

    @property
    def cause(self) -> signal.Signals | None:
        """First recognised cause, or `None` if no stop was requested.

        Does not drain: read it after `is_set()` or after the runner has returned.
        """
        return self._cause

    @property
    def ignored_signals(self) -> tuple[int, ...]:
        """Drained bytes that match no watched signal.

        Exposed for observability and tests; no effect on the stop.
        """
        return tuple(self._ignored)

    @property
    def signaux_ignores(self) -> tuple[int, ...]:
        """Former name of `ignored_signals`."""
        warn_renamed("SignalStop.signaux_ignores", "SignalStop.ignored_signals")
        return self.ignored_signals


class WakeupClock:
    """Clock whose wait is interrupted by a signal.

    Satisfies `boilerack.clock.Clock`. `now()` and `monotonic()` are delegated to a base
    clock (`SystemClock` by default), so as not to reinvent the established time semantics.

    `sleep()` waits on the wakeup descriptor: it returns when the requested duration
    expires, or as soon as a byte is available there, even one written before the wait
    began, since the descriptor remembers it.

    No busy loop, no succession of short sleeps: the wait is passive.

    Foreign wakeup: an unwatched signal whose handler was installed by the host process also
    writes to the descriptor, and so ends the wait without setting the stop. The consequence
    is benign: the runner checks the state again, finds no stop, and calls `run_due()`,
    which then finds nothing due. The wait is not resumed: that would be a policy, and
    nothing requires it.
    """

    def __init__(
        self,
        stop: SignalStop,
        receiver: socket.socket,
        base: Clock | None = None,
    ) -> None:
        self._stop = stop
        self._base: Clock = base if base is not None else SystemClock()
        self._selector = selectors.DefaultSelector()
        self._selector.register(receiver, selectors.EVENT_READ)

    # -- `Clock` protocol -----------------------------------------------------

    def now(self) -> datetime:
        return self._base.now()

    def monotonic(self) -> float:
        return self._base.monotonic()

    def sleep(self, seconds: float) -> None:
        """Waits at most `seconds`, or until the first signal received.

        Validates the duration exactly like the other clocks in the repository, so that the real
        clock, the virtual clock and this one refuse the same inputs.
        """
        span = check_duration(seconds, op="sleep()")
        if self._selector.select(timeout=span):
            self._stop.drain()

    # -- lifecycle ------------------------------------------------------------

    def close(self) -> None:
        self._selector.close()


@dataclass(frozen=True)
class Wakeup:
    """The two seams provided by the scope.

    Built together from the same descriptor: it is structurally impossible for the stop
    state and the wait to watch two different ones.
    """

    stop: SignalStop
    clock: WakeupClock


class SignalScope:
    """Scope that installs wakeup on signal, and removes it completely.

    On entry: a pair of local sockets is created, the wakeup descriptor is installed, and an
    empty handler is set for each watched signal.

    On exit, whatever happens: the previous handlers are restored exactly, the previous
    wakeup descriptor is put back, and both sockets are closed. Nothing is left behind in
    the host process.

    PARTIAL ENTRY: if an installation step fails after earlier ones succeeded, everything
    installed is removed before the error propagates. If that cleanup fails in turn, both
    errors are kept in a group, entry error first. This is the same policy as `__exit__`, for
    the same reason: no error may disappear.

    MAIN THREAD: `signal.signal` and `signal.set_wakeup_fd` both fail elsewhere. The check is
    made before any allocation, so that a refusal leaves nothing behind.

    NO NETWORK: `socket.socketpair()` creates two paired local endpoints, never published and
    never reachable from outside. It is an internal pipe, not an open port.
    """

    @renamed_parameter("surveilles", "watched")
    def __init__(self, watched: Sequence[int] = WATCHED_SIGNALS) -> None:
        self._watched = tuple(int(n) for n in watched)
        self._sender: socket.socket | None = None
        self._receiver_sock: socket.socket | None = None
        self._clock: WakeupClock | None = None
        self._previous_handlers: dict[int, object] = {}
        self._previous_fd: int | None = None

    # -- entry ----------------------------------------------------------------

    def __enter__(self) -> Wakeup:
        if threading.current_thread() is not threading.main_thread():
            raise RuntimeError(
                "the signal scope requires the main thread: signal.signal and "
                "signal.set_wakeup_fd do not work elsewhere"
            )
        sender, receiver_end = socket.socketpair()
        try:
            # `set_wakeup_fd` requires a non-blocking descriptor, which the caller must
            # guarantee. The receiver is non-blocking too, so that draining never blocks.
            sender.setblocking(False)
            receiver_end.setblocking(False)
            self._previous_fd = signal.set_wakeup_fd(sender.fileno())
            for signum in self._watched:
                self._previous_handlers[signum] = signal.getsignal(signum)
                signal.signal(signum, _noop_handler)
        except BaseException as entry:
            # Same policy as `__exit__`, for the same reason: neither the entry error nor
            # the cleanup error may be lost, and the entry error stays first. Without this
            # group, the cleanup error would become the main exception and the entry error
            # would survive only in `__context__` (reproduced before being fixed).
            self._sender, self._receiver_sock = sender, receiver_end
            try:
                self._restore()
            except Exception as cleanup:
                raise BaseExceptionGroup(
                    _ENTRY_AND_CLEANUP_FAILED, [entry, cleanup]
                ) from None
            raise
        self._sender, self._receiver_sock = sender, receiver_end
        stop = SignalStop(receiver_end, self._watched)
        self._clock = WakeupClock(stop, receiver_end)
        return Wakeup(stop=stop, clock=self._clock)

    # -- exit -----------------------------------------------------------------

    def __exit__(
        self,
        type_exc: type[BaseException] | None,
        exc: BaseException | None,
        trace: TracebackType | None,
    ) -> Literal[False]:
        """Restores everything, and never loses an error.

        The policy is aligned with that of C8, not invented here:

        - if restoration succeeds, the exception from the body propagates;
        - if only restoration fails, its error propagates as is;
        - if both fail, a group carries both, in order: body error first, then restoration
          error.

        The group is built with `BaseExceptionGroup` and not `ExceptionGroup`, because the body
        may exit with a `BaseException` such as `SystemExit`. `ExceptionGroup` would refuse to
        nest it and raise `TypeError`, losing the original exception.

        This changes nothing in the common case: `BaseExceptionGroup` returns an
        `ExceptionGroup` when all its members are `Exception`s. The observed type is a
        `BaseExceptionGroup` only when it has to be.
        """
        try:
            self._restore()
        except Exception as restore_error:
            if exc is not None:
                raise BaseExceptionGroup(
                    _BODY_AND_RESTORE_FAILED, [exc, restore_error]
                ) from None
            raise
        return False

    def _restore(self) -> None:
        """Attempts every step, even if one fails, then groups the failures."""
        failures: list[Exception] = []

        for step_name in (self._close_selector, self._remove_handlers,
                      self._remove_wakeup_fd, self._close_sockets):
            try:
                step_name()
            except Exception as error:  # pragma: no cover - defence in depth
                failures.append(error)

        if len(failures) == 1:
            raise failures[0]
        if failures:  # pragma: no cover - defence in depth
            raise ExceptionGroup(_RESTORE_FAILED, failures)

    def _close_selector(self) -> None:
        if self._clock is not None:
            self._clock.close()
            self._clock = None

    def _remove_handlers(self) -> None:
        while self._previous_handlers:
            signum, previous = self._previous_handlers.popitem()
            signal.signal(signum, previous)  # type: ignore[arg-type]

    def _remove_wakeup_fd(self) -> None:
        if self._previous_fd is not None:
            previous, self._previous_fd = self._previous_fd, None
            signal.set_wakeup_fd(previous)

    def _close_sockets(self) -> None:
        for name in ("_sender", "_receiver_sock"):
            sock: socket.socket | None = getattr(self, name)
            if sock is not None:
                setattr(self, name, None)
                sock.close()


def logical_result(cause: signal.Signals | None) -> int:
    """Translates the stop cause into a logical result.

    `SIGINT` gives `130`, the Unix convention for a user-requested stop; everything else
    gives `0`. No other value is invented: a failure does not come through here, it
    propagates as an exception.
    """
    if cause == signal.SIGINT:
        return CODE_INTERRUPTED
    return CODE_NORMAL_STOP


# WHY `TransactionSurface` IS NOT NAMED
#     Naming it would require either an `if TYPE_CHECKING:` at the top of the module,
#     which `test_le_module_n_a_aucun_effet_de_bord_a_l_import` forbids (only seven node
#     types are allowed at top level), or a global import of
#     `boilerack.transaction_wiring`, which would break the lazy import barrier described
#     below. The return type therefore degrades to `Any`, and only that one: everything
#     that can be named still is.
def _compose_transaction(
    config: RuntimeConfig,
) -> Callable[[PresenceMqttClient, Clock], Any] | None:
    """Returns a transactional surface factory, or `None` if not authorised.

    ACTIVATION AUTHORITY (W4-E1 §6, §7.2)
        This module is the only place where the decision to compose is made. If `enabled` is
        false or absent, the function returns `None`, no transactional part is built, and
        behaviour is what it was before W4-E2.

        `enabled` being true means "the configuration authorises composition". It does not
        make Boilerack the sovereign writer of the installation: that question belongs to
        W4-F, which alone can neutralise the historical writer and authorise a real write.

    WHY THE IMPORTS ARE LAZY
        The transactional building blocks are imported inside the function. A module-level
        import would load the core, its transport and the write adapter on a mere
        `import boilerack.lifecycle`, even when the authority is closed. The barrier against
        activation by import covers this module as well as `runtime`, and these lazy imports
        are what upholds it.

    NOTHING IS BUILT HERE
        This function builds no part: it returns a closure. Construction takes place only if
        `build_runtime` applies the factory, with the single MQTT client it has just created
        (W1 §7.5, W4-E1 §6.1).
    """
    if not config.transaction_surface.enabled:
        return None

    def make(mqtt: PresenceMqttClient, clock: Clock) -> Any:
        # Imported here, never at module level: see the docstring.
        from boilerack.adapters.process_runner import SubprocessRunner
        from boilerack.adapters.evidence_sink import FileEvidenceSink
        from boilerack.adapters.vclient_write import (
            VClientCli,
            VclientWriteInvocation,
        )
        from boilerack.core.production_profile import build_production_profile
        from boilerack.transaction_wiring import build_transaction_surface

        invocation = VclientWriteInvocation(config.vclient)
        # Building the writer launches no process: `VClientCli` merely keeps its
        # configuration and its runner. Only an actual `write()` would invoke `vclient`,
        # and nothing calls it at startup.
        # `clock` is the one `build_transaction_surface` already receives: no new
        # dependency. It is used only to measure the duration of a write, never to decide
        # (g2-observabilite-preuve.md).
        # Evidence sink: inert by default. `evidence_dir` is `None` in all ordinary
        # operation, and no sink is then built: the adapter does not even take the
        # recording branch. The value comes from `config.py`, the only reader of the
        # environment; this module reads none. See
        # `docs/design/g2-sortie-preuve-transport.md` §5.2.2.
        evidence = (
            None
            if config.evidence_dir is None
            else FileEvidenceSink(config.evidence_dir, clock=clock)
        )
        vclient = VClientCli(
            config.vclient,
            SubprocessRunner(),
            invocation=invocation,
            clock=clock,
            evidence=evidence,
        )
        return build_transaction_surface(
            mqtt=mqtt,
            clock=clock,
            config=_transactional_mqtt_config(config),
            vclient=vclient,
            profile=build_production_profile(),
        )

    return make


def _transactional_mqtt_config(config: RuntimeConfig) -> MqttConfig:
    """Derived `MqttConfig`: two fields change, seven stay identical.

    NAMESPACE (W4-E1 §8.4)
        An installation has a single topic root, and the surfaces are subtrees of it. The
        root is the one already configured for the read surface; the transactional topics are
        derived from it with the same validation, `build_topic`, which normalises the prefix
        and rejects a malformed suffix.

            <root>/telemetry/…   read, unchanged
            <root>/bridge/…      read, unchanged
            <root>/command       transactional, inbound
            <root>/ack/<role>    transactional, outbound

        The core adds the `/<role>` segment; this module supplies only the prefix.

        The defaults `"boilerack/command"` and `"boilerack/ack"` of `MqttConfig` become
        library defaults: legitimate for a test that builds a configuration without
        composition, never the runtime authority.

    A SINGLE CONNECTION IDENTITY (W1 §7.5, W4-E1 §8.4)
        This derived configuration changes only `command_topic` and `ack_topic_prefix`. The
        other seven `MqttConfig` fields (host, port, client identifier, keepalive,
        authentication credentials, TLS) are preserved exactly; a test compares them one by
        one, by name. It therefore creates no second client, no second `client_id` and no
        second connection. That is what the prohibition of W1 §7.5 actually protects, its own
        scope clause stating that "there is a single client object at runtime".

        The only client remains that of `build_runtime`, and the surface receives it as is.
    """
    root = config.read_surface.prefix
    return replace(
        config.mqtt,
        command_topic=build_topic(root, "command"),
        ack_topic_prefix=build_topic(root, "ack"),
    )


@renamed_parameter("surveilles", "watched")
def run_lifecycle(
    config: RuntimeConfig,
    *,
    watched: Sequence[int] = WATCHED_SIGNALS,
) -> int:
    """Assembles, runs until a stop is requested, and returns the logical result.

    Takes an already built `RuntimeConfig`: C9 reads no configuration source and invents no
    public key name.

    Sequence:

        signal scope opened
            build_runtime(config, stop, clock=interruptible clock)
            runtime.runner.run()          <- C8 handles start / loop / stop
        scope closed, everything restored
        logical result computed from the first cause

    RESULT: `0` for a normal return or a stop requested by `SIGTERM`, `130` for a stop
    requested by `SIGINT`. This is not a process exit code: the caller may turn it into one.

    FAILURE: nothing is masked or translated. An exception raised by C8 passes through with
    its identity, `ExceptionGroup` included. It is never converted into a logical result: a
    requested stop and a failure must not be confused.

    Must be called from the main thread.
    """
    with SignalScope(watched) as wakeup:
        runtime: Runtime = build_runtime(
            config,
            wakeup.stop,
            clock=wakeup.clock,
            transaction_factory=_compose_transaction(config),
        )
        runtime.runner.run()
        # Final drain before concluding. A signal may arrive after the runner's last
        # checkpoint, for example during `stop()`, and must still be reported. Otherwise the
        # logical result would depend on how many times the runner queried the state.
        wakeup.stop.drain()
        return logical_result(wakeup.stop.cause)
