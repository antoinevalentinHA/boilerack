"""Deterministic test doubles of the project.

Internal infrastructure: these doubles simulate the technical boundaries (clock,
`vcontrold` transport, MQTT transport) so that the core can be tested without a
boiler, network, broker or real waiting.

This is not a guaranteed public API. Its content may change with the needs of
the tests, without compatibility notice.
"""

from __future__ import annotations

from boilerack.testing.fake_clock import VirtualClock
from boilerack.testing.fake_mqtt import FakeMqttClient
from boilerack.testing.fake_profile import build_fake_profile
from boilerack.testing.fake_vclient import (
    FakeVClient,
    FakeVClientError,
    RecordedCall,
    UnconsumedExpectations,
    UnexpectedCall,
)

__all__ = [
    "VirtualClock",
    "FakeMqttClient",
    "build_fake_profile",
    "FakeVClient",
    "FakeVClientError",
    "RecordedCall",
    "UnconsumedExpectations",
    "UnexpectedCall",
]
