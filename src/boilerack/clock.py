"""Clock abstraction.

The transactional core must never call the system clock directly: it is given a
`Clock`. This makes TTLs, budgets and delays testable in a fully deterministic
way.

This module contains only the `Clock` interface and its real implementation,
`SystemClock`. The virtual clock used in tests lives in
`boilerack.testing.fake_clock`, so that no production code depends on test code.
"""

from __future__ import annotations

import math
import time
from datetime import datetime, timezone
from typing import Protocol, runtime_checkable


def check_duration(seconds: float, *, op: str) -> float:
    """Validate a duration in seconds intended for a clock.

    Refuses any non-finite value (`NaN`, `+Inf`, `-Inf`) and any negative value.
    Returns the duration as a `float` if acceptable. The guard is centralised so
    that the real clock and the virtual clock refuse exactly the same inputs.
    """
    value = float(seconds)
    if math.isnan(value):
        raise ValueError(f"{op} does not accept NaN as a duration: {seconds!r}")
    if math.isinf(value):
        raise ValueError(f"{op} does not accept an infinite duration: {seconds!r}")
    if value < 0:
        raise ValueError(f"{op} does not accept a negative duration: {seconds!r}")
    return value


@runtime_checkable
class Clock(Protocol):
    """Minimal time boundary.

    Three deliberately separate responsibilities:

    - `now()`: wall-clock instant, in explicit UTC, to timestamp and to compare
      absolute deadlines (`expires_at`);
    - `monotonic()`: monotonic counter, never affected by a clock adjustment, to
      measure durations and enforce budgets;
    - `sleep()`: yield for a given duration.
    """

    def now(self) -> datetime:
        """Current instant, an aware `datetime` in UTC."""
        ...

    def monotonic(self) -> float:
        """Value of a monotonic counter in seconds. Only differences are meaningful."""
        ...

    def sleep(self, seconds: float) -> None:
        """Wait `seconds` seconds. A negative duration is refused."""
        ...


class SystemClock:
    """Real clock. No business logic: three delegations to the stdlib.

    This is the production implementation. It is never used in infrastructure
    tests, which require the determinism of the virtual clock.
    """

    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(check_duration(seconds, op="sleep()"))
