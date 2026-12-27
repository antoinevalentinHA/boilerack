"""Declaration of the read surface measurements.

Implements the normative table §4.2 and the freshness policy §7.2 of the
`c7-mqtt-read-contract.md` contract.

Why not `CommandSpec`
    `boilerack.core.profile.CommandSpec` requires `min`, `max`, `step`,
    `confirm_tolerance` and above all `bounds_source`, the provenance of the
    bounds and step. The read contract sets none of these for its measurements:
    filling them in would mean inventing a provenance.

    The production profile (W4-D) does not change this. It only declares the
    writable roles, and its metadata is transactional: bounds, step and tolerance
    serve to validate a command and then confirm a read-back. The read surface
    consumes none of it, and most of its measurements are not in that profile.

    `MeasurementSpec` is therefore the right structure: separate, strictly limited
    to what the read surface consumes, and with no dependency on `Profile`.

Fields deliberately absent
    No unit, business type, scalar form, value, bounds, tolerance or bounds
    source. The §6.2 snapshot carries none of these, and C7-C1 established a
    uniform serialisation (§4.5 declares the integer and decimal forms both
    conformant, §11 declares the payload `decimal` for every measurement).

Pure module: no clock, no network, no process, no state.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Final, Sequence

__all__ = [
    "MeasurementSpec",
    "default_fresh_max",
    "check_snapshot_period",
    "V1_MEASUREMENTS",
]

#: Contractual factor of the default freshness threshold (§7.2). It is 3 rather
#: than 2 because the duration of a real read observed in C5 (2.7 to 4.0 s) is of
#: the same order as some periods.
_FRESH_FACTOR: Final = 3


def _check_positive_int(value: int, field: str) -> int:
    """Reject anything that is not a strictly positive integer.

    Booleans are rejected explicitly: `isinstance(True, int)` is `True` in Python,
    as in the C6 read adapter.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer: {value!r}")
    if value <= 0:
        raise ValueError(f"{field} must be strictly positive: {value!r}")
    return value


def _check_non_empty(value: str, field: str) -> str:
    if not isinstance(value, str) or value == "":
        raise ValueError(f"{field} must be a non-empty string: {value!r}")
    return value


def default_fresh_max(period_s: int) -> int:
    """Default freshness threshold for a target period: `3 × P` (§7.2)."""
    return _FRESH_FACTOR * _check_positive_int(period_s, "period_s")


class Projection(str, Enum):
    """Pure transformation applied to the value read, before serialisation.

    §4.5 requires a numeric payload: "a unitless decimal numeric string […]
    parseable as a finite number". A projection respects that: it turns one number
    into another. It only exists for quantities that a single transport read yields
    in several useful forms.

    - `IDENTITY`: the value read, as is. Default for every measurement;
    - `POSITIVE_TO_BINARY`: `1.0` if the value read is strictly positive, `0.0`
      otherwise. A numeric binary projection, never textual: the read surface does
      not publish `on` / `off`, and §4.5 is unchanged. Deriving a textual business
      state is up to the downstream consumer.

    The list is closed. A projection is not a free extension point: each one must be
    justifiable from the contract and testable without a clock.
    """

    IDENTITY = "identity"
    POSITIVE_TO_BINARY = "positive_to_binary"


def apply_projection(projection: Projection, value: float) -> float:
    """Apply a projection to a value read. Pure and total function."""
    if projection is Projection.POSITIVE_TO_BINARY:
        return 1.0 if value > 0 else 0.0
    return value


@dataclass(frozen=True)
class MeasurementSpec:
    """Declaration of one read surface measurement.

    - `role`: public identifier, index key of the snapshot (§6.2);
    - `read`: transport command, an opaque string never interpreted here;
    - `suffix`: contractual MQTT suffix (§11);
    - `period_s`: target publication period, not guaranteed (§4.2, §7);
    - `fresh_max_s`: freshness threshold, in seconds (§7.2);
    - `projection`: pure transformation applied to the value read before
      serialisation. `IDENTITY` for any measurement that publishes what it reads.

    State transitions depend only on the status and the snapshot is indexed by role:
    `read` and `suffix` are consumed only by the publisher.
    """

    role: str
    read: str
    suffix: str
    period_s: int
    fresh_max_s: int
    projection: Projection = Projection.IDENTITY

    def __post_init__(self) -> None:
        _check_non_empty(self.role, "role")
        _check_non_empty(self.read, "read")
        _check_non_empty(self.suffix, "suffix")
        _check_positive_int(self.period_s, "period_s")
        _check_positive_int(self.fresh_max_s, "fresh_max_s")
        if self.fresh_max_s <= self.period_s:
            # §7.2: "`fresh_max` **MUST** be strictly greater than `P`."
            # A contractual invariant, not a precaution added here.
            raise ValueError(
                f"[{self.role}] fresh_max_s ({self.fresh_max_s}) must be "
                f"strictly greater than period_s ({self.period_s})"
            )


