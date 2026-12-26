"""Programmable test double of the `vcontrold` transport.

A test declares in advance the exact sequence of expected interactions (reads
and writes), each with the result to return and an optional virtual latency. At
run time, the double:

- checks that each call matches the expected interaction (operation, command,
  and value for writes);
- records all calls in their exact order;
- immediately fails any unexpected call or wrong argument;
- simulates latency by advancing a `VirtualClock`, without real waiting;
- reports interactions that were programmed but never consumed.

The double never guesses: it returns no default value and tolerates no
unforeseen call. An operation "blocked until a budget is exceeded" is simply
programmed as a `TIMEOUT` result with a latency greater than the test's budget.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from boilerack.testing.fake_clock import VirtualClock
from boilerack.transport.vclient import (
    ReadResult,
    TransportStatus,
    WriteResult,
)


class FakeVClientError(Exception):
    """Misuse of the double: the test is wrong, or the object under test did not
    follow the expected sequence.
    """


class UnexpectedCall(FakeVClientError):
    """Unforeseen call: unexpected operation, command or value, or sequence exhausted."""


class UnconsumedExpectations(FakeVClientError):
    """Programmed interactions were not consumed by the end of the test."""


@dataclass(frozen=True)
class RecordedCall:
    """Trace of a call actually received, in order."""

    op: str  # "read" or "write"
    command: str
    value: float | None  # set for writes only


@dataclass(frozen=True)
class _Expectation:
    op: str
    command: str
    value: float | None
    result: ReadResult | WriteResult
    latency: float


class FakeVClient:
    """Fake transport conforming to the `VClient` protocol.

    Requires a `VirtualClock`: any programmed latency advances it, which keeps
    tests deterministic and free of real waiting.
    """

    def __init__(self, clock: VirtualClock) -> None:
        self._clock = clock
        self._expectations: deque[_Expectation] = deque()
        self._calls: list[RecordedCall] = []

    # ------------------------------------------------------------------
    # Programming
    # ------------------------------------------------------------------

    def expect_read(
        self,
        command: str,
        *,
        returns: float | None = None,
        result: ReadResult | None = None,
        latency: float = 0.0,
    ) -> None:
        """Program an expected read.

        Supply either `returns` (numeric value of a successful read) or
        `result` (an explicit `ReadResult`, notably for error cases).
        """
        if (returns is None) == (result is None):
            raise FakeVClientError(
                "expect_read expects exactly one of `returns` or `result`."
            )
        if latency < 0:
            raise FakeVClientError(f"negative latency not allowed: {latency!r}")
        if result is None:
            result = ReadResult(status=TransportStatus.OK, value=returns)
        self._expectations.append(
            _Expectation("read", command, None, result, latency)
        )

    def expect_write(
        self,
        command: str,
        value: float,
        *,
        result: WriteResult | None = None,
        latency: float = 0.0,
    ) -> None:
        """Program an expected write.

        By default, the write succeeds at transport level. Supply `result` to
        program a failure (`DAEMON_UNREACHABLE`, `TIMEOUT`, ...).
        """
        if latency < 0:
            raise FakeVClientError(f"negative latency not allowed: {latency!r}")
        if result is None:
            result = WriteResult(status=TransportStatus.OK)
        self._expectations.append(
            _Expectation("write", command, value, result, latency)
        )

    # ------------------------------------------------------------------
    # VClient protocol
    # ------------------------------------------------------------------

    def read(self, command: str) -> ReadResult:
        expectation = self._pop_expectation("read", command, None)
        self._calls.append(RecordedCall("read", command, None))
        self._apply_latency(expectation.latency)
        assert isinstance(expectation.result, ReadResult)
        return expectation.result

    def write(self, command: str, value: float) -> WriteResult:
        expectation = self._pop_expectation("write", command, value)
        self._calls.append(RecordedCall("write", command, value))
        self._apply_latency(expectation.latency)
        assert isinstance(expectation.result, WriteResult)
        return expectation.result

    # ------------------------------------------------------------------
    # Inspection
    # ------------------------------------------------------------------

    @property
    def calls(self) -> tuple[RecordedCall, ...]:
        """All calls received, in exact order."""
        return tuple(self._calls)

    def unconsumed(self) -> tuple[_Expectation, ...]:
        """Interactions programmed but never consumed."""
        return tuple(self._expectations)

    def assert_all_consumed(self) -> None:
        """Fail if programmed interactions remain unused."""
        if self._expectations:
            remaining = ", ".join(
                f"{e.op} {e.command}" for e in self._expectations
            )
            raise UnconsumedExpectations(
                f"{len(self._expectations)} unconsumed interaction(s): {remaining}"
            )

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _pop_expectation(
        self, op: str, command: str, value: float | None
    ) -> _Expectation:
        if not self._expectations:
            raise UnexpectedCall(
                f"unexpected call {op} {command!r}: no programmed interaction left"
            )
        expectation = self._expectations[0]
        if expectation.op != op or expectation.command != command:
            raise UnexpectedCall(
                f"unexpected call {op} {command!r}; "
                f"expected {expectation.op} {expectation.command!r}"
            )
        if op == "write" and expectation.value != value:
            raise UnexpectedCall(
                f"unexpected argument for {command!r}: got {value!r}, "
                f"expected {expectation.value!r}"
            )
        self._expectations.popleft()
        return expectation

    def _apply_latency(self, latency: float) -> None:
        if latency:
            self._clock.advance(latency)
