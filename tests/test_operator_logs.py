"""What the operator can read in the log when something does not work."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

import pytest

from boilerack.adapters.config import VclientConfig
from boilerack.adapters.process_runner import ProcessResult
from boilerack.adapters.vclient_cli import VClientCliReader
from boilerack.config import ConfigurationError, load_config
from boilerack.core.engine import TransactionalCore
from boilerack.core.production_profile import build_production_profile
from boilerack.testing.fake_clock import VirtualClock
from boilerack.testing.fake_mqtt import FakeMqttClient
from boilerack.testing.fake_vclient import FakeVClient
from boilerack.transport.mqtt import Message

_OK = b'[{"command":"getTempA","value":7.4,"raw":"7.4 C","error":""}]'


class _Runner:
    def __init__(self, *results: ProcessResult) -> None:
        self._results = list(results)

    def run(self, args: object, *, timeout: float) -> ProcessResult:
        return self._results.pop(0)


def _result(**fields: object) -> ProcessResult:
    base: dict[str, object] = dict(returncode=0, stdout=_OK, stderr=b"", timed_out=False)
    return ProcessResult(**(base | fields))  # type: ignore[arg-type]


def test_a_lasting_read_failure_is_logged_once_then_its_recovery(
    caplog: pytest.LogCaptureFixture,
) -> None:
    missing = _result(
        returncode=None, stdout=b"", launch_failed=True, launch_error="FileNotFoundError"
    )
    reader = VClientCliReader(
        VclientConfig(executable="vclient"),
        _Runner(missing, missing, missing, _result(), _result()),
    )
    with caplog.at_level(logging.INFO):
        for _ in range(5):
            reader.read("getTempA")
    assert len(caplog.messages) == 2
    assert "FileNotFoundError" in caplog.messages[0]
    assert caplog.messages[1] == "read recovered command=getTempA"


def test_every_verdict_is_logged_and_cannot_forge_a_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    clock = VirtualClock(datetime(2026, 1, 1, tzinfo=timezone.utc))
    mqtt = FakeMqttClient()
    mqtt.connect()
    core = TransactionalCore(
        clock=clock,
        vclient=FakeVClient(clock),
        mqtt=mqtt,
        profile=build_production_profile(),
    )
    with caplog.at_level(logging.INFO):
        core.submit(
            Message("c", b'{"request_id":"x\\nERROR forged","role":"' + b"r" * 5000 + b'"}')
        )
    (line,) = [m for m in caplog.messages if m.startswith("verdict ")]
    assert "status=rejected" in line
    assert "\n" not in line
    assert len(line) < 400


def test_a_file_that_is_not_utf8_is_a_configuration_mistake(tmp_path: Path) -> None:
    path = tmp_path / "boilerack.toml"
    path.write_bytes("# chaudière\n[mqtt]\n".encode("latin-1"))
    with pytest.raises(ConfigurationError, match="UTF-8"):
        load_config(path)
