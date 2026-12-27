"""Home Assistant MQTT Discovery messages for the read surface (opt-in, read-only).

This module turns the declared measurements into retained MQTT Discovery
configurations, so that Home Assistant creates the entities by itself. It only
describes topics that the read surface already publishes: it adds no telemetry
topic and changes no payload.

Off by default
    `HomeAssistantConfig.discovery` is `False`. An installation that does not
    opt in publishes exactly the topics of the read contract
    (`docs/design/c7-mqtt-read-contract.md` §11) and nothing else.

Read-only on purpose
    No writable entity is ever announced. Writing to a boiler must stay an
    explicit decision of the operator: see `docs/home-assistant.md`.

What is not claimed
    Units are declared only where the quantity is known to be a temperature in
    degrees Celsius. The unit of `getBrennerStatus` has not been established
    (contract §4.3) and the heating-curve parameters have none, so these
    entities carry no unit rather than a guessed one.

Pure module: no clock, no network, no process, no state.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Final, Mapping, Sequence

from boilerack import __version__
from boilerack.read_surface.measurements import MeasurementSpec
from boilerack.read_surface.state import ChainStatus
from boilerack.read_surface.topics import build_topic, normalize_prefix

__all__ = ["HomeAssistantConfig", "build_discovery_messages"]

_PROJECT_URL: Final = "https://github.com/antoinevalentinHA/boilerack"

#: Characters MQTT Discovery accepts in a node id or an object id.
_NOT_ID_SAFE: Final = re.compile(r"[^a-zA-Z0-9_-]")

_TEMPERATURE: Final[Mapping[str, str]] = {
    "device_class": "temperature",
    "unit_of_measurement": "°C",
    "state_class": "measurement",
}

#: `role -> (component, entity name, role-specific fields)`. A measurement that
#: is missing here is still announced, as a plain sensor named after its role.
_ENTITIES: Final[Mapping[str, tuple[str, str, Mapping[str, str]]]] = {
    "outdoor_temperature": ("sensor", "Outdoor temperature", _TEMPERATURE),
    "supply_temperature": ("sensor", "Supply temperature", _TEMPERATURE),
    "dhw_temperature": ("sensor", "Hot water temperature", _TEMPERATURE),
    "dhw_setpoint": ("sensor", "Hot water setpoint", _TEMPERATURE),
    "heating_setpoint": ("sensor", "Heating setpoint", _TEMPERATURE),
    "heating_reduced_reference": ("sensor", "Reduced heating setpoint", _TEMPERATURE),
    "heating_curve_slope": ("sensor", "Heating curve slope", {"icon": "mdi:chart-line"}),
    "heating_curve_shift": ("sensor", "Heating curve shift", {"icon": "mdi:arrow-up-down"}),
    "burner_modulation": (
        "sensor",
        "Burner modulation",
        {"icon": "mdi:fire", "state_class": "measurement"},
    ),
    "burner_state": (
        "binary_sensor",
        "Burner",
        {
            "device_class": "running",
            # The payload is a decimal number (contract §4.5): compare it as one
            # instead of relying on a particular spelling such as `1` or `1.0`.
            "value_template": "{{ 'ON' if value | float(0) > 0 else 'OFF' }}",
        },
    ),
}


@dataclass(frozen=True)
class HomeAssistantConfig:
    """Home Assistant integration settings. Discovery is off by default."""

    discovery: bool = False
    discovery_prefix: str = "homeassistant"

    def __post_init__(self) -> None:
        if type(self.discovery) is not bool:
            raise ValueError(f"discovery must be a boolean: {self.discovery!r}")
        object.__setattr__(
            self, "discovery_prefix", normalize_prefix(self.discovery_prefix)
        )


def build_discovery_messages(
    config: HomeAssistantConfig, prefix: str, specs: Sequence[MeasurementSpec]
) -> tuple[tuple[str, bytes], ...]:
    """Return the `(topic, payload)` pairs to publish retained, or nothing if disabled.

    `prefix` is the read-surface prefix. It is unique per installation on a
    broker, so entity identifiers derive from it: they survive a change of
    `client_id` and stay distinct from those of a second boiler. Identifiers accept
    few characters: when some had to be replaced, a digest of the prefix is appended,
    so that `boiler/1` and `boiler_1` remain two devices.

    `expire_after` equals the freshness limit of each measurement. Home Assistant
    therefore marks a value unavailable when readings stop succeeding, even
    though the last value is retained and the bridge itself is still online.
    """
    if not config.discovery:
        return ()

    prefix = normalize_prefix(prefix)
    safe = _NOT_ID_SAFE.sub("_", prefix)
    if safe != prefix:
        safe += "_" + hashlib.sha256(prefix.encode()).hexdigest()[:8]
    node_id = "boilerack_" + safe
    online_topic = build_topic(prefix, "bridge/online")
    availability: dict[str, Any] = {
        "availability_topic": online_topic,
        "payload_available": "online",
        "payload_not_available": "offline",
    }
    common: dict[str, Any] = {
        "qos": 1,
        "device": {
            "identifiers": [node_id],
            "name": "Boilerack",
            "sw_version": __version__,
            "configuration_url": _PROJECT_URL,
        },
        "origin": {"name": "boilerack", "sw": __version__, "url": _PROJECT_URL},
    }

    messages: list[tuple[str, bytes]] = []

    def announce(component: str, object_id: str, fields: Mapping[str, Any]) -> None:
        payload = {**common, "unique_id": f"{node_id}_{object_id}", **fields}
        topic = f"{config.discovery_prefix}/{component}/{node_id}/{object_id}/config"
        messages.append((topic, _to_json(payload)))

    for spec in specs:
        component, name, extra = _ENTITIES.get(
            spec.role, ("sensor", spec.role.replace("_", " ").capitalize(), {})
        )
        announce(
            component,
            _NOT_ID_SAFE.sub("_", spec.role),
            {
                "name": name,
                "state_topic": build_topic(prefix, spec.suffix),
                "expire_after": spec.fresh_max_s,
                **availability,
                **extra,
            },
        )

    # No availability here: this entity *is* the availability, and must read
    # "off" rather than "unavailable" when the bridge goes away.
    announce(
        "binary_sensor",
        "bridge_online",
        {
            "name": "Bridge",
            "state_topic": online_topic,
            "payload_on": "online",
            "payload_off": "offline",
            "device_class": "connectivity",
            "entity_category": "diagnostic",
        },
    )
    announce(
        "sensor",
        "read_chain",
        {
            "name": "Read chain",
            "state_topic": build_topic(prefix, "bridge/telemetry_status"),
            "value_template": "{{ value_json.chain.status }}",
            "device_class": "enum",
            "options": [status.value for status in ChainStatus],
            "entity_category": "diagnostic",
            **availability,
        },
    )
    return tuple(messages)


def _to_json(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(
        payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False, allow_nan=False
    ).encode("utf-8")
