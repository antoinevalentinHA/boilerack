"""Immutable model of a command admitted by the core.

Decoding the raw payload and validating its form are strictly separate from
execution: the execution path never receives an unvalidated dictionary.
`parse_command` turns raw bytes into an immutable `Command`, or raises
`CommandFormError` carrying a typed reason.

This module knows nothing of profiles, bounds or steps: it checks form only
(fields present, base types, canonical UUID, aware dates, finite non-boolean
numeric value). Business rules (bounds, step, expiry) live in
`boilerack.core.validation`.
"""

from __future__ import annotations

import json
import math
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from boilerack.core.ack import Reason

# Required fields, exactly these: no additional field is interpreted, and any
# unknown field fails decoding (invalid_payload).
REQUIRED_FIELDS: tuple[str, ...] = (
    "request_id",
    "ts",
    "expires_at",
    "source",
    "role",
    "value",
)


class CommandFormError(Exception):
    """Decoding / form validation failure carrying a typed reason.

    `reason` is one of the permanent form reasons: `invalid_payload`
    (unacceptable structure or field), `invalid_type` (non-numeric value:
    boolean, string, object) or `invalid_value_non_finite` (correctly typed
    number, but `NaN` / `+Inf` / `-Inf`).
    """

    def __init__(self, reason: Reason, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class Command:
    """Immutable command, validated in form only.

    - `request_id`: canonical lowercase UUID v4;
    - `ts` / `expires_at`: aware `datetime`;
    - `source` / `role`: non-empty strings;
    - `value`: finite number (never a boolean, never `NaN`/`Inf`). Keeps its
      original type (`int` or `float`); business normalisation (e.g. `20.0` ->
      integer `20`) happens later, according to the profile.
    """

    request_id: str
    ts: datetime
    expires_at: datetime
    source: str
    role: str
    value: int | float


def is_canonical_uuid4(text: object) -> bool:
    """Return true if `text` is a canonical lowercase UUID v4.

    Rejects uppercase forms, braces and other versions: the representation must
    be exactly the one returned by `str(uuid.UUID(...))`.
    """
    if not isinstance(text, str):
        return False
    if text != text.lower():
        return False
    try:
        parsed = uuid.UUID(text)
    except (ValueError, AttributeError, TypeError):
        return False
    return parsed.version == 4 and str(parsed) == text


def _require_aware_datetime(raw: object, field: str) -> datetime:
    if not isinstance(raw, str):
        raise CommandFormError(
            Reason.INVALID_PAYLOAD, f"{field} must be an ISO 8601 string."
        )
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        raise CommandFormError(
            Reason.INVALID_PAYLOAD, f"{field} is not an ISO 8601 date: {raw!r}"
        )
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise CommandFormError(
            Reason.INVALID_PAYLOAD, f"{field} must be timezone-aware: {raw!r}"
        )
    return parsed


def _require_numeric_value(raw: object) -> int | float:
    # `bool` is a subclass of `int`: refuse it before the numeric test, otherwise
    # `True`/`False` would pass for `1`/`0`.
    if isinstance(raw, bool):
        raise CommandFormError(
            Reason.INVALID_TYPE, "value must not be a boolean."
        )
    if not isinstance(raw, (int, float)):
        raise CommandFormError(
            Reason.INVALID_TYPE, f"value must be numeric, got {type(raw).__name__}."
        )
    # Finiteness is a separate step from type (see the validation order).
    # `NaN`/`Inf` are numbers (the type is correct) but not usable values: hence
    # their own reason, `invalid_value_non_finite`, rather than `invalid_type`.
    # An integer too large for a float (a few hundred digits) is refused for the same
    # reason as `1e999`, which JSON decoding turns into an infinity.
    try:
        finite = math.isfinite(raw)
    except OverflowError:
        raise CommandFormError(
            Reason.INVALID_VALUE_NON_FINITE, "value is too large to be represented."
        )
    if not finite:
        raise CommandFormError(
            Reason.INVALID_VALUE_NON_FINITE, f"value must be finite: {raw!r}"
        )
    return raw


def _require_non_empty_str(raw: object, field: str) -> str:
    if not isinstance(raw, str) or raw == "":
        raise CommandFormError(
            Reason.INVALID_PAYLOAD, f"{field} must be a non-empty string."
        )
    return raw


def decode_payload(payload: bytes) -> dict[str, Any]:
    """Decode raw bytes into a JSON object.

    Accepts only UTF-8 bytes representing a JSON object. Non-standard constants
    (`NaN`, `Infinity`) let through as the value are rejected at the finiteness
    step, with an explicit `invalid_value_non_finite` reason, rather than here:
    this keeps a clear boundary between "unreadable payload" and "non-finite
    value".
    """
    if not isinstance(payload, (bytes, bytearray)):
        raise CommandFormError(
            Reason.INVALID_PAYLOAD, "payload must be bytes."
        )
    try:
        text = bytes(payload).decode("utf-8")
    except UnicodeDecodeError:
        raise CommandFormError(Reason.INVALID_PAYLOAD, "payload is not UTF-8.")
    try:
        obj = json.loads(text)
    except (ValueError, RecursionError):
        # Not only `JSONDecodeError`: CPython refuses to convert an integer of more
        # than 4300 digits (`ValueError`) and gives up on a deeply nested document
        # (`RecursionError`). None of them may escape: an exception here would stop
        # the bridge, and a retained message would stop it again at every start.
        raise CommandFormError(Reason.INVALID_PAYLOAD, "payload is not valid JSON.")
    if not isinstance(obj, dict):
        raise CommandFormError(
            Reason.INVALID_PAYLOAD, "payload must be a JSON object."
        )
    return obj


def extract_request_id(payload: bytes) -> str:
    """Try to extract a `request_id` for ACK correlation.

    Returns the raw value if present and a string (even if it is not a canonical
    UUID), otherwise the empty string. Validates nothing: it only serves to label
    a rejection ACK when the payload is otherwise unacceptable. The actual
    validity of `request_id` is checked by `parse_command`.
    """
    try:
        obj = decode_payload(payload)
    except CommandFormError:
        return ""
    candidate = obj.get("request_id")
    return candidate if isinstance(candidate, str) else ""


def parse_command(payload: bytes) -> Command:
    """Decode a command and validate its form, or raise `CommandFormError`.

    Checks neither bounds, nor step, nor expiry, nor whether the role exists in
    the profile: only the structure and the base types.
    """
    obj = decode_payload(payload)

    keys = set(obj.keys())
    required = set(REQUIRED_FIELDS)
    missing = required - keys
    if missing:
        raise CommandFormError(
            Reason.INVALID_PAYLOAD,
            f"missing required field(s): {sorted(missing)}",
        )
    extra = keys - required
    if extra:
        raise CommandFormError(
            Reason.INVALID_PAYLOAD, f"uninterpreted field(s): {sorted(extra)}"
        )

    if not is_canonical_uuid4(obj["request_id"]):
        raise CommandFormError(
            Reason.INVALID_PAYLOAD,
            f"request_id must be a canonical lowercase UUID v4: {obj['request_id']!r}",
        )

    ts = _require_aware_datetime(obj["ts"], "ts")
    expires_at = _require_aware_datetime(obj["expires_at"], "expires_at")
    source = _require_non_empty_str(obj["source"], "source")
    role = _require_non_empty_str(obj["role"], "role")
    value = _require_numeric_value(obj["value"])

    return Command(
        request_id=obj["request_id"],
        ts=ts,
        expires_at=expires_at,
        source=source,
        role=role,
        value=value,
    )
