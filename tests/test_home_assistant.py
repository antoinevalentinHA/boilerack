"""Opt-in MQTT Discovery: what is announced, and above all what never changes."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from boilerack import runtime
from boilerack.config import ConfigurationError, load_config
from boilerack.connection_state import ConnectionState
from boilerack.home_assistant import HomeAssistantConfig, build_discovery_messages
from boilerack.read_surface.config import ReadSurfaceConfig
from boilerack.read_surface.measurements import V1_MEASUREMENTS
from boilerack.read_surface.publisher import ReadSurfacePublisher
from boilerack.testing import FakeMqttClient, VirtualClock

ENABLED = HomeAssistantConfig(discovery=True)
START = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
MINIMAL = '[mqtt]\nhost = "b"\n[vclient]\nexecutable = "v"\n'


def _payloads(prefix: str = "boiler") -> dict[str, dict[str, Any]]:
    messages = build_discovery_messages(ENABLED, prefix, V1_MEASUREMENTS)
    return {topic: json.loads(body) for topic, body in messages}


def _started(announcements: tuple[tuple[str, bytes], ...]) -> tuple[Any, ConnectionState, Any]:
    mqtt, connection = FakeMqttClient(), ConnectionState()
    publisher = ReadSurfacePublisher(
        mqtt=mqtt,
        clock=VirtualClock(START),
        connection=connection,
        config=ReadSurfaceConfig(),
        announcements=announcements,
    )
    publisher.start()
    return mqtt, connection, publisher


# -- off by default ------------------------------------------------------------


def test_disabled_by_default_everywhere(tmp_path: Path) -> None:
    assert build_discovery_messages(HomeAssistantConfig(), "boiler", V1_MEASUREMENTS) == ()
    path = tmp_path / "c.toml"
    path.write_text(MINIMAL, encoding="utf-8")
    assert load_config(path).home_assistant == HomeAssistantConfig(discovery=False)


def test_enabling_only_adds_messages_after_the_contractual_ones() -> None:
    announcements = build_discovery_messages(ENABLED, "boiler", V1_MEASUREMENTS)
    without, *_ = _started(())
    with_discovery, *_ = _started(announcements)
    before = [h.publication for h in without.publications]
    after = [h.publication for h in with_discovery.publications]
    assert after[: len(before)] == before
    added = after[len(before) :]
    assert [(p.topic, p.payload) for p in added] == list(announcements)
    assert all(p.qos == 1 and p.retain for p in added)


# -- content -------------------------------------------------------------------


def test_every_measurement_is_announced_on_its_existing_topic() -> None:
    announced = {p["state_topic"] for p in _payloads().values()}
    assert announced == {f"boiler/{spec.suffix}" for spec in V1_MEASUREMENTS} | {
        "boiler/bridge/online",
        "boiler/bridge/telemetry_status",
    }


def test_nothing_writable_is_ever_announced() -> None:
    """Discovery must not grant a write authority."""
    for topic, payload in _payloads().items():
        assert topic.split("/")[1] in {"sensor", "binary_sensor"}
        assert not [key for key in payload if "command" in key]
        assert "/command" not in json.dumps(payload)


def test_units_are_declared_for_temperatures_only() -> None:
    with_unit = {
        topic.split("/")[3] for topic, p in _payloads().items() if "unit_of_measurement" in p
    }
    assert with_unit == {
        "outdoor_temperature",
        "supply_temperature",
        "dhw_temperature",
        "dhw_setpoint",
        "heating_setpoint",
        "heating_reduced_reference",
    }


def test_expiry_follows_the_freshness_limit() -> None:
    payloads = _payloads()
    for spec in V1_MEASUREMENTS:
        found = [p for p in payloads.values() if p["state_topic"].endswith(spec.suffix)]
        assert [p["expire_after"] for p in found] == [spec.fresh_max_s]


def test_two_installations_never_share_an_identifier() -> None:
    first, second = _payloads("boiler"), _payloads("cottage/boiler")
    assert not set(first) & set(second)
    assert not {p["unique_id"] for p in first.values()} & {
        p["unique_id"] for p in second.values()
    }
    for topic in second:
        assert topic.count("/") == 4


# -- lifecycle -----------------------------------------------------------------


def test_announcements_are_repeated_after_a_reconnection() -> None:
    announcements = build_discovery_messages(ENABLED, "boiler", V1_MEASUREMENTS)[:2]
    mqtt, connection, publisher = _started(announcements)
    already = len(mqtt.publications)
    connection.notify(False)
    connection.notify(True)
    with pytest.raises(RuntimeError, match="no reader injected"):
        publisher.run_due()
    topics = [h.publication.topic for h in mqtt.publications][already:]
    assert topics[:3] == ["boiler/bridge/online", *(t for t, _ in announcements)]


# -- configuration -------------------------------------------------------------


def test_configuration_enables_it(tmp_path: Path) -> None:
    path = tmp_path / "c.toml"
    path.write_text(
        MINIMAL + '[home_assistant]\ndiscovery = true\ndiscovery_prefix = "ha"\n', encoding="utf-8"
    )
    config = load_config(path).home_assistant
    assert config == HomeAssistantConfig(discovery=True, discovery_prefix="ha")


@pytest.mark.parametrize(
    "line,why",
    [
        ("discovery = 1", "must be a boolean"),
        ('discovery = "true"', "must be a boolean"),
        ("discovery_prefix = 3", "must be a string"),
        ('discovery_prefix = "a/#"', "wildcard"),
        ("write = true", "unknown key"),
    ],
)
def test_configuration_mistakes_are_named(tmp_path: Path, line: str, why: str) -> None:
    path = tmp_path / "c.toml"
    path.write_text(f"{MINIMAL}[home_assistant]\n{line}\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match=why):
        load_config(path)


def test_discovery_does_not_open_the_command_path(tmp_path: Path) -> None:
    path = tmp_path / "c.toml"
    path.write_text(MINIMAL + "[home_assistant]\ndiscovery = true\n", encoding="utf-8")
    assert load_config(path).transaction_surface.enabled is False


def test_prefixes_that_look_alike_remain_two_devices() -> None:
    enabled = HomeAssistantConfig(discovery=True)
    topics = [
        {t for t, _ in build_discovery_messages(enabled, prefix, V1_MEASUREMENTS)}
        for prefix in ("boiler/1", "boiler_1", "chaudière", "chaudi_re")
    ]
    assert len(set.union(*topics)) == sum(len(t) for t in topics)


# -- the assembled bridge ------------------------------------------------------


def _assembled_publications(tmp_path: Path, extra: str) -> list[tuple[str, bytes]]:
    """Everything published at startup by a bridge built from a file."""
    path = tmp_path / "c.toml"
    path.write_text(MINIMAL + '[read_surface]\nprefix = "house/boiler"\n' + extra, "utf-8")
    with pytest.MonkeyPatch.context() as patch:
        mqtt = FakeMqttClient()
        patch.setattr(runtime, "PahoMqttClient", lambda config: mqtt)
        assembled = runtime.build_runtime(load_config(path), runtime.NeverStop())
        assembled.publisher.start()
    published = [h.publication for h in mqtt.publications]
    return [(p.topic, p.payload) for p in published if p.topic.startswith("homeassistant/")]


def test_the_assembled_bridge_announces_only_when_asked(tmp_path: Path) -> None:
    assert _assembled_publications(tmp_path, "") == []
    announced = _assembled_publications(tmp_path, "[home_assistant]\ndiscovery = true\n")
    assert announced == list(
        build_discovery_messages(ENABLED, "house/boiler", V1_MEASUREMENTS)
    )


NAMES = {
    "outdoor_temperature": "Outdoor temperature",
    "supply_temperature": "Supply temperature",
    "dhw_temperature": "Hot water temperature",
    "dhw_setpoint": "Hot water setpoint",
    "heating_setpoint": "Heating setpoint",
    "heating_reduced_reference": "Reduced heating setpoint",
    "heating_curve_slope": "Heating curve slope",
    "heating_curve_shift": "Heating curve shift",
    "burner_modulation": "Burner modulation",
    "burner_state": "Burner",
    "bridge_online": "Bridge",
    "read_chain": "Read chain",
}


def test_what_each_entity_says() -> None:
    entities = {topic.split("/")[-2]: body for topic, body in _payloads().items()}
    assert len({body["unique_id"] for body in entities.values()}) == len(entities) == 12
    assert {key: body["name"] for key, body in entities.items()} == NAMES
    for key, body in entities.items():
        if key != "bridge_online":
            assert body["availability_topic"] == "boiler/bridge/online"
            assert body["payload_available"] == "online"
            assert body["payload_not_available"] == "offline"

    bridge = entities["bridge_online"]
    assert "availability_topic" not in bridge
    assert (bridge["payload_on"], bridge["payload_off"]) == ("online", "offline")

    burner = entities["burner_state"]
    assert burner["value_template"] == "{{ 'ON' if value | float(0) > 0 else 'OFF' }}"

    chain = entities["read_chain"]
    assert chain["value_template"] == "{{ value_json.chain.status }}"
    assert chain["options"] == ["ok", "degraded", "unavailable"]
