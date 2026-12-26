"""Composition root and execution loop (lot C8).

The first module that **assembles** Boilerack rather than describing it. It does two
things and nothing else:

1. `build_runtime` constructs the concrete adapters and wires them;
2. `ReadSurfaceRunner` drives the publisher from outside (`due_at`, wait, `run_due`)
   until a stop is requested.

Library versus program
    The components assembled here are a **library**: they construct nothing and decide
    nothing. This module is the first building block of the **program**. The boundary is
    sharp and must stay so: the publisher still constructs no dependency, and this module
    carries **no business logic** (no read, no status, no cadence). It composes and it
    loops.

No side effect at import
    Importing this module constructs nothing, opens no connection and starts no process.
    `build_runtime` is a function: only calling it constructs anything, and even
    constructing a Paho client opens no socket, only `connect()` would.

The clock is enough, there is no `Waiter`
    `boilerack.clock.Clock` already carries `sleep()`, and `VirtualClock` implements it by
    advancing virtual time **without ever waiting**. A separate waiting abstraction would
    duplicate an existing seam. The loop therefore sleeps through the injected clock: real
    in production, virtual in tests.

Signal handling lives in `boilerack.lifecycle` and the installed entry point in
`boilerack.cli`, not here. See docs/design/c8-composition-root.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Final, Protocol, Sequence

from boilerack.adapters.config import MqttConfig, VclientConfig
from boilerack.adapters.mqtt_paho import PahoMqttClient
from boilerack.adapters.process_runner import SubprocessRunner
from boilerack.adapters.vclient_cli import VClientCliReader
from boilerack.clock import Clock, SystemClock
from boilerack.connection_state import ConnectionState
from boilerack.home_assistant import HomeAssistantConfig, build_discovery_messages
from boilerack.read_surface.config import ReadSurfaceConfig
from boilerack.read_surface.measurements import V1_MEASUREMENTS, MeasurementSpec
from boilerack.read_surface.publisher import MeasurementReader, ReadSurfacePublisher
from boilerack.transport.mqtt import PresenceMqttClient

if TYPE_CHECKING:  # pragma: no cover - type checking only
    # W3: `TransactionSurface` appears only in annotations, which are never evaluated at
    # runtime under `from __future__ import annotations`. Importing its module globally
    # would load the transactional core and its transport even for a runtime whose
    # transactional surface is closed (the default). The import is therefore reserved for
    # type checkers.
    from boilerack.transaction_wiring import TransactionSurface

__all__ = [
    "StopSignal",
    "NeverStop",
    "RuntimeConfig",
    "Runtime",
    "ReadSurfaceRunner",
    "build_runtime",
    "TransactionSurfaceConfig",
]

#: Error group messages. Not contractual: only the preservation of the original
#: exceptions matters.
_START_FAILED: Final = "startup failed, then the fallback stop failed"
_LOOP_AND_STOP_FAILED: Final = "the loop failed, then the stop failed"


class StopSignal(Protocol):
    """Stop request, consulted between two steps of the loop.

    The `is_set()` form is that of `threading.Event`: a real `Event` therefore satisfies
    this protocol **structurally**, without this module having to import `threading` or
    impose a concurrency model.
    """

    def is_set(self) -> bool:
        ...


class NeverStop:
    """Signal that never requests a stop.

    Useful for a process meant to run until interrupted externally. It is not the default
    of `ReadSurfaceRunner`: a loop with no exit must be requested explicitly, never
    obtained by omission.
    """

    def is_set(self) -> bool:
        return False


@dataclass(frozen=True)
class TransactionSurfaceConfig:
    """Activation authority for the transactional path (W4-E1 §7.2).

    `enabled` decides whether transactional composition is authorised. It says nothing
    else, and in particular not that Boilerack is the sovereign writer of the
    installation: that question belongs to W4-F. The name carries this distinction: the
    key activates a surface, not a write.

    Closed by default
        `False`. A configuration that mentions neither the table nor the key leaves the
        path closed, and a file written before this lot stays valid and composes nothing.

    Why here and not in `adapters/config.py`
        That module holds the technical configuration models of the real adapters (C4); a
        composition authority is not one of them. This module already hosts
        `RuntimeConfig`, which `config.py` imports: adding this type here creates no new
        import edge.
    """

    enabled: bool = False

    def __post_init__(self) -> None:
        if type(self.enabled) is not bool:
            raise ValueError(
                f"enabled must be a boolean: {self.enabled!r}"
            )


@dataclass(frozen=True)
class RuntimeConfig:
    """Assembly configuration. **Contains** the existing configurations.

    It redeclares none of their fields and revalidates none of their invariants:
    `MqttConfig`, `VclientConfig` and `ReadSurfaceConfig` remain the sole authorities on
    what they carry. This structure only says which ones to compose.

    No default is provided for the broker host or the `vclient` executable: these are site
    values, and the repository carries none.
    """

    mqtt: MqttConfig
    vclient: VclientConfig
    #: Workshop directory in which to drop the transport evidence of a `G.2` campaign, or
    #: `None`, which is the case in all ordinary operation. Resolved by `config.py` from
    #: the environment, never from the TOML file, whose closed schema is unchanged. See
    #: `docs/design/g2-sortie-preuve-transport.md` §5.2.
    evidence_dir: str | None = None
    read_surface: ReadSurfaceConfig = field(default_factory=ReadSurfaceConfig)
    specs: Sequence[MeasurementSpec] = V1_MEASUREMENTS
    #: W4-E1 §7.2. Built by default, hence closed: any existing construction of
    #: `RuntimeConfig` stays valid and stays closed.
    transaction_surface: TransactionSurfaceConfig = field(
        default_factory=TransactionSurfaceConfig
    )
    #: Opt-in MQTT Discovery. Built by default, hence disabled.
    home_assistant: HomeAssistantConfig = field(default_factory=HomeAssistantConfig)

    def __post_init__(self) -> None:
        if not isinstance(self.mqtt, MqttConfig):
            raise ValueError(f"mqtt must be an MqttConfig: {type(self.mqtt).__name__}")
        if not isinstance(self.vclient, VclientConfig):
            raise ValueError(
                f"vclient must be a VclientConfig: {type(self.vclient).__name__}"
            )
        if not isinstance(self.read_surface, ReadSurfaceConfig):
            raise ValueError(
                f"read_surface must be a ReadSurfaceConfig: "
                f"{type(self.read_surface).__name__}"
            )
        if not isinstance(self.transaction_surface, TransactionSurfaceConfig):
            raise ValueError(
                f"transaction_surface must be a TransactionSurfaceConfig: "
                f"{type(self.transaction_surface).__name__}"
            )
        if not isinstance(self.home_assistant, HomeAssistantConfig):
            raise ValueError(
                f"home_assistant must be a HomeAssistantConfig: "
                f"{type(self.home_assistant).__name__}"
            )
        object.__setattr__(self, "specs", tuple(self.specs))


class ReadSurfaceRunner:
    """Outer loop: starts, wakes up, paces, stops.

    Carries no business logic. It knows neither what a measurement is nor what a snapshot
    is: it asks the publisher **when** to come back, waits, and hands control back to it.
    Everything else belongs to C7-C3.

    Stop: the request is consulted at three points: before the first cycle, after each
    wait, and after each cycle. A stop requested **during** a wait is therefore only seen
    when that wait ends, unless the injected clock can interrupt it. Stop latency is thus
    bounded by the next deadline, at most the smallest period of the surface. No maximum
    wait slice is introduced: that would be a policy, and nothing requires it yet.

    Wait: based on monotonic time, never on wall-clock time. A deadline already past causes
    no wait; there is never a negative duration.
    """

    def __init__(
        self,
        publisher: ReadSurfacePublisher,
        clock: Clock,
        stop: StopSignal,
        *,
        transaction: TransactionSurface | None = None,
    ) -> None:
        self._publisher = publisher
        self._clock = clock
        self._stop = stop
        # W3: optional transactional path. `None` when the transactional surface is closed
        # (the default): no command is received and the loop is exactly that of C8. The
        # decision to compose a surface belongs to `lifecycle` (W4-E1 §6), never to the
        # runner.
        self._transaction = transaction

    @property
    def publisher(self) -> ReadSurfacePublisher:
        return self._publisher

    @property
    def transaction(self) -> TransactionSurface | None:
        return self._transaction

    # -- loop ----------------------------------------------------------------

    def run(self) -> None:
        """Start, loop until a stop is requested, then stop cleanly.

        Sequence:

            start()                       <- W3 installation first, if path present
            while no stop is requested:
                wait until due_at()
                run_due()
                admit at most one message     <- W2 §13.3, if path present
                process_next() at most once
            stop()

        Error policy: nothing is masked, nothing is translated, no new taxonomy is created.

        - a failing `start()` aborts everything: no loop. If the publisher nevertheless
          declared itself started (C7-C3A: the connection may be open although a publication
          failed), a fallback stop is attempted so as not to leak the connection, and both
          errors are grouped if that stop fails too;
        - any loop error (`ExceptionGroup` of MQTT errors collected by `run_due`, unexpected
          reader defect, failure of `due_at` or of the wait) **stops the loop**. The runner
          decides no recovery policy: that would invent a resilience nothing establishes.
          `stop()` is still attempted, to announce `offline` and close the connection;
        - if `stop()` fails in turn, both errors are grouped, in order: loop error first, stop
          error second;
        - a `stop()` that fails on its own propagates as is.

        Only `Exception` is caught. `KeyboardInterrupt`, `SystemExit` and `GeneratorExit`
        pass straight through: they are control flow, not failures. Accepted and tested
        consequence: a keyboard interrupt does not trigger a clean stop here. Turning signals
        into a graceful stop is the job of `boilerack.lifecycle`.
        """
        self._start()

        loop_error: Exception | None = None
        try:
            self._loop()
        except Exception as exc:  # broad but not blind: kept, never absorbed
            loop_error = exc

        try:
            self._publisher.stop()
        except Exception as exc:
            if loop_error is not None:
                raise ExceptionGroup(_LOOP_AND_STOP_FAILED, [loop_error, exc]) from None
            raise

        if loop_error is not None:
            raise loop_error

    # -- internals -----------------------------------------------------------

    def _start(self) -> None:
        if self._transaction is not None:
            # W2 §18.3: handler registered and subscription requested before `connect()`,
            # which `publisher.start()` triggers. No callback can therefore precede the write
            # to `_handler`, and the absence of a lock on that field is safe by construction.
            self._transaction.install()
        try:
            self._publisher.start()
        except Exception as exc:
            if not self._publisher.started:
                # Nothing was opened: no fallback stop to attempt.
                raise
            try:
                self._publisher.stop()
            except Exception as stop_error:
                raise ExceptionGroup(_START_FAILED, [exc, stop_error]) from None
            raise

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wait_until(self._publisher.due_at())
            if self._stop.is_set():
                # A stop requested during the wait is honoured before doing any work: no
                # superfluous cycle.
                return
            self._publisher.run_due()
            self._pump()

    def _pump(self) -> None:
        """Admit at most one message, then execute at most one transaction.

        Position and cadence set by W2 §13.3: after `run_due()`, whose step 0 is the C11
        presence recovery, and never before.

        "At most one" is never turned into "exactly one": an empty intake admits nothing, and
        `process_next()` on an empty queue does nothing.
        """
        if self._transaction is None:
            return
        # W2 §19.3.1: once a stop is requested, no further admission.
        if not self._stop.is_set():
            self._transaction.admit_one()
        # W2 §19.3.2: a command admitted in this iteration MUST be executed in this same
        # iteration, whether or not a stop has been requested in the meantime. W2 §13.3 also
        # states that no additional stop check is required between admission and
        # `process_next()`: the contract prescribes the behaviour, and nothing more.
        self._transaction.execute_one()

    def _wait_until(self, monotonic_deadline: float) -> None:
        """Sleep until the deadline, on monotonic time.

        A deadline already reached causes no wait: `sleep` is then not called at all, and never
        with a negative duration.
        """
        remainder = monotonic_deadline - self._clock.monotonic()
        if remainder > 0:
            self._clock.sleep(remainder)


@dataclass(frozen=True)
class Runtime:
    """Assembly ready to run.

    Two members with distinct uses: `runner` to execute, `publisher` to inspect the state
    without going through the loop. A third, optional, exposes the transactional path when
    it has been composed.
    """

    publisher: ReadSurfacePublisher
    runner: ReadSurfaceRunner
    transaction: TransactionSurface | None = None


def build_runtime(
    config: RuntimeConfig,
    stop: StopSignal,
    *,
    clock: Clock | None = None,
    transaction: TransactionSurface | None = None,
    transaction_factory: (
        Callable[[PresenceMqttClient, Clock], TransactionSurface] | None
    ) = None,
) -> Runtime:
    """Construct the concrete adapters and wire them. The **only place** where this happens.

    Assembles:

    - `SystemClock`: real clock, unless another one is injected;
    - `PahoMqttClient`: real MQTT client; constructing it opens **no socket**, only
      `connect()` would;
    - `SubprocessRunner` + `VClientCliReader`: real reader; construction starts **no
      process**, only a read would;
    - `ReadSurfacePublisher` and `ReadSurfaceRunner`.

    No connection, read or publication takes place here: `runner.run()` is what acts. This
    function must never be called in a test without a double or a monkeypatch of the Paho
    boundary.

    Clock: `clock` is optional and keyword-only. If omitted, a new `SystemClock` is used. If
    supplied, that instance is used; lot C9 injects a clock whose wait is interrupted by a
    signal. In both cases the publisher and the runner receive **exactly the same instance**:
    otherwise the runner's time and the publisher's could diverge.

    Transactional path: `transaction` is optional and defaults to `None`. The composition root
    never builds a surface on its own initiative: `build_transaction_surface` requires a
    `VClient` (hence `read` and `write`) and a `Profile`, neither of which is assembled here.
    Supplying an already built surface is the entry point intended for off-site evidence.

    Seam W4-E1 §6.1: `transaction_factory`
        `transaction` expects a surface that is already built. By W1 §7.5, that surface
        requires the same `MqttClient` instance as the read surface, and that instance is
        constructed here without being exposed. A caller therefore cannot build it before the
        call.

        `transaction_factory` removes this impossibility: it receives the single client and
        the clock, and returns the surface. It is applied after the client is constructed and
        before the `ReadSurfaceRunner` is.

        **This function decides nothing.** It evaluates no authority, chooses no topic,
        constructs no `Profile`, `VClient` or second MQTT client, and knows nothing of W4-F. It
        applies a factory handed to it, or applies none. The decision to compose belongs to
        `lifecycle` alone (W4-E1 §6): executing an injected factory does not make this root a
        second composition authority, any more than injecting the clock transfers control of
        time to it.

        `None` by default: the behaviour is then identical to that before W4-E2.
    """
    clock = clock if clock is not None else SystemClock()
    # The annotation states what the read surface requires: the MQTT port and the connection
    # notification capability (C11).
    mqtt: PresenceMqttClient = PahoMqttClient(config.mqtt)
    reader: MeasurementReader = VClientCliReader(config.vclient, SubprocessRunner())
    # C11: the connection state is created here and handed to the publisher, which subscribes
    # it to the client itself. The root assembles; it wires no callback.
    connection = ConnectionState()
    # W4-E1 §6.1: the factory sees the single client and the clock already chosen. It is
    # applied before the runner, which must receive the surface.
    if transaction_factory is not None:
        transaction = transaction_factory(mqtt, clock)
    publisher = ReadSurfacePublisher(
        mqtt=mqtt,
        clock=clock,
        connection=connection,
        reader=reader,
        specs=config.specs,
        config=config.read_surface,
        announcements=build_discovery_messages(
            config.home_assistant, config.read_surface.prefix, config.specs
        ),
    )
    return Runtime(
        publisher=publisher,
        runner=ReadSurfaceRunner(
            publisher=publisher, clock=clock, stop=stop, transaction=transaction
        ),
        transaction=transaction,
    )
