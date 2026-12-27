"""Generic, profile-driven validation.

Applies the validation steps of a command in an explicit, tested order. The
first cause found decides the verdict: reasons do not accumulate.

Order (see the C3 doctrine):

1. payload form (structure, UUID, aware dates, finite numeric value);
2. type (booleans and non-numbers refused);
3. finiteness (`NaN` / `Inf` refused);
4. bounds (`min` <= value <= `max`);
5. step (value on the grid defined by `step`);
6. expiry (`now >= expires_at`).

Steps 1 to 3 are carried out by `boilerack.core.command.parse_command`. Steps 4
to 6 are driven by the profile. Role resolution (unknown role, read-only role)
precedes the bounds: without a write surface, bounds and step are meaningless.

Ratified doctrine:

- reject, never clamp: an out-of-range or off-step value is rejected, never
  brought back into range nor rounded;
- normalisation of representation only: `20.0` may represent the integer `20`;
  `20.4` is never rounded and, when off-grid, is rejected;
- the step comparison is robust (no naive floating-point modulo).

Bounds before step: bounds (step 4) are checked before the step (step 5), so a
value that is both out of range and off-step is rejected as out of range.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from boilerack.core.ack import Reason
from boilerack.core.command import Command, CommandFormError, parse_command
from boilerack.core.profile import CommandSpec, Profile, ValueType

# Comparison tolerance for the step grid. Absolute and relative, to absorb
# floating-point representation artefacts without ever accepting a value that is
# really off-grid (e.g. 20.4 with a step of 0.5).
_GRID_ABS_TOL = 1e-9
_GRID_REL_TOL = 1e-9


@dataclass(frozen=True)
class ValidatedCommand:
    """Admitted command, resolved against the profile.

    `target` is the normalised value to write and then confirm: `int` for an
    integer role (e.g. `20.0` -> `20`), `float` for a float role.
    """

    command: Command
    spec: CommandSpec
    target: int | float


@dataclass(frozen=True)
class Rejection:
    """Validation rejection carrying a typed reason and a detail."""

    reason: Reason
    detail: str = ""


def _on_grid(value: float, minimum: float, step: float) -> bool:
    """Return true if `value` is on the grid `minimum + k*step` (integer k >= 0).

    Uses the nearest grid index and a robust comparison, instead of a naive
    floating-point modulo, which would fail on values such as 20.4.
    """
    index = round((value - minimum) / step)
    reconstructed = minimum + index * step
    return math.isclose(
        reconstructed, value, rel_tol=_GRID_REL_TOL, abs_tol=_GRID_ABS_TOL
    )


def _normalize_target(value: float, spec: CommandSpec) -> int | float:
    if spec.type is ValueType.INTEGER:
        # `value` is already on the integer grid (checked by the step): the
        # conversion is exact, with no silent rounding of an off-grid value.
        return int(round(value))
    return float(value)


def validate(payload: bytes, profile: Profile, now: datetime) -> ValidatedCommand | Rejection:
    """Validate a raw command against a profile, at instant `now`.

    Returns a `ValidatedCommand` if admitted, a `Rejection` otherwise. Never
    raises for merely invalid input: form errors are converted into typed
    `Rejection`s.
    """
    # Steps 1-3: form, type, finiteness.
    try:
        command = parse_command(payload)
    except CommandFormError as exc:
        return Rejection(exc.reason, exc.detail)

    # Role resolution (before bounds/step: meaningless without a surface).
    spec = profile.get(command.role)
    if spec is None:
        # Well-formed payload but role without a write surface (absent from the
        # profile): `unsupported_role`, never `invalid_payload`.
        return Rejection(
            Reason.UNSUPPORTED_ROLE, f"role unknown to the profile: {command.role!r}"
        )
    if not spec.writable:
        # Same reason for a role that is present but read-only; `detail` tells the
        # two cases apart. One reason, not two.
        return Rejection(
            Reason.UNSUPPORTED_ROLE,
            f"read-only role, no write surface: {command.role!r}",
        )

    value = float(command.value)

    # Step 4: bounds (inclusive).
    if value < spec.min or value > spec.max:
        return Rejection(
            Reason.INVALID_VALUE_OUT_OF_RANGE,
            f"value {command.value!r} outside [{spec.min}, {spec.max}]",
        )

    # Step 5: step (grid). The value is never rounded: off-grid = rejection.
    if not _on_grid(value, spec.min, spec.step):
        return Rejection(
            Reason.INVALID_STEP,
            f"value {command.value!r} off grid (min={spec.min}, step={spec.step})",
        )

    # Step 6: expiry.
    if now >= command.expires_at:
        return Rejection(
            Reason.EXPIRED, f"command expired: now={now} >= {command.expires_at}"
        )

    return ValidatedCommand(
        command=command,
        spec=spec,
        target=_normalize_target(value, spec),
    )
