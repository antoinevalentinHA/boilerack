"""Minimal fake profile for core tests (C3).

No real boiler command, no proprietary data: only generic roles whose bounds are
explicitly marked as fictitious. The real production profile lives in
`boilerack.core.production_profile`.
"""

from __future__ import annotations

from boilerack.core.profile import CommandSpec, Profile, ValueType

_FAKE_SOURCE = "fake C3 profile (test) — fictitious bounds, no production data"


def build_fake_profile() -> Profile:
    """Build a fake profile covering the C3 test cases.

    Roles:

    - `temp_consigne`: float, [10.0, 30.0], step 0.5, tolerance 0.2;
    - `mode`: integer, [0, 3], step 1, tolerance 0.0 (exact comparison);
    - `sonde`: read-only float (no write surface).
    """
    specs = [
        CommandSpec(
            role="temp_consigne",
            read="get_temp_consigne",
            write="set_temp_consigne",
            type=ValueType.FLOAT,
            min=10.0,
            max=30.0,
            step=0.5,
            confirm_tolerance=0.2,
            idempotent=True,
            bounds_source=_FAKE_SOURCE,
        ),
        CommandSpec(
            role="mode",
            read="get_mode",
            write="set_mode",
            type=ValueType.INTEGER,
            min=0,
            max=3,
            step=1,
            confirm_tolerance=0.0,
            idempotent=True,
            bounds_source=_FAKE_SOURCE,
        ),
        CommandSpec(
            role="sonde",
            read="get_sonde",
            write=None,
            type=ValueType.FLOAT,
            min=-50.0,
            max=150.0,
            step=0.1,
            confirm_tolerance=0.1,
            idempotent=True,
            bounds_source=_FAKE_SOURCE,
        ),
    ]
    return Profile(name="fake-c3", commands={spec.role: spec for spec in specs})