def _check_collection(specs: Sequence[MeasurementSpec]) -> None:
    """Invariants of any collection of measurements.

    Nothing here imposes a number of entries: the size of the v1 surface is a fact
    about `V1_MEASUREMENTS` checked by the conformance tests, not a property of a
    generic declaration.

    Uniqueness of `read` is not required: nothing in the contract forbids two roles
    from sharing a command, and the two burner measurements of v1 do.
    """
    roles = [spec.role for spec in specs]
    if len(set(roles)) != len(roles):
        raise ValueError("roles in a measurement collection must be unique")
    suffixes = [spec.suffix for spec in specs]
    if len(set(suffixes)) != len(suffixes):
        raise ValueError("suffixes in a measurement collection must be unique")


def check_snapshot_period(
    specs: Sequence[MeasurementSpec], snapshot_period_s: int
) -> None:
    """Check §7.4: republication must not exceed freshness.

    "Republication period: **MUST** be less than or equal to the smallest
    `fresh_max` of the surface." The bound is therefore **dynamic**: it depends on
    the measurements actually declared, not on a constant.

    Single authority: this function is the only place in the repository where the
    rule is written. `ReadSurfacePublisher` delegates to it, and any caller wishing
    to validate a configuration before constructing anything must call it rather
    than recompute `min(fresh_max_s)`: a second copy would diverge at the first
    change of the surface.

    Empty surface: there is no bound, so nothing is checked. This behaviour was
    established by C7-C3B and is kept unchanged.

    Pure function: no clock, no network, no process.
    """
    if not specs:
        return
    smallest = min(spec.fresh_max_s for spec in specs)
    if snapshot_period_s > smallest:
        raise ValueError(
            f"snapshot_period_s ({snapshot_period_s}) must be less than or "
            f"equal to the smallest fresh_max_s of the surface ({smallest})"
        )


def _v1() -> tuple[MeasurementSpec, ...]:
    """Literal transcription of the normative table §4.2, in its order.

    `fresh_max_s` goes through `default_fresh_max` rather than a hand-written
    constant, so that the `3 × P` rule stays visible in the declaration.
    """
    rows = (
        ("outdoor_temperature", "getTempA", "telemetry/temperatures/outdoor", 30),
        ("supply_temperature", "getTempKist", "telemetry/temperatures/supply", 30),
        ("dhw_temperature", "getTempWWist", "telemetry/temperatures/dhw", 30),
        ("dhw_setpoint", "getTempWWsoll", "telemetry/dhw/setpoint", 60),
        ("heating_setpoint", "getTempRaumNorSollM1", "telemetry/heating/setpoint", 60),
        (
            "heating_reduced_reference",
            "getTempRaumRedSollM1",
            "telemetry/heating/reduced_reference",
            60,
        ),
        ("heating_curve_slope", "getNeigungM1", "telemetry/heating/curve/slope", 60),
        ("heating_curve_shift", "getNiveauM1", "telemetry/heating/curve/shift", 60),
        (
            "burner_modulation",
            "getBrennerStatus",
            "telemetry/burner/modulation",
            30,
            Projection.IDENTITY,
        ),
        (
            "burner_state",
            "getBrennerStatus",
            "telemetry/burner/state",
            30,
            Projection.POSITIVE_TO_BINARY,
        ),
    )
    specs = tuple(
        MeasurementSpec(
            role=entry[0],
            read=entry[1],
            suffix=entry[2],
            period_s=entry[3],
            fresh_max_s=default_fresh_max(entry[3]),
            projection=entry[4] if len(entry) > 4 else Projection.IDENTITY,
        )
        for entry in rows
    )
    _check_collection(specs)
    return specs


#: The ten v1 measurements (§4.2), in the order of the normative table. That is
#: also the order of `TELEMETRY_SUFFIXES` (§11), which a test cross-checks.
#:
#: The last two share the `getBrennerStatus` command: §4.3 reinstates them, one raw
#: and the other projected to a numeric binary. Sharing a command is allowed
#: (`_check_collection` does not forbid it), and the publisher memoises the read per
#: cycle so that it does not cost a second invocation.
V1_MEASUREMENTS: Final[tuple[MeasurementSpec, ...]] = _v1()
