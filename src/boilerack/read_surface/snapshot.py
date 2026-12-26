"""Construction and serialisation of the `bridge/telemetry_status` snapshot.

Implements the §6.2 form, the §6.5 measurement model, the §6.6 public taxonomy and
the §7.2 freshness policy of the `c7-mqtt-read-contract.md` contract.

Two separate functions, like `ack_to_dict` / `ack_to_json` in C3: construction
returns a dictionary, testable field by field without parsing JSON; serialisation
applies the project's strict idiom.

Pure module: no MQTT, no read, no publication. The clock is injected; no system
clock is read here.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Final, Mapping, Sequence

from boilerack.clock import Clock
from boilerack.read_surface.measurements import MeasurementSpec
from boilerack.read_surface.state import MeasurementState, ReadSurfaceState
from boilerack.transport.vclient import TransportStatus

__all__ = ["PublicResult", "build_snapshot", "snapshot_to_json"]

#: Snapshot schema version (§6.3). Adding an optional field or a measurement entry
#: **MUST NOT** increment it; a removal, a type change or a change of semantics
#: **MUST** increment it.
_SCHEMA: Final = 1

#: RFC 3339 UTC form with a `Z` suffix, as required by §6.4 and shown in the §6.2
#: example, with one-second precision.
_TS_FORMAT: Final = "%Y-%m-%dT%H:%M:%SZ"


class PublicResult(str, Enum):
    """Public taxonomy of `last_result` (§6.6). Stable, contractual values."""

    OK = "ok"
    TIMEOUT = "timeout"
    DAEMON_UNREACHABLE = "daemon_unreachable"
    UNUSABLE_OUTPUT = "unusable_output"
    UNSUPPORTED_COMMAND = "unsupported_command"
    TRANSPORT_ERROR = "transport_error"


#: Explicit mapping from the six internal outcomes to the public taxonomy.
#:
#: `status.value` cannot be used: `TransportStatus.UNKNOWN_COMMAND.value` is
#: `"unknown_command"`, whereas the public value is `"unsupported_command"`. §6.6
#: also states that this mapping **MAY** evolve while the public values stay stable,
#: which is one more reason for it to be a table rather than a property of the
#: internal enumeration.
#:
#: Internal: no external API needs it.
_PUBLIC: Final[Mapping[TransportStatus, PublicResult]] = {
    TransportStatus.OK: PublicResult.OK,
    TransportStatus.TIMEOUT: PublicResult.TIMEOUT,
    TransportStatus.DAEMON_UNREACHABLE: PublicResult.DAEMON_UNREACHABLE,
    TransportStatus.UNUSABLE_OUTPUT: PublicResult.UNUSABLE_OUTPUT,
    TransportStatus.UNKNOWN_COMMAND: PublicResult.UNSUPPORTED_COMMAND,
    TransportStatus.TRANSPORT_ERROR: PublicResult.TRANSPORT_ERROR,
}


def _public(status: TransportStatus | None) -> str | None:
    if status is None:
        return None
    try:
        return _PUBLIC[status].value
    except KeyError as exc:  # pragma: no cover - guard against an added status
        raise ValueError(f"status with no public mapping: {status!r}") from exc


def _format_ts(moment: datetime) -> str:
    """Render an instant as RFC 3339 UTC with a `Z` suffix.

    A naive `datetime` is rejected: the `Z` suffix would be a lie. An instant in
    another time zone is converted, never reinterpreted.
    """
    if not isinstance(moment, datetime):
        raise ValueError(f"expected an instant, got {type(moment).__name__}")
    if moment.tzinfo is None or moment.tzinfo.utcoffset(moment) is None:
        raise ValueError("an instant without a time zone cannot be published")
    return moment.astimezone(timezone.utc).strftime(_TS_FORMAT)


def _age_s(condition: MeasurementState, monotonic_now: float, role: str) -> int | None:
    """Age of the last success, in whole seconds.

    `None` before any success. §6.5: "`age_s` null if and only if `last_success` is
    null".

    Measured on the monotonic clock, never as a difference of wall-clock timestamps:
    adjusting the system clock must not distort an age. The monotonic value itself is
    never published (§6.4).

    Truncated down to the second (`floor`): this is the number of whole seconds
    elapsed, the conventional reading of an age. §6.5 requires the type "integer ≥ 0".
    Accepted consequence: at the freshness boundary, the reported age may be
    optimistic by less than one second.
    """
    if condition.last_success_monotonic is None:
        return None
    delta = monotonic_now - condition.last_success_monotonic
    if delta < 0:
        raise ValueError(
            f"[{role}] the monotonic clock went backwards: {monotonic_now!r} < "
            f"{condition.last_success_monotonic!r}"
        )
    return math.floor(delta)


def _fresh(age: int | None, fresh_max_s: int) -> bool:
    """§6.5: `age_s` less than or equal to the threshold; the bound is inclusive.

    False before any success, which satisfies "`fresh` true implies `has_value`
    true". The comparison uses `age_s`, the published integer, and not the
    floating-point delta: the consumer must be able to redo the computation from what
    it reads.
    """
    return age is not None and age <= fresh_max_s


def build_snapshot(
    state: ReadSurfaceState,
    specs: Sequence[MeasurementSpec],
    clock: Clock,
) -> dict[str, Any]:
    """Build the §6.2 snapshot from the durable state.

    Four global keys (`schema`, `ts`, `chain`, `measurements`) and five per
    measurement: `has_value`, `fresh`, `last_success`, `age_s`, `last_result`. **No
    others.** In particular no scalar value: that lives on its own topic, and the
    snapshot describes the read state.

    Measurements appear in the order of `specs`. A role unknown to the state or
    repeated in `specs` is rejected.
    """
    ts = _format_ts(clock.now())
    monotonic_now = clock.monotonic()
    if isinstance(monotonic_now, bool) or not isinstance(monotonic_now, (int, float)):
        raise ValueError(
            f"clock.monotonic() must be numeric, got {type(monotonic_now).__name__}"
        )
    if not math.isfinite(monotonic_now):
        raise ValueError(f"clock.monotonic() must be finite: {monotonic_now!r}")

    measured: dict[str, Any] = {}
    for spec in specs:
        if spec.role not in state.measurements:
            raise ValueError(f"role missing from the state: {spec.role!r}")
        if spec.role in measured:
            raise ValueError(f"role repeated in specs: {spec.role!r}")
        condition = state.measurements[spec.role]
        age = _age_s(condition, float(monotonic_now), spec.role)
        measured[spec.role] = {
            "has_value": condition.has_value,
            "fresh": _fresh(age, spec.fresh_max_s),
            "last_success": (
                _format_ts(condition.last_success_wall)
                if condition.last_success_wall is not None
                else None
            ),
            "age_s": age,
            "last_result": _public(condition.last_result),
        }

    return {
        "schema": _SCHEMA,
        "ts": ts,
        "chain": {
            "status": state.chain_status.value,
            "cause": _public(state.chain_cause),
        },
        "measurements": measured,
    }


def snapshot_to_json(snapshot: Mapping[str, Any]) -> bytes:
    """Serialise the snapshot to compact, deterministic UTF-8 JSON.

    Same idiom as `boilerack.core.ack.ack_to_json`:

    - compact: `separators=(",", ":")`;
    - deterministic: `sort_keys=True`. Key order becomes independent of insertion
      order. The order shown in the §6.2 example is illustrative: the contract does
      not declare it normative;
    - strict: **`allow_nan=False`**. §6.2: "`allow_nan` forbidden";
    - UTF-8: `ensure_ascii=False`, then explicit encoding.

    `boilerack._legacy.primitives.json_dumps` is not reused: it does not pass
    `allow_nan=False` and therefore emits `NaN` and `Infinity`, which are not valid
    JSON. `provenance.md` classes that behaviour as an accident.
    """
    text = json.dumps(
        snapshot,
        separators=(",", ":"),
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
    )
    return text.encode("utf-8")
