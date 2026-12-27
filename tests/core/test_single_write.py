"""One command, one write: counted at the transport, whatever the outcome.

`FakeVClient` raises on an unscripted call, and the engine deliberately turns an
exception into a read-back: a second write would go unnoticed there. This double
accepts everything and counts.
"""

from __future__ import annotations

import pytest

from boilerack.core import TransactionalCore
from boilerack.testing import FakeMqttClient, VirtualClock, build_fake_profile
from boilerack.transport import ReadResult, TransportStatus, WriteResult
from support import START, message, payload, rid


class _Counting:
    def __init__(self, write: WriteResult | Exception, value: float) -> None:
        self._write, self._value, self.writes = write, value, 0

    def read(self, command: str) -> ReadResult:
        return ReadResult(TransportStatus.OK, value=self._value)

    def write(self, command: str, value: float) -> WriteResult:
        self.writes += 1
        if isinstance(self._write, Exception):
            raise self._write
        return self._write


_OUTCOMES = [WriteResult(status) for status in TransportStatus] + [RuntimeError("boom")]


@pytest.mark.parametrize("read_back", [21.0, 5.0], ids=["confirmed", "not-confirmed"])
@pytest.mark.parametrize("outcome", _OUTCOMES, ids=str)
def test_a_command_is_written_once_and_a_duplicate_never(
    outcome: WriteResult | Exception, read_back: float
) -> None:
    clock, mqtt, vclient = VirtualClock(START), FakeMqttClient(), _Counting(outcome, read_back)
    mqtt.connect()
    core = TransactionalCore(
        clock=clock, vclient=vclient, mqtt=mqtt, profile=build_fake_profile()
    )
    command = message(payload(rid(1), "temp_consigne", 21.0))
    for _ in range(3):
        core.submit(command)
        core.process_next()
    assert vclient.writes == 1
