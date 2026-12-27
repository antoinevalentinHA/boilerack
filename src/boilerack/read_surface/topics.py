"""Topic construction for the MQTT read surface.

Implements §3.2 (construction), §3.3 (prefix normalisation) and §11 (exact v1
surface) of the `c7-mqtt-read-contract.md` contract.

Two notions are **distinct** and must never be confused:

- a **syntactically valid** suffix: any string that `build_topic` accepts to join
  after a prefix;
- a suffix **of the v1 surface**: one of the thirteen in `V1_SUFFIXES`, the only
  authoritative enumeration. §11 is explicit: "Any other topic **MUST NOT** be
  published by the read surface."

`build_topic` is deliberately not restricted to those thirteen: respecting the
surface is a property of the publisher and its conformance tests, not of a string
assembler. This module exposes no registration, extension or plugin mechanism: the
v1 surface is closed.

Pure module: no clock, no network, no process, no state.
"""

from __future__ import annotations

import re
from typing import Final

__all__ = [
    "InvalidMqttTopic",
    "normalize_prefix",
    "build_topic",
    "TELEMETRY_SUFFIXES",
    "BRIDGE_SUFFIXES",
    "V1_SUFFIXES",
]


#: MQTT wildcards. §3.3 rejects them in a prefix; a publication topic cannot contain
#: any in the first place, so this applies to a suffix too.
_WILDCARDS: Final = ("+", "#")

#: Unicode control characters, category `Cc`: U+0000 (including `NUL`) to U+001F and
#: U+007F to U+009F. This is the definition of "control character" meant by §3.3, not
#: an additional prohibition.
_CONTROL_CHARS: Final = re.compile(r"[\x00-\x1f\x7f-\x9f]")


class InvalidMqttTopic(ValueError):
    """Rejected prefix or suffix.

    The module's only exception. No subclass is defined: distinguishing "invalid
    prefix" from "invalid suffix" would have no consumer today, and the message already
    carries the information.

    Messages are deterministic to ease testing, but are not a contractual public API:
    they may change without notice.
    """


# -- v1 surface -------------------------------------------------------------

#: The ten measurements retained in v1, in the order of the normative table §4.2.
TELEMETRY_SUFFIXES: Final[tuple[str, ...]] = (
    "telemetry/temperatures/outdoor",
    "telemetry/temperatures/supply",
    "telemetry/temperatures/dhw",
    "telemetry/dhw/setpoint",
    "telemetry/heating/setpoint",
    "telemetry/heating/reduced_reference",
    "telemetry/heating/curve/slope",
    "telemetry/heating/curve/shift",
    "telemetry/burner/modulation",
    "telemetry/burner/state",
)

#: The three service topics, in the order of the §11 summary.
#:
#: `bridge/heartbeat` does belong to the v1 surface, but §9 keeps it as **SHOULD**,
#: solely for backward compatibility, whereas the others are required. This nuance is
#: documentary: it has no consumer here and is therefore not encoded in a structure.
BRIDGE_SUFFIXES: Final[tuple[str, ...]] = (
    "bridge/online",
    "bridge/telemetry_status",
    "bridge/heartbeat",
)

#: The thirteen suffixes of the v1 surface (§11), in a stable order. The read surface
#: may publish no other value. Deliberately not listed here: `bridge/version`
#: (deferred, §13), the command and acknowledgements (transactional surface, §14),
#: `error/last` and `guard/*` (out of scope, §13), and a possible capabilities topic
#: (outside v1, §10).
V1_SUFFIXES: Final[tuple[str, ...]] = TELEMETRY_SUFFIXES + BRIDGE_SUFFIXES


# -- Prefix -----------------------------------------------------------------


def normalize_prefix(value: str) -> str:
    """Normalise a prefix according to the §3.3 table, or reject the input.

    Normalisations applied, and no others. §3.3: "No silent correction other than the
    normalisations in the table."

    - leading slash removed;
    - trailing slash removed;
    - consecutive slashes collapsed into one;
    - a multi-level prefix is accepted as is.

    Rejected: empty string, `+` or `#` wildcard, control character or `NUL`, prefix
    starting with `$`.

    The contract says nothing about spaces, including leading or trailing ones, or any
    printable Unicode character, so they are not forbidden here. Accepting them is the
    conservative behaviour; inventing a product restriction is not.
    """
    if not isinstance(value, str):
        # Programming error. `InvalidMqttTopic` derives from `ValueError`, consistent
        # with `InvalidCommandName` (C6), which treats non-text input the same way.
        raise InvalidMqttTopic(
            f"the prefix must be a string, got {type(value).__name__}"
        )

    _reject_forbidden(value, "prefix")

    # A single pass removes leading/trailing slashes and collapses consecutive ones:
    # empty segments are simply dropped.
    normalized = "/".join(segment for segment in value.split("/") if segment != "")

    if normalized == "":
        # Covers the empty string from the table, and input made only of slashes: the
        # effective prefix would be empty, hence no namespace, hence the collision risk
        # that §3.3 explicitly refuses.
        raise InvalidMqttTopic(
            "the prefix must not be empty: a namespace is required"
        )

    if normalized.startswith("$"):
        # Checked on the normalised prefix: `/$SYS` must be rejected just like `$SYS`,
        # since the resulting topic would start with `$`.
        raise InvalidMqttTopic(
            "a prefix starting with '$' targets a namespace reserved by the broker"
        )

    return normalized


# -- Suffix and assembly ----------------------------------------------------


def build_topic(prefix: str, suffix: str) -> str:
    """Assemble a topic: `<normalised_prefix>/<suffix>` (§3.2).

    The suffix is passed through **as is**, never normalised: §3.2 requires contractual
    suffixes to be invariant and they **MUST NOT** depend on the prefix value. A
    malformed suffix is therefore rejected, never corrected.
    """
    return f"{normalize_prefix(prefix)}/{_validate_suffix(suffix)}"


def _validate_suffix(suffix: str) -> str:
    """Validate the syntax of a suffix and return it unchanged.

    Rejected: non-text input, empty string, leading or trailing slash, consecutive
    slashes, wildcard, control character.

    `$` is not rejected here. §3.3 only forbids it at the start of a prefix, and a suffix
    is never at the start of a topic since the prefix always precedes it. The namespace
    reserved by the broker therefore cannot be reached through a suffix. None of the v1
    suffixes contains one.
    """
    if not isinstance(suffix, str):
        raise InvalidMqttTopic(
            f"the suffix must be a string, got {type(suffix).__name__}"
        )
    if suffix == "":
        raise InvalidMqttTopic("the suffix must not be empty")

    _reject_forbidden(suffix, "suffix")

    if suffix.startswith("/") or suffix.endswith("/"):
        raise InvalidMqttTopic(
            f"the suffix must not have a leading or trailing slash: {suffix!r}"
        )
    if "//" in suffix:
        raise InvalidMqttTopic(
            f"the suffix must not contain consecutive slashes: {suffix!r}"
        )
    return suffix


def _reject_forbidden(value: str, kind: str) -> None:
    """Reject MQTT wildcards and control characters."""
    for wildcard in _WILDCARDS:
        if wildcard in value:
            raise InvalidMqttTopic(
                f"the {kind} must not contain the MQTT wildcard {wildcard!r}"
            )
    if _CONTROL_CHARS.search(value):
        raise InvalidMqttTopic(f"the {kind} contains a control character")
