"""Serialisation of the scalar telemetry payload.

Implements §4.5 of the `c7-mqtt-read-contract.md` contract: "a unitless decimal
numeric string, using the point as separator and parseable as a finite number",
encoded in UTF-8.

A single function serves all measurements. It deliberately carries no notion of
integer or decimal form: §4.5 declares both forms conformant ("`28` and `28.0` are
conformant") and §11 declares the payload `decimal` for every measurement,
including those that §4.2 classes as `entier` (integer). A form field driving
serialisation would contradict §11.

This primitive does not know which measurement it serialises. It neither rounds
nor truncates, and does not check that a historically integer measurement receives
an integer value: that check would belong to a conformance layer that does not
exist and has no consumer today.

Pure module: no clock, no network, no process, no state, no locale dependency.
"""

from __future__ import annotations

__all__ = ["format_scalar"]

# Re-export: the implementation lives in the neutral module
# `boilerack.decimal_form`, because the adapter layer needs it and is not allowed
# to depend on this package. The name stays importable from here: §4.5 remains the
# contractual authority, `decimal_form` is only its technical home.
from boilerack.decimal_form import format_scalar

__all__ = ["format_scalar"]
