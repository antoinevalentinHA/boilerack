"""Test double of the MQTT transport.

Implements the `boilerack.transport.mqtt.MqttClient` boundary in memory, without
Paho, broker or network. It faithfully records what was requested and lets the
test drive the outcomes.

Records, in order:

- publications (topic, raw payload, QoS, retain), with their requested /
  confirmed / failed state;
- requested subscriptions;
- connection and disconnection events;
- the will set by the last `connect()` (`connected_will`).

Driven by the test:

- `program_publish_failure()` makes the next publications fail;
- `confirm_pending()` confirms requested publications that are still pending;
- `deliver()` injects an incoming message (with an optional `dup` flag);
- `fire_connected()` / `fire_disconnected()` trigger a transition of the
  connection cycle (C11).

This double does not simulate Paho: it exposes the same capability semantics (a
boolean resulting state) and nothing of its mechanism. No transition is triggered
automatically by `connect()` or `disconnect()`: the test chooses them, otherwise
scenarios would become ambiguous.
"""

from __future__ import annotations

from typing import Callable

from boilerack.transport.mqtt import (
    Message,
    MqttWill,
    NotConnectedError,
    Publication,
    PublishHandle,
    Subscription,
)


class FakeMqttClient:
    """Fake MQTT client conforming to the `MqttClient` protocol."""

    def __init__(self) -> None:
        self._connected = False
        self._publications: list[PublishHandle] = []
        self._subscriptions: list[Subscription] = []
        self._connection_events: list[str] = []
        self._inbox: list[Message] = []
        self._pending_failures = 0
        self._connected_will: MqttWill | None = None
        self._on_message: Callable[[Message], None] | None = None
        self._on_connection: Callable[[bool], None] | None = None

    # ------------------------------------------------------------------
    # MqttClient protocol
    # ------------------------------------------------------------------

    def connect(self, will: MqttWill | None = None) -> None:
        """Record the will of the current connection.

        `will=None` clears a previously recorded will: these are the semantics
        of the boundary, "no will for this connection".

        No automatic emission is simulated: a connection double does not invent
        an abrupt disconnection that the test did not ask for.
        """
        self._connected = True
        self._connected_will = will
        self._connection_events.append("connect")

    def disconnect(self) -> None:
        self._connected = False
        self._connection_events.append("disconnect")

    def subscribe(self, topic: str, qos: int = 0) -> None:
        if not self._connected:
            raise NotConnectedError("cannot subscribe: client not connected")
        self._subscriptions.append(Subscription(topic=topic, qos=qos))

    def publish(
        self, topic: str, payload: bytes, qos: int = 0, retain: bool = False
    ) -> PublishHandle:
        if not self._connected:
            raise NotConnectedError("cannot publish: client not connected")
        handle = PublishHandle(
            Publication(topic=topic, payload=payload, qos=qos, retain=retain)
        )
        if self._pending_failures > 0:
            self._pending_failures -= 1
            handle._mark_failed()
        self._publications.append(handle)
        return handle

    # ------------------------------------------------------------------
    # Driven by the test
    # ------------------------------------------------------------------

    def program_publish_failure(self, count: int = 1) -> None:
        """Make the next `count` publications fail (as soon as requested)."""
        if count < 1:
            raise ValueError(f"count must be at least 1: {count!r}")
        self._pending_failures += count

    def confirm_pending(self) -> None:
        """Confirm every requested publication that is neither confirmed nor failed."""
        for handle in self._publications:
            if not handle.confirmed and not handle.failed:
                handle._mark_confirmed()

    def set_message_handler(self, handler: Callable[[Message], None]) -> None:
        """Register a callback invoked for each incoming message."""
        self._on_message = handler

    def set_connection_handler(self, handler: Callable[[bool], None]) -> None:
        """Register the connection cycle callback (C11). No side effect."""
        self._on_connection = handler

    def deliver(self, message: Message) -> None:
        """Inject an incoming message and notify the callback, if any."""
        self._inbox.append(message)
        if self._on_message is not None:
            self._on_message(message)

    def fire_connected(self) -> None:
        """Notify an established connection. Triggered by the test, never by itself."""
        self._fire_connection(True)

    def fire_disconnected(self) -> None:
        """Notify a lost or unestablished connection. Triggered by the test."""
        self._fire_connection(False)

    def _fire_connection(self, connected: bool) -> None:
        if self._on_connection is None:
            raise RuntimeError(
                "no connection handler registered: "
                "set_connection_handler() was not called"
            )
        self._on_connection(connected)

    # ------------------------------------------------------------------
    # Inspection
    # ------------------------------------------------------------------

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def connected_will(self) -> MqttWill | None:
        """Will set by the last `connect()`, or `None`."""
        return self._connected_will

    @property
    def publications(self) -> tuple[PublishHandle, ...]:
        """Requested publications, in order."""
        return tuple(self._publications)

    @property
    def subscriptions(self) -> tuple[Subscription, ...]:
        return tuple(self._subscriptions)

    @property
    def connection_events(self) -> tuple[str, ...]:
        """Sequence of `connect` / `disconnect` events, in order."""
        return tuple(self._connection_events)

    @property
    def inbox(self) -> tuple[Message, ...]:
        """Injected incoming messages, in order."""
        return tuple(self._inbox)
