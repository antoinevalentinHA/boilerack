"""Technical boundaries of the bridge: `vcontrold` transport and MQTT transport.

Interfaces and types only: no concrete implementation (no socket, no Paho, no
subprocess) is provided here. The real adapters live in `boilerack.adapters`,
the test doubles in `boilerack.testing`.
"""

from __future__ import annotations

from boilerack.transport.mqtt import (
    ConnectionEvents,
    ConnectionHandler,
    Message,
    MessageHandler,
    MqttClient,
    MqttWill,
    NotConnectedError,
    PresenceMqttClient,
    Publication,
    PublishHandle,
    Subscription,
)
from boilerack.transport.vclient import (
    EvidenceSink,
    ReadResult,
    TransportStatus,
    VClient,
    WriteObservation,
    WriteResult,
)

__all__ = [
    "ConnectionEvents",
    "ConnectionHandler",
    "Message",
    "MessageHandler",
    "MqttClient",
    "MqttWill",
    "NotConnectedError",
    "PresenceMqttClient",
    "Publication",
    "PublishHandle",
    "Subscription",
    "EvidenceSink",
    "ReadResult",
    "TransportStatus",
    "VClient",
    "WriteObservation",
    "WriteResult",
]
