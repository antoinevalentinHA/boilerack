"""Declarative profile: minimal schema of command roles.

A profile maps generic roles to narrow technical specifications. It contains no
proprietary data: no Optolink address, no length, no unit code. The `read` /
`write` command names are opaque strings passed as is to the transport.

Each specification carries the provenance of its bounds and step
(`bounds_source`), so that no bound is introduced without a source.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum


class ValueType(str, Enum):
    """Numeric type of a command value."""

    INTEGER = "integer"
    FLOAT = "float"


class ProfileError(Exception):
    """Invalid profile schema (a declaration fault, not an execution one)."""


def _check_finite(value: float, field: str, role: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ProfileError(f"[{role}] {field} must be finite: {value!r}")
    return number


@dataclass(frozen=True)
class CommandSpec:
    """Specification of a command role.

    - `read`: transport command used to read the value back (required);
    - `write`: transport command used to write; `None` => read-only role, with
      no write surface;
    - `type`: `integer` or `float`;
    - `min` / `max`: inclusive bounds;
    - `step`: step of the grid of admissible values (> 0);
    - `confirm_tolerance`: read-back confirmation tolerance (>= 0);
    - `idempotent`: v1 exposes idempotent commands only (must be `True`);
    - `bounds_source`: provenance of the bounds and step (non-empty string).
    """

    role: str
    read: str
    write: str | None
    type: ValueType
    min: float
    max: float
    step: float
    confirm_tolerance: float
    idempotent: bool
    bounds_source: str

    def __post_init__(self) -> None:
        role = self.role
        if not role:
            raise ProfileError("a role must have a non-empty identifier.")
        if not self.read:
            raise ProfileError(f"[{role}] read must be a non-empty command.")
        if self.write is not None and self.write == "":
            raise ProfileError(f"[{role}] empty write: use None for a read-only role.")
        if not isinstance(self.type, ValueType):
            raise ProfileError(f"[{role}] unknown type: {self.type!r}")
        if not self.idempotent:
            raise ProfileError(
                f"[{role}] v1 exposes idempotent commands only."
            )
        if not self.bounds_source:
            raise ProfileError(
                f"[{role}] bounds_source is required: provenance of the bounds and step."
            )

        low = _check_finite(self.min, "min", role)
        high = _check_finite(self.max, "max", role)
        step = _check_finite(self.step, "step", role)
        tol = _check_finite(self.confirm_tolerance, "confirm_tolerance", role)
        if low > high:
            raise ProfileError(f"[{role}] min ({low}) must be <= max ({high}).")
        if step <= 0:
            raise ProfileError(f"[{role}] step must be strictly positive: {step!r}")
        if tol < 0:
            raise ProfileError(f"[{role}] confirm_tolerance must be >= 0: {tol!r}")

        if self.type is ValueType.INTEGER:
            for name, number in (("min", low), ("max", high), ("step", step)):
                if not float(number).is_integer():
                    raise ProfileError(
                        f"[{role}] type integer requires {name} to be an integer: {number!r}"
                    )

    @property
    def writable(self) -> bool:
        """True if the role exposes a write surface."""
        return self.write is not None


@dataclass(frozen=True)
class Profile:
    """Set of command roles, indexed by role identifier."""

    name: str
    commands: dict[str, CommandSpec]

    def __post_init__(self) -> None:
        if not self.name:
            raise ProfileError("a profile must have a non-empty name.")
        for role, spec in self.commands.items():
            if spec.role != role:
                raise ProfileError(
                    f"role key {role!r} != CommandSpec.role {spec.role!r}."
                )

    def get(self, role: str) -> CommandSpec | None:
        """Specification of the role, or `None` if unknown to the profile."""
        return self.commands.get(role)
