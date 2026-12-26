"""Production profile: the roles that are actually writable (lot W4-D).

Counterpart of `boilerack.testing.fake_profile`, for the real boiler. This
module contains data only: the schema and its invariants stay in
`boilerack.core.profile`, and nothing already validated there is validated here.

The four roles: replacement parity
    The legacy bridge wrote four roles in production, all actually used by its
    downstream consumers. The profile declares all four: without them,
    Boilerack could not replace the bridge, only accompany it.

    The "single writable role" limit was lifted by human decision, for the sake
    of replacement parity. It had a rationale, part of which still stands: see
    the reservation below.

Reservation: characterisation, and what is not proven
    Only one of the four writes was characterised in the sense of W4-C: that of
    `setNiveauM1`, by the field campaign of 22 August 2026, later confirmed by
    G.2 and W4-S. W4-C §15 states it plainly: "it proves nothing beyond
    `setNiveauM1`".

    The other three were written daily by the legacy bridge, so their behaviour
    has been exercised, but W4-C did not observe their transport response under
    protocol. The first real write emitted by Boilerack on each of them falls,
    in the sense of W4-F, under the same authorisation regime as the earlier
    ones.

    Declaring a role does not write it: the transactional surface stays closed
    until `[transaction_surface].enabled` is persisted as `true`.

Why there is no read-only role
    `CommandSpec` accepts `write=None`, and the fake profile uses it to cover a
    rejection case. In production, the read surface does not consume `Profile`:
    it has its own declaration, `read_surface/measurements.py`, which explains
    why. A read-only role would therefore have no consumer here.

Role vocabulary: reused, not invented
    `heating_curve_shift` was not coined for the occasion. The normative
    authority is `c7-mqtt-read-contract.md` §4.2, whose table already maps this
    role to `getNiveauM1` and qualifies it as an integer, which this profile
    corroborates from another source, A5 §5.3.

    `read_surface/measurements.py` is a transcription of it, not the authority:
    that module and this one transcribe the same contract for two different
    uses. A test cross-checks the two transcriptions, not to establish the name
    but to detect any divergence. A second vocabulary for a single quantity
    would be immediate debt.

What this module does not decide
    Neither the signature of a successful invocation, nor the classification of
    a transport outcome: W4-A §9 is the authority for those, and the write
    adapter (`boilerack.adapters.vclient_write`) implements it. A profile
    declares quantities; it does not read process output.

    Nor the business verdict. `confirm_tolerance` feeds the core's read-back
    (C3); it does not say that a value was applied.

Boundary
    Building this profile activates nothing. `build_transaction_surface` also
    requires a writing `VClient`. Composition belongs to W4-E, the field
    switch-over to W4-F.
"""

from __future__ import annotations

from typing import Final

from boilerack.core.profile import CommandSpec, Profile, ValueType

__all__ = ["PRODUCTION_PROFILE_NAME", "build_production_profile"]

#: Profile name, modelled on `fake-c3`: usage and version, nothing more.
PRODUCTION_PROFILE_NAME: Final = "production-v1"

#: Provenance of the bounds, step and tolerance. `CommandSpec` requires it to be
#: non-empty precisely so that no bound enters without a citable source.
#:
#: The sources come from the same pair: the arsenal documentation of the
#: `boiler_pi` bridge, and the code of the legacy bridge itself, the only
#: executable witness of the bounds it applied in production.
_SHIFT_BOUNDS_SOURCE: Final = (
    "arsenal — 00_documentation_arsenal/outils_externes/boiler_pi/mqtt.md §5.3 "
    "(type int, bounds [-13, 40], step 1, zero confirmation tolerance); "
    "role and read command: c7-mqtt-read-contract.md §4.2; "
    "write characterised by w4c-write-capture-protocol.md §16"
)

_DHW_BOUNDS_SOURCE: Final = (
    "legacy bridge boiler_mqtt.py v0.5, DHW_SETPOINT_MIN/MAX = [10, 60], "
    "integer normalisation; role and read command: "
    "c7-mqtt-read-contract.md §4.2; write NOT characterised in the sense of W4-C"
)

