"""Durable state of the read surface and cycle completion.

Implements the §6.5 measurement model, the §7.3 freshness policy and the §8.2
summary chain status of the `c7-mqtt-read-contract.md` contract.

No scalar value is retained
    This is deliberate. The §6.2 snapshot carries no value; no clause requires
    re-broadcasting a scalar without a new read; §7.4 prescribes republication of the
    snapshot only; the contract does not address reconnection and lists the broker's
    retention policy among the unknowns (§15.5). A value field would therefore have no
    consumer, and would invite silent republication of a stale value, which §12
    forbids presenting as fresh.

    The value of a successful read belongs to the cycle scope of its producer: it goes
    from the `ReadResult` to the scalar payload without passing through the state. The
    state is a projection of outcomes, not a conduit for values.

Two functions, not one
    After a successful read, §4.6 requires this order: publish the scalar, then update
    the state of that measurement, then publish the snapshot. A single call at the end
    of the cycle would make this per-measurement sequence impossible. `record_result`
    therefore applies the transition of one measurement (success or failure, since §7.3
    requires `last_result` to be updated on failure), and `complete_cycle` only derives
    `chain`, which §8.2 defines on the last completed cycle.

Pure module: no read, no MQTT, no publication. The clock is injected; no system
clock is read here.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from types import MappingProxyType
from typing import Final, Mapping, Sequence

from boilerack.clock import Clock
from boilerack.read_surface.measurements import MeasurementSpec
from boilerack.transport.vclient import TransportStatus

__all__ = [
    "ChainStatus",
    "MeasurementState",
    "ReadSurfaceState",
    "record_result",
    "complete_cycle",
]


class ChainStatus(str, Enum):
    """Summary status of the read chain (§8.2). Three statuses, no more."""

    OK = "ok"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"


#: Contractual severity order of `chain.cause` (§8.2), from most to least severe.
#: What affects the whole chain comes first, what affects a single command comes
#: last. Internal: no external API needs it.
_SEVERITY: Final[tuple[TransportStatus, ...]] = (
    TransportStatus.DAEMON_UNREACHABLE,
    TransportStatus.TRANSPORT_ERROR,
    TransportStatus.TIMEOUT,
    TransportStatus.UNUSABLE_OUTPUT,
    TransportStatus.UNKNOWN_COMMAND,
)


def _check_status(status: object, field_name: str) -> TransportStatus:
    if not isinstance(status, TransportStatus):
        raise ValueError(
            f"{field_name} must be a TransportStatus, got {type(status).__name__}"
        )
    return status


def _check_aware_utc(moment: datetime, field_name: str) -> datetime:
    """Reject a naive `datetime` and normalise to UTC.

    §6.4 requires a UTC instant. A naive `datetime` would be published with a false
    `Z` suffix: it is rejected, never guessed.
    """
    if not isinstance(moment, datetime):
        raise ValueError(
            f"{field_name} must be a datetime, got {type(moment).__name__}"
        )
    if moment.tzinfo is None or moment.tzinfo.utcoffset(moment) is None:
        raise ValueError(f"{field_name} must carry an explicit time zone")
    return moment.astimezone(timezone.utc)


def _check_finite(value: float, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{field_name} must be numeric, got {type(value).__name__}"
        )
    if not math.isfinite(value):
        raise ValueError(f"{field_name} must be finite: {value!r}")
    return float(value)


@dataclass(frozen=True)
class MeasurementState:
    """Durable state of one measurement. Three fields and nothing else.

    - `last_success_wall`: wall-clock instant of the last success, in UTC, published
      as is in `last_success` (§6.5);
    - `last_success_monotonic`: monotonic instant of the same success. **Never
      published**. §6.4: "A monotonic clock **MUST NOT** be exposed." It only serves to
      compute `age_s`, which is thus insensitive to system clock adjustments;
    - `last_result`: outcome of the last attempt (§6.5), success or failure.

    `has_value` is derived, never stored: the inconsistent state
    `has_value=True / last_success=None` is therefore structurally impossible, as the
    equivalence stated in §6.5 requires.
    """

    last_success_wall: datetime | None = None
    last_success_monotonic: float | None = None
    last_result: TransportStatus | None = None

    def __post_init__(self) -> None:
        wall, mono = self.last_success_wall, self.last_success_monotonic
        if (wall is None) != (mono is None):
            raise ValueError(
                "the two success timestamps must be set together "
                "or null together"
            )
        if wall is not None:
            object.__setattr__(
                self, "last_success_wall", _check_aware_utc(wall, "last_success_wall")
            )
        if mono is not None:
            object.__setattr__(
                self,
                "last_success_monotonic",
                _check_finite(mono, "last_success_monotonic"),
            )
        if self.last_result is not None:
            _check_status(self.last_result, "last_result")

    @property
    def has_value(self) -> bool:
        """§6.5: `has_value` true is equivalent to `last_success` not null."""
        return self.last_success_wall is not None


@dataclass(frozen=True)
class ReadSurfaceState:
    """Durable state of the whole read surface.

    At construction, `measurements` is replaced by a read-only view over a private
    copy: a `dict` placed in a frozen dataclass would remain mutable from outside,
    defeating the purpose of `frozen=True`.
    """

    measurements: Mapping[str, MeasurementState]
    chain_status: ChainStatus = ChainStatus.UNAVAILABLE
    chain_cause: TransportStatus | None = None
    cycle_completed: bool = False

    def __post_init__(self) -> None:
        private = dict(self.measurements)
        for role, condition in private.items():
            if not isinstance(role, str) or role == "":
                raise ValueError(f"invalid role in the state: {role!r}")
            if not isinstance(condition, MeasurementState):
                raise ValueError(f"[{role}] expected a state of type MeasurementState")
        object.__setattr__(self, "measurements", MappingProxyType(private))

        if not isinstance(self.chain_status, ChainStatus):
            raise ValueError(f"invalid chain_status: {self.chain_status!r}")
        if self.chain_cause is not None:
            _check_status(self.chain_cause, "chain_cause")
        if self.chain_status is ChainStatus.OK and self.chain_cause is not None:
            # §8.2: "`chain.cause`: `null` if `status` is `ok`."
            raise ValueError("chain_cause must be null when chain_status is ok")

    @classmethod
    def initial(cls, specs: Sequence[MeasurementSpec]) -> "ReadSurfaceState":
        """Startup state: no attempt, no completed cycle.

        §7.3: before the first read, each measurement carries `has_value: false`,
        `fresh: false`, `last_result: null`. §8.2: before the first completed cycle, the
        chain carries `unavailable` and a null cause: "the absence of a result is not a
        failure".
        """
        return cls(measurements={spec.role: MeasurementState() for spec in specs})

    def _replace_measurement(
        self, role: str, condition: MeasurementState
    ) -> "ReadSurfaceState":
        replaced = dict(self.measurements)
        replaced[role] = condition
        return ReadSurfaceState(
            measurements=replaced,
            chain_status=self.chain_status,
            chain_cause=self.chain_cause,
            cycle_completed=self.cycle_completed,
        )


def record_result(
    state: ReadSurfaceState,
    role: str,
    status: TransportStatus,
    clock: Clock,
) -> ReadSurfaceState:
    """Apply the transition of one measurement and return a new state.

    Receives no scalar value: the transition depends only on the outcome.

    - `OK`: both timestamps are set on the same logical event (a single call to `now()`
      and a single call to `monotonic()`) and `last_result` becomes `OK`;
    - any non-`OK` status: the success timestamps stay unchanged and only `last_result`
      is updated. §7.3: "Isolated failure → no scalar publication; `last_result`
      updated; `fresh` stays true as long as `age_s ≤ fresh_max`." A failure does not
      make a value stale.

    Every other measurement stays unchanged. `chain` is not touched: it is derived when
    the cycle completes (§8.2).
    """
    if role not in state.measurements:
        raise ValueError(f"role unknown to the state: {role!r}")
    _check_status(status, "status")

    current_step = state.measurements[role]
    if status is not TransportStatus.OK:
        return state._replace_measurement(
            role,
            MeasurementState(
                last_success_wall=current_step.last_success_wall,
                last_success_monotonic=current_step.last_success_monotonic,
                last_result=status,
            ),
        )

    wall = _check_aware_utc(clock.now(), "clock.now()")
    mono = _check_finite(clock.monotonic(), "clock.monotonic()")
    if (
        current_step.last_success_monotonic is not None
        and mono < current_step.last_success_monotonic
    ):
        # Clamping to zero would publish maximum freshness for a broken clock, the
        # worst possible lie. Reject rather than correct. The check is local to the
        # measurement: no global clock consistency between different measurements is
        # assumed.
        raise ValueError(
            f"[{role}] the monotonic clock went backwards: {mono!r} < "
            f"{current_step.last_success_monotonic!r}"
        )

    return state._replace_measurement(
        role,
        MeasurementState(
            last_success_wall=wall,
            last_success_monotonic=mono,
            last_result=TransportStatus.OK,
        ),
    )


def complete_cycle(
    state: ReadSurfaceState,
    results: Mapping[str, TransportStatus],
) -> ReadSurfaceState:
    """Complete a cycle and derive `chain` (§8.2). Touches no measurement.

    Reads no clock: completion is a pure derivation.

    `results` describes the attempts of the cycle. Each status must match the current
    `last_result` of its measurement: this check turns the apparent redundancy with
    `record_result` into a consistency check.

    Accepted limit: duplicates cannot be detected here. A `Mapping` literal has already
    overwritten any repeated key before the call, so `complete_cycle` cannot know that a
    role was attempted twice. The guarantee "a role at most once per cycle" belongs to
    the caller that collects the results, or would require a separate sequential API. It
    is not claimed here.

    An empty set is rejected. §8.2 defines a cycle as the attempt to read "the
    measurements due at that instant"; an empty set would vacuously satisfy "completed"
    and flip `chain` to `unavailable`, a clear regression. The rejection forces the
    caller not to complete a cycle when nothing is due.
    """
    if not isinstance(results, Mapping):
        raise ValueError(
            f"results must be a Mapping, got {type(results).__name__}"
        )
    if len(results) == 0:
        raise ValueError(
            "an empty cycle is not a cycle: no measurement was attempted"
        )

    for role, status in results.items():
        if role not in state.measurements:
            raise ValueError(f"role unknown to the state: {role!r}")
        _check_status(status, f"results[{role!r}]")
        current_step = state.measurements[role].last_result
        if current_step is not status:
            raise ValueError(
                f"[{role}] inconsistency: the cycle reports {status.value!r} "
                f"but last_result is {current_step.value if current_step else None!r}; "
                "record_result was not called for this attempt"
            )

    failures = [s for s in results.values() if s is not TransportStatus.OK]
    success = len(results) - len(failures)

    if success == 0:
        status_value = ChainStatus.UNAVAILABLE
    elif failures:
        status_value = ChainStatus.DEGRADED
    else:
        status_value = ChainStatus.OK

    cause = None if status_value is ChainStatus.OK else _most_severe(failures)

    return ReadSurfaceState(
        measurements=dict(state.measurements),
        chain_status=status_value,
        chain_cause=cause,
        cycle_completed=True,
    )


def _most_severe(failures: Sequence[TransportStatus]) -> TransportStatus:
    """Most severe non-`OK` status of the cycle, in §8.2 order."""
    for candidate_value in _SEVERITY:
        if candidate_value in failures:
            return candidate_value
    # Unreachable: `_SEVERITY` covers the five non-`OK` values of `TransportStatus`.
    # A test checks this against the actual enumeration.
    raise ValueError(f"failure status outside the severity order: {failures!r}")
