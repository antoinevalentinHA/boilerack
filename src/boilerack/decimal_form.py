"""Deterministic decimal form of a numeric value.

Neutral, top-level module: it knows neither the read surface, nor the adapter
layer, nor the core. The two layers that need it import it from here, so there is
only one authority for this form.

Why here rather than in `read_surface`
    The read surface introduced it first; the write adapter has needed it since
    I-8 was lifted. But the import graph forbids the adapter layer from reaching
    up to `boilerack.read_surface`, and a test checks this.

    Duplicating the primitive would have created a second authority for a single
    form, hence immediate debt. It was extracted instead, and
    `read_surface.payload` re-exports it: none of its consumers changes.

Pure module: no clock, no network, no process, no state, no locale dependency.
"""

from __future__ import annotations

import math
from decimal import Decimal

__all__ = ["format_scalar"]


def format_scalar(value: float) -> bytes:
    """Serialise a measurement value to an MQTT payload (§4.5).

    Strategy: `Decimal(repr(value))`, then positional `f` formatting.

    - `repr` gives the shortest representation that reconstructs the float
      exactly: no spurious decimals are introduced. `Decimal(value)` would instead
      expose the full binary expansion (`0.1` would become 55 digits);
    - the `f` format of `Decimal` is **positional** and **locale-independent**
      (only the `n` format is localised). It therefore never emits exponential
      notation, whatever the magnitude, which `repr` alone does not guarantee
      (`repr(1e-05)` is `'1e-05'`).

    Negative zero is turned into positive zero before formatting: §4.5 requires
    that "a negative zero value **MUST** be serialised without a minus sign". The
    rule concerns the sign only; precision remains non-normative, so `-0.0`
    yields `0.0`, not `0`.

    Raises `ValueError` for a non-finite or non-numeric value. This path cannot be
    reached from a `ReadResult` with status `OK`, whose hardened invariant
    guarantees a present, finite value: it guards against a programming error and
    is never a transport outcome.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        # `isinstance(True, int)` is `True` in Python: booleans are excluded
        # explicitly, as in the C6 read adapter.
        raise ValueError(
            f"format_scalar expects a number, got {type(value).__name__}"
        )
    try:
        number = float(value)
    except OverflowError as exc:  # integer too large for a float
        raise ValueError(f"value cannot be represented as a float: {value!r}") from exc

    if not math.isfinite(number):
        raise ValueError(f"a non-finite value cannot be serialised: {number!r}")

    if number == 0:
        # Covers `-0.0`; `0.0 == -0.0` is true, the assignment removes the sign.
        number = 0.0

    return format(Decimal(repr(number)), "f").encode("utf-8")
