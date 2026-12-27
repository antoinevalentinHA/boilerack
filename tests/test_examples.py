"""The shipped examples must stay aligned with the code they illustrate."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from boilerack.adapters.config import VclientConfig
from boilerack.adapters.process_runner import SubprocessRunner
from boilerack.adapters.vclient_write import VClientCli, VclientWriteInvocation
from boilerack.clock import SystemClock
from boilerack.core.production_profile import build_production_profile
from boilerack.read_surface.measurements import V1_MEASUREMENTS
from boilerack.transport import TransportStatus

ROOT = Path(__file__).parents[1]
PACKAGES = ROOT / "examples" / "home-assistant"
SIMULATOR = ROOT / "examples" / "simulator" / "vclient"
COMMANDS = (PACKAGES / "boilerack_commands.yaml").read_text(encoding="utf-8")
MONITORING = (PACKAGES / "boilerack_monitoring.yaml").read_text(encoding="utf-8")

_PROFILE = build_production_profile()
WRITABLE = {role: spec for role, spec in _PROFILE.commands.items() if spec.writable}


def test_examples_only_use_topics_of_the_contract() -> None:
    known = {f"boiler/{spec.suffix}" for spec in V1_MEASUREMENTS}
    known |= {f"boiler/bridge/{s}" for s in ("online", "telemetry_status", "heartbeat")}
    known |= {"boiler/ack/+", "boiler/command"}
    used = set(re.findall(r'topic: "([^"]+)"', COMMANDS + MONITORING))
    assert used and used <= known


def test_sliders_carry_the_limits_of_the_profile() -> None:
    assert WRITABLE
    for role, spec in WRITABLE.items():
        block = COMMANDS[COMMANDS.index(f"unique_id: boilerack_pkg_set_{role}") :]
        found = [float(re.findall(rf"{key}: (\S+)", block)[0]) for key in ("min", "max", "step")]
        assert found == [spec.min, spec.max, spec.step], role


def test_commands_are_never_retained() -> None:
    assert "retain: true" not in COMMANDS + MONITORING
    assert COMMANDS.count("mqtt.publish") == COMMANDS.count("retain: false") == 1


@pytest.fixture
def simulated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[VClientCli, Path]:
    state = tmp_path / "state.json"
    monkeypatch.setenv("BOILERACK_SIM_STATE", str(state))
    launcher = tmp_path / "vclient"
    launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{SIMULATOR}" "$@"\n')
    launcher.chmod(0o755)
    config = VclientConfig(executable=str(launcher))
    client = VClientCli(
        config,
        SubprocessRunner(),
        invocation=VclientWriteInvocation(config),
        clock=SystemClock(),
    )
    return client, state


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX launcher")
def test_the_simulator_speaks_to_the_real_adapter(simulated: tuple[VClientCli, Path]) -> None:
    client, state = simulated
    for command in sorted({spec.read for spec in V1_MEASUREMENTS}):
        assert client.read(command).status is TransportStatus.OK, command
    for spec in WRITABLE.values():
        assert spec.write is not None
        assert client.write(spec.write, spec.max).status is TransportStatus.OK
        assert client.read(spec.read).value == spec.max

    document = json.loads(state.read_text(encoding="utf-8"))
    state.write_text(json.dumps({**document, "down": True}), encoding="utf-8")
    assert client.read("getTempA").status is TransportStatus.DAEMON_UNREACHABLE
    del document["values"]["getTempA"]
    state.write_text(json.dumps(document), encoding="utf-8")
    assert client.read("getTempA").status is TransportStatus.UNKNOWN_COMMAND
