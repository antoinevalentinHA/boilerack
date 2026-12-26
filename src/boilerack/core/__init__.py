"""Generic transactional core of `boilerack`.

This package holds the bridge's business logic, fully testable through the
interfaces and test doubles introduced in C2 (clock, `vcontrold` transport,
MQTT transport). It contains no real transport: no Paho, no socket, no
subprocess, no file access.

One responsibility per module:

- `command`: immutable model of an admitted command;
- `ack`: acknowledgement model, closed statuses, reasons and serialisation;
- `profile`: declarative schema of command roles;
- `validation`: generic, profile-driven validation;
- `dedup`: `in_flight` registry (volatile) and terminal cache (monotonic TTL);
- `engine`: transactional engine orchestrating the whole;
- `production_profile`: the roles that are actually writable in production.
"""

from __future__ import annotations

from boilerack.core.ack import (
    Ack,
    AckStatus,
    Reason,
    ReasonClass,
    ack_to_json,
)
from boilerack.core.command import Command, CommandFormError
from boilerack.core.dedup import InFlightRegistry, TerminalCache
from boilerack.core.engine import TransactionalCore
from boilerack.core.production_profile import (
    PRODUCTION_PROFILE_NAME,
    build_production_profile,
)
from boilerack.core.profile import CommandSpec, Profile, ProfileError, ValueType
from boilerack.core.validation import Rejection, ValidatedCommand, validate

__all__ = [
    "Ack",
    "AckStatus",
    "Reason",
    "ReasonClass",
    "ack_to_json",
    "Command",
    "CommandFormError",
    "InFlightRegistry",
    "TerminalCache",
    "TransactionalCore",
    "CommandSpec",
    "Profile",
    "ProfileError",
    "ValueType",
    "PRODUCTION_PROFILE_NAME",
    "build_production_profile",
    "Rejection",
    "ValidatedCommand",
    "validate",
]
