"""MQTT publish / subscribe boundary.

Defines the boundary the core needs, without depending on Paho, opening a real
MQTT session, doing any networking or serialising ACKs.

The payload is treated as raw bytes: the transport never interprets its content
(business serialisation belongs to the core).

A publication is modelled in two distinct stages: requested (`publish` returned
a `PublishHandle`) and then, separately, confirmed or failed. This makes it
possible to tell "sent" from "acknowledged".

The will (`MqttWill`) is carried by `connect`, not by a separate setting: in
MQTT, the will is a field of the CONNECT packet. Tying it to the connection
removes any ordering trap, since a will set after connecting would silently have
no effect.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Final, Protocol, runtime_checkable

MessageHandler = Callable[["Message"], None]
"""Callback invoked for each incoming `Message` delivered by the transport."""

ConnectionHandler = Callable[[bool], None]
"""Callback invoked on each transition of the connection cycle (C11 §6.4).

Receives **the resulting state**: `True` for "connection established", `False`
for "not connected". No reason code, flags or properties: C11 consumes none of
them, and exposing them would create a compatibility surface without a consumer.
"""

#: MQTT wildcards: a publication topic cannot contain any.
_WILDCARDS: Final = ("+", "#")

#: Unicode control characters, category `Cc`.
_CONTROL_CHARS: Final = re.compile(r"[\x00-\x1f\x7f-\x9f]")


class NotConnectedError(Exception):
    """Raised when publishing or subscribing without an active connection."""


@dataclass(frozen=True)
class MqttWill:
    """MQTT will: message published by the broker if the client disappears.

    Validated on construction, because the boundary must not delegate its own
    validity to the adapter: a malformed will must never reach a connection.

    Beware, a property of the MQTT protocol, not of this project: the will is
    not sent when the client disconnects cleanly. A producer that must announce
    its departure therefore has to publish explicitly before disconnecting; the
    will only covers unexpected disappearance.
    """

    topic: str
    payload: bytes
    qos: int
    retain: bool

    def __post_init__(self) -> None:
        if not isinstance(self.topic, str) or self.topic == "":
            raise ValueError(f"topic must be a non-empty string: {self.topic!r}")
        for wildcard in _WILDCARDS:
            if wildcard in self.topic:
                raise ValueError(
                    f"the topic of a will must not contain the "
                    f"MQTT wildcard {wildcard!r}"
                )
        if _CONTROL_CHARS.search(self.topic):
            raise ValueError("the topic of a will contains a control character")
        if not isinstance(self.payload, bytes):
            raise ValueError(
                f"payload must be bytes, got {type(self.payload).__name__}"
            )
        if isinstance(self.qos, bool) or not isinstance(self.qos, int):
            raise ValueError(f"qos must be an integer: {self.qos!r}")
        if self.qos not in (0, 1, 2):
            raise ValueError(f"qos must be 0, 1 or 2: {self.qos!r}")
        if not isinstance(self.retain, bool):
            raise ValueError(
                f"retain must be a boolean, got {type(self.retain).__name__}"
            )


@dataclass(frozen=True)
class Publication:
    """Immutable description of a requested publication."""

    topic: str
    payload: bytes
    qos: int
    retain: bool


@dataclass(frozen=True)
class Subscription:
    """Requested subscription."""

    topic: str
    qos: int


@dataclass(frozen=True)
class Message:
    """Incoming message.

    `dup` reflects the MQTT "duplicate delivery" flag. It is only represented
    faithfully here; deduplication belongs to the core.
    """

    topic: str
    payload: bytes
    qos: int = 0
    retain: bool = False
    dup: bool = False


class PublishHandle:
    """Tracks a publication: requested, then confirmed or failed.

    Returned by `publish`. Its state changes only once: from "requested"
    (`confirmed` and `failed` both False) to "confirmed" or "failed". The two
    cannot be true at the same time.
    """

    def __init__(self, publication: Publication) -> None:
        self._publication = publication
        self._confirmed = False
        self._failed = False

    @property
    def publication(self) -> Publication:
        return self._publication

    @property
    def confirmed(self) -> bool:
        return self._confirmed

    @property
    def failed(self) -> bool:
        return self._failed

    def _mark_confirmed(self) -> None:
        if self._failed:
            raise RuntimeError("publication already marked as failed")
        self._confirmed = True

    def _mark_failed(self) -> None:
        if self._confirmed:
            raise RuntimeError("publication already confirmed")
        self._failed = True


@runtime_checkable
class MqttClient(Protocol):
    """Minimal, policy-free MQTT boundary.

    Defines what the core can do; says nothing about how (reconnection, retry,
    persistent session).

    The input path is kept to the strict minimum: `set_message_handler`
    registers a callback that the transport invokes for each incoming `Message`
    (topic, raw payload, QoS, `dup`). It is the only seam the core needs to
    receive commands.

    Limit of `runtime_checkable`: `isinstance` only checks that the methods are
    present, never their signatures. An implementation whose `connect` ignored
    the will would therefore still satisfy `isinstance(..., MqttClient)`. Real
    conformance regarding the will must be established by a behavioural test,
    never by this check alone.
    """

    def connect(self, will: MqttWill | None = None) -> None:
        """Open the connection, setting `will` as the session's will.

        `will` is optional so as not to break the existing transactional
        consumers, which set none. This optionality is not a permission: a
        producer subject to a will requirement must always supply one.

        `will=None` means "no will for this connection", not "keep the previous
        one": an implementation must clear any earlier will.
        """
        ...

    def disconnect(self) -> None:
        ...

    def subscribe(self, topic: str, qos: int = 0) -> None:
        ...

    def publish(
        self, topic: str, payload: bytes, qos: int = 0, retain: bool = False
    ) -> PublishHandle:
        ...

    def set_message_handler(self, handler: MessageHandler) -> None:
        ...


@runtime_checkable
class ConnectionEvents(Protocol):
    """Capability to notify the connection cycle (C11 §6).

    Deliberately distinct from `MqttClient`, which is unchanged: the
    transactional core uses the port to publish ACKs and has no need for
    presence. The capability is required where the obligation exists (the read
    surface, which must honour C7-B §5) and nowhere else.

    Emitter obligations (C11 §6.5). An implementer **MUST** call the callback
    with `True` on each connection actually established, and with `False` on each
    failure to establish one and on each observed disconnection; it **MUST NOT**
    invoke two callbacks concurrently, nor let an exception from the callback
    propagate to its source, nor interpret, filter or delay a transition: the
    decision belongs to the business thread.
    """

    def set_connection_handler(self, handler: ConnectionHandler) -> None:
        ...


@runtime_checkable
class PresenceMqttClient(MqttClient, ConnectionEvents, Protocol):
    """What the read surface needs: the port and the capability.

    A client unable to signal its reconnections makes it impossible to honour
    C7-B §5 after the first connection. The capability is therefore **not
    optional** for this consumer: a composition that cannot provide it must fail,
    visibly, at construction (C11 §6.3).

    Same limit as `MqttClient`: `isinstance` only checks that the names are
    present. Real conformance is proven by behaviour.
    """
