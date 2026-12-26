"""Deterministic virtual clock for tests.

Implements the `boilerack.clock.Clock` protocol without ever touching the system
clock or really waiting. Wall-clock UTC and the monotonic counter advance
together, and only when the test (or a double) decides so.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from boilerack.clock import check_duration


class VirtualClock:
    """Clock driven entirely by the test.

    - the initial instant is set at construction;
    - `advance()` moves UTC and monotonic forward by the same increment;
    - `sleep()` does not wait: it records the duration, then advances time;
    - any negative, `NaN` or infinite duration (advance or sleep) is refused.
    """

    def __init__(self, start: datetime, *, monotonic_start: float = 0.0) -> None:
        if start.tzinfo is None:
            raise ValueError("VirtualClock requires an aware datetime (UTC).")
        origin = float(monotonic_start)
        if not math.isfinite(origin):
            raise ValueError(
                f"monotonic_start must be finite: {monotonic_start!r}"
            )
        self._now = start.astimezone(timezone.utc)
        self._monotonic = origin
        self._sleeps: list[float] = []

    def now(self) -> datetime:
        return self._now

    def monotonic(self) -> float:
        return self._monotonic

    def advance(self, seconds: float) -> None:
        """Advance UTC and monotonic by `seconds`.

        Refuses a negative, `NaN` or infinite value: virtual time can neither go
        backwards nor jump to an undefined state.
        """
        delta = check_duration(seconds, op="advance()")
        self._now = self._now + timedelta(seconds=delta)
        self._monotonic += delta

    def sleep(self, seconds: float) -> None:
        """Simulate a sleep: record the duration and advance time, without waiting."""
        delta = check_duration(seconds, op="sleep()")
        self._sleeps.append(delta)
        self.advance(delta)

    @property
    def sleeps(self) -> tuple[float, ...]:
        """Ordered history of the durations passed to `sleep()`."""
        return tuple(self._sleeps)