_HEATING_BOUNDS_SOURCE: Final = (
    "legacy bridge boiler_mqtt.py v0.5, HEATING_TEMPERATURE_MIN/MAX = "
    "[5, 30], integer normalisation; role and read command: "
    "c7-mqtt-read-contract.md §4.2; write NOT characterised in the sense of W4-C"
)

_SLOPE_BOUNDS_SOURCE: Final = (
    "legacy bridge boiler_mqtt.py v0.5, CURVE_SLOPE_MIN/MAX = [0.2, 3.5], "
    "CURVE_SLOPE_STEP = 0.1, representation tolerance 1e-9; role and "
    "read command: c7-mqtt-read-contract.md §4.2; write NOT "
    "characterised in the sense of W4-C"
)


def build_production_profile() -> Profile:
    """Build the production profile.

    Four roles, exactly those the legacy bridge wrote in production:

    - `dhw_setpoint`: domestic hot water setpoint, `getTempWWsoll` /
      `setTempWWsoll`, integer, [10, 60], step 1;
    - `heating_setpoint`: heating setpoint of circuit M1,
      `getTempRaumNorSollM1` / `setTempRaumNorSollM1`, integer, [5, 30], step 1;
    - `heating_curve_shift`: parallel shift of the heating curve, `getNiveauM1` /
      `setNiveauM1`, integer, [-13, 40], step 1;
    - `heating_curve_slope`: slope of the heating curve, `getNeigungM1` /
      `setNeigungM1`, float, [0.2, 3.5], step 0.1.

    Confirmation tolerance
        Zero for the three integer roles: the read-back confirms by exact
        equality, which `_confirms` already applies to every integer role.

        For the slope, the only float, the tolerance is `1e-9`: a tolerance of
        representation, not of value. The legacy bridge uses the same order of
        magnitude for the same reason: `0.1` has no exact binary representation,
        and strict equality would reject read-backs that are in fact correct. It
        tolerates no business deviation: two slope steps are `0.1` apart, one
        hundred million times this tolerance.

    Deliberate difference from the legacy bridge
        The legacy bridge rounds the received value before bounding it
        (`int(round(float(value)))`, `round(float(value), 1)`). Boilerack
        rejects: an off-grid value is refused, never adjusted. The "reject,
        never clamp" doctrine of `core/validation.py` prevails, and it is
        stricter: a consumer sending `20.4` as a setpoint used to get a silent
        `20`; it now gets an explicit rejection.

    The function takes no parameter and reads no file: the profile is a protocol
    constant, not installation configuration. Nothing here is specific to a
    deployment: no host, port, path or topic.
    """
    dhw_setpoint = CommandSpec(
        role="dhw_setpoint",
        read="getTempWWsoll",
        write="setTempWWsoll",
        type=ValueType.INTEGER,
        min=10,
        max=60,
        step=1,
        confirm_tolerance=0.0,
        idempotent=True,
        bounds_source=_DHW_BOUNDS_SOURCE,
    )
    heating_setpoint = CommandSpec(
        role="heating_setpoint",
        read="getTempRaumNorSollM1",
        write="setTempRaumNorSollM1",
        type=ValueType.INTEGER,
        min=5,
        max=30,
        step=1,
        confirm_tolerance=0.0,
        idempotent=True,
        bounds_source=_HEATING_BOUNDS_SOURCE,
    )
    curve_shift = CommandSpec(
        role="heating_curve_shift",
        read="getNiveauM1",
        write="setNiveauM1",
        type=ValueType.INTEGER,
        min=-13,
        max=40,
        step=1,
        confirm_tolerance=0.0,
        idempotent=True,
        bounds_source=_SHIFT_BOUNDS_SOURCE,
    )
    curve_slope = CommandSpec(
        role="heating_curve_slope",
        read="getNeigungM1",
        write="setNeigungM1",
        type=ValueType.FLOAT,
        min=0.2,
        max=3.5,
        step=0.1,
        confirm_tolerance=1e-9,
        idempotent=True,
        bounds_source=_SLOPE_BOUNDS_SOURCE,
    )
    roles = (dhw_setpoint, heating_setpoint, curve_shift, curve_slope)
    return Profile(
        name=PRODUCTION_PROFILE_NAME,
        commands={spec.role: spec for spec in roles},
    )
