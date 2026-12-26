"""Transport boundary to a `vcontrold` daemon.

A narrow interface: only what the bridge needs to read and write a value, and to
tell apart the possible outcomes of an operation.

The transport deliberately knows nothing of MQTT, ACKs, the boiler profile, Home
Assistant or any retry policy. It decides nothing: it reports.

Outcomes are typed by an `enum` and carried by result `dataclass`es. No cause is
swallowed into a `None`: `None` on `value` only means "no numeric value", and
the reason is always in `status`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Protocol, runtime_checkable


class TransportStatus(Enum):
    """Outcome of a transport operation, independent of any business logic."""

    OK = "ok"
    """Read or write succeeded at transport level."""

    DAEMON_UNREACHABLE = "daemon_unreachable"
    """The `vcontrold` daemon is not reachable."""

    UNKNOWN_COMMAND = "unknown_command"
    """The command is unknown to the daemon or refused by it."""

    TIMEOUT = "timeout"
    """No response within the allotted time."""

    UNUSABLE_OUTPUT = "unusable_output"
    """The daemon responded, but the output is unusable (empty, non-numeric)."""

    TRANSPORT_ERROR = "transport_error"
    """Any other transport error, not covered by the cases above."""


@dataclass(frozen=True)
class ReadResult:
    """Outcome of a read.

    Hardened invariant (C3): status and value can never contradict each other.

    - `status is OK` implies a `value` that is present and finite (never `None`,
      `NaN` or infinite): a transport success always carries a usable number;
    - `status is not OK` implies `value is None`: no numeric value accompanies a
      failure, and the reason stays in `status`.

    `raw` carries the raw transport output when there is one, including in the
    `UNUSABLE_OUTPUT` case, for diagnosis.
    """

    status: TransportStatus
    value: float | None = None
    raw: str | None = None
    detail: str = ""

    def __post_init__(self) -> None:
        if self.status is TransportStatus.OK:
            if self.value is None:
                raise ValueError("an OK ReadResult requires a non-None value.")
            if not math.isfinite(self.value):
                raise ValueError(
                    f"an OK ReadResult requires a finite value: {self.value!r}"
                )
        elif self.value is not None:
            raise ValueError(
                f"a non-OK ReadResult ({self.status.value}) requires value is None, "
                f"got {self.value!r}"
            )

    @property
    def ok(self) -> bool:
        return self.status is TransportStatus.OK


@dataclass(frozen=True)
class WriteObservation:
    """Raw signature of a write invocation, returned to the caller.

    Why this carrier exists
        `g2-observabilite-preuve.md` reopens obligation 11 of W4-A §18. W4-B had
        settled that "`detail` is enough" because the only need for the full
        output, the W4-C capture, was met outside the code: the operator ran
        `vclient` directly. `G.2` reverses this model: Boilerack does the
        launching, and the operator no longer has access to the bytes. The need
        is therefore back, with a consumer: `G.2` §16, item 4.

    It is not a decision input
        The transactional core MUST NOT base any behaviour on this observation,
        and MUST NOT change the signature of `VClient.write` to retrieve it.
        This mirrors the W1 §11.4 clause on `submit`. Business confirmation
        remains a separate read-back, and W4-C §16.4 already forbids
        interpreting the `value` field of a write response.

    Who receives it (OBS §5.1, amended)
        The observation is returned to the immediate caller and, if and only if
        an evidence sink is injected under the bounded exception of W4-A §17,
        handed to that sink. To no one else.

        Without an injected sink, as in any ordinary operation, it travels in the
        return value and disappears with it.

    Neither retained nor published
        Nobody keeps it, not even the sink: W4-A §14 defines the adapter as
        "stateless beyond its configuration", and the sink writes and forgets.
        It is published on no MQTT topic, in any form, neither whole nor in
        part. It creates no metric and no counter.

    File: only under the bounded exception
        W4-A §17 forbids the adapter from creating a new observability system,
        files included. Its bounded exception allows an injected sink to store
        this observation in a campaign's evidence files: opt-in, inert by
        default, outside the adapter, write-only, and with no effect on a
        verdict. Outside a campaign the prohibition stands in full: without a
        sink, no file exists.

    Never logged in full
        W4-A §17 admits `stdout` and `stderr` in the log only when truncated.
        `detail` still truncates them; this carrier does not go through the log.

    - `args`: the actual invocation line, as executed;
    - `stdout` / `stderr`: raw bytes, complete and separate, never merged;
    - `returncode`: return code, or `None` if the process did not complete;
    - `duration_s`: duration measured around the invocation alone, using
      `clock.monotonic()`. Indicative: W4-C §10 maintains its clock reservation.
    """

    args: tuple[str, ...]
    stdout: bytes
    stderr: bytes
    returncode: int | None
    duration_s: float


@runtime_checkable
class EvidenceSink(Protocol):
    """Evidence sink: receives the raw signature of a write, and forgets it.

    Output port of the write adapter, under the bounded exception of W4-A §17.
    Always optional: without an injected sink, no call takes place and no file
    exists.

    It is not a decision path
        `record` returns nothing, and the adapter expects nothing from it. No
        verdict, no `ACK` and no measured duration depends on what it does or on
        how long it takes.

    It may raise
        The adapter catches the exception and logs it, truncated. A failing sink
        changes no outcome: the missing file is the evidence of the failure.

    What it does not do
        It publishes on no topic, retains no observation, and is never wired into
        the read path.
    """

    def record(self, observation: WriteObservation) -> None:
        """Record `observation`. Returns nothing, and nothing awaits its return."""


@dataclass(frozen=True)
class WriteResult:
    """Outcome of a write at transport level.

    "Write succeeded at transport level" means that the daemon accepted the
    command, not that the boiler confirmed the value by read-back: that
    confirmation belongs to the core, not to the transport.

    `observation` carries the raw signature of the invocation. See
    `WriteObservation`: this field is a trace, never a decision input. The
    `TransportStatus` taxonomy is untouched (obligation 21 of W4-A §18).

    When it is present, and when it is not
        The criterion is the invocation attempted, not whether a process was
        actually created.

        - **present** as soon as the runner has been called, including when the
          launch failed (`launch_failed`): no process exists in that case, but
          the attempt did take place, as the argument line and the duration
          testify, and that is precisely what evidence must record;
        - **`None`** only when the runner was never called: the invocation line
          could not be built (`UnrenderableValue`, or an input the builder could
          not qualify). There is then nothing to observe, and nothing is made up.

        An invalid command name raises before anything else: it produces no
        `WriteResult`, hence no observation.
    """

    status: TransportStatus
    detail: str = ""
    observation: WriteObservation | None = None

    @property
    def ok(self) -> bool:
        return self.status is TransportStatus.OK


@runtime_checkable
class VClient(Protocol):
    """Minimal transport: read a value, write a value.

    Command names are opaque strings to the transport. No production datapoint
    is wired in here.
    """

    def read(self, command: str) -> ReadResult:
        ...

    def write(self, command: str, value: float) -> WriteResult:
        ...
