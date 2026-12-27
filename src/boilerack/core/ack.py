"""Acknowledgement (ACK) model and its serialisation.

Statuses and reasons are closed sets. Contract rules:

- `accepted` is not terminal; `applied`, `rejected` and `timeout` are;
- `reason` and `reason_class` are present only for `rejected`;
- `applied` is never emitted without a matching read-back (guaranteed by the
  engine, not by this model);
- every reason has a fixed class (`permanent` / `temporal` / `transient`).

JSON serialisation is compact, UTF-8 and deterministic (sorted keys), and
refuses `NaN` / `Infinity` (`allow_nan=False`).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum


class AckStatus(str, Enum):
    """Outcome of a transaction, as published to the requester."""

    ACCEPTED = "accepted"
    APPLIED = "applied"
    REJECTED = "rejected"
    TIMEOUT = "timeout"


class ReasonClass(str, Enum):
    """Nature of a rejection, to guide the requester's reaction, if any."""

    PERMANENT = "permanent"
    TEMPORAL = "temporal"
    TRANSIENT = "transient"


class Reason(str, Enum):
    """Minimal, closed set of rejection reasons."""

    INVALID_PAYLOAD = "invalid_payload"
    INVALID_TYPE = "invalid_type"
    # Numeric value that is not finite (`NaN`, `+Inf`, `-Inf`). The Python type is
    # a number; it is the value that is not finite, hence a reason distinct from
    # `invalid_type` (which means "not a number at all": boolean, string, object).
    # Permanent fault.
    INVALID_VALUE_NON_FINITE = "invalid_value_non_finite"
    INVALID_VALUE_OUT_OF_RANGE = "invalid_value_out_of_range"
    INVALID_STEP = "invalid_step"
    EXPIRED = "expired"
    BRIDGE_UNAVAILABLE = "bridge_unavailable"
    QUEUE_FULL = "queue_full"
    # Added in C3 (decision 1.b): the write command declared by the profile is not
    # recognised by the `vcontrold` transport actually installed. Permanent fault
    # of profile / configuration / compatibility. Not to be confused with
    # `invalid_payload` (malformed payload).
    UNSUPPORTED_COMMAND = "unsupported_command"
    # The role targeted by the command offers no write surface: either it is
    # absent from the profile, or it is declared read-only. The payload itself is
    # well formed, so this is not `invalid_payload`. Permanent fault (profile /
    # configuration). The textual `detail` tells the two cases apart (unknown role
    # vs non-writable role).
    UNSUPPORTED_ROLE = "unsupported_role"


# Fixed class of each reason. A reason has exactly one possible class: the
# caller is never allowed to pick a contradictory one.
REASON_CLASS: dict[Reason, ReasonClass] = {
    Reason.INVALID_PAYLOAD: ReasonClass.PERMANENT,
    Reason.INVALID_TYPE: ReasonClass.PERMANENT,
    Reason.INVALID_VALUE_NON_FINITE: ReasonClass.PERMANENT,
    Reason.INVALID_VALUE_OUT_OF_RANGE: ReasonClass.PERMANENT,
    Reason.INVALID_STEP: ReasonClass.PERMANENT,
    Reason.EXPIRED: ReasonClass.TEMPORAL,
    Reason.BRIDGE_UNAVAILABLE: ReasonClass.TRANSIENT,
    Reason.QUEUE_FULL: ReasonClass.TRANSIENT,
    Reason.UNSUPPORTED_COMMAND: ReasonClass.PERMANENT,
    Reason.UNSUPPORTED_ROLE: ReasonClass.PERMANENT,
}

_TERMINAL_STATUSES = frozenset(
    {AckStatus.APPLIED, AckStatus.REJECTED, AckStatus.TIMEOUT}
)


@dataclass(frozen=True)
class Ack:
    """Immutable acknowledgement of a transaction.

    Prefer the `accepted`, `applied`, `timeout` and `rejected` factories, which
    guarantee the invariants. The constructor re-checks them in any case.
    """

    request_id: str
    status: AckStatus
    reason: Reason | None = None
    reason_class: ReasonClass | None = None

    def __post_init__(self) -> None:
        if self.status is AckStatus.REJECTED:
            if self.reason is None:
                raise ValueError("a rejected ACK requires a reason.")
            expected = REASON_CLASS[self.reason]
            if self.reason_class is None:
                # Derive the class when it was not supplied.
                object.__setattr__(self, "reason_class", expected)
            elif self.reason_class is not expected:
                raise ValueError(
                    f"reason {self.reason.value} requires reason_class "
                    f"{expected.value}, got {self.reason_class.value}."
                )
        else:
            if self.reason is not None or self.reason_class is not None:
                raise ValueError(
                    f"a {self.status.value} ACK carries neither reason nor reason_class."
                )

    @property
    def is_terminal(self) -> bool:
        return self.status in _TERMINAL_STATUSES

    # -- factories -----------------------------------------------------------

    @classmethod
    def accepted(cls, request_id: str) -> "Ack":
        return cls(request_id=request_id, status=AckStatus.ACCEPTED)

    @classmethod
    def applied(cls, request_id: str) -> "Ack":
        return cls(request_id=request_id, status=AckStatus.APPLIED)

    @classmethod
    def timeout(cls, request_id: str) -> "Ack":
        return cls(request_id=request_id, status=AckStatus.TIMEOUT)

    @classmethod
    def rejected(cls, request_id: str, reason: Reason) -> "Ack":
        return cls(
            request_id=request_id,
            status=AckStatus.REJECTED,
            reason=reason,
            reason_class=REASON_CLASS[reason],
        )


def ack_to_dict(ack: Ack) -> dict[str, str]:
    """Minimal projection of an ACK to a serialisable dictionary.

    `reason` / `reason_class` appear only for a rejection.
    """
    data: dict[str, str] = {
        "request_id": ack.request_id,
        "status": ack.status.value,
    }
    if ack.status is AckStatus.REJECTED:
        assert ack.reason is not None and ack.reason_class is not None
        data["reason"] = ack.reason.value
        data["reason_class"] = ack.reason_class.value
    return data


def ack_to_json(ack: Ack) -> bytes:
    """Serialise an ACK to compact, UTF-8, deterministic JSON.

    - compact: no superfluous whitespace (`separators=(",", ":")`);
    - deterministic: sorted keys (`sort_keys=True`);
    - strict: `allow_nan=False` refuses `NaN` / `Infinity` (defence in depth; an
      ACK carries no float anyway);
    - UTF-8: `ensure_ascii=False`, then explicit encoding.
    """
    text = json.dumps(
        ack_to_dict(ack),
        separators=(",", ":"),
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
    )
    return text.encode("utf-8")
