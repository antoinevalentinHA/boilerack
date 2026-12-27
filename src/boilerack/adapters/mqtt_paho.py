"""Concrete MQTT adapter built on Paho MQTT v2 (`CallbackAPIVersion.VERSION2`).

Implements the C2 `MqttClient` boundary by faithfully translating Paho callbacks into
transport domain objects. It carries no business policy: no validation,
deduplication, caching, ACK, retry or payload decoding.

`PublishHandle` honesty (ratified decision C4-A / A2):

- `publish()` creates a handle in the requested state, never considered confirmed
  merely because the call returned;
- a non-zero immediate return code (e.g. `MQTT_ERR_NO_CONN`) marks the handle as
  failed (an established failure);
- confirmation comes only from the matching `on_publish` callback (PUBACK in QoS 1);
- `wait_for_publish()` is never used (no unbounded wait for a PUBACK).

PUBACK / registration race (A2, hardened by C4-CORR): `on_publish` runs on Paho's
network thread and may precede the registration of the handle by `publish()`. A lock
protects a `mid -> PublishHandle` registry and a bounded set of early-acknowledged
`mid`s. That set accepts a credit only while a correlation window is open
(`_registering > 0`, i.e. a publication is being registered); as soon as no
publication is registering any more, every unconsumed credit is purged. This
guarantees that:

- a legitimate early PUBACK confirms the publication in progress;
- a duplicate PUBACK after confirmation creates no credit for a future publication;
- an unknown or orphan `mid` is never remembered without bound;
- later reuse of a `mid` never confirms a new handle without a new PUBACK;
- a duplicate callback is idempotent, no external callback is called under the lock,
  and there is no blocking wait.

QoS (A3): `boilerack` publishes its ACKs in QoS 1, where `on_publish` means PUBACK and
hence real confirmation. In QoS 0, `on_publish` only proves local hand-over to Paho,
not reception by the broker: do not confuse the two semantics.

Subscriptions (W0): an internal registry keeps the requested logical subscriptions
(`topic -> qos`), and the adapter re-sends them after every successful CONNACK.
Otherwise a fresh session would silently lose them, and the bridge would stop
receiving with nothing to signal it. The registry is neither a reconnection policy nor
a persistent session: W0 guarantees that a SUBSCRIBE is re-sent, never that the broker
accepts it. See `docs/design/w0-mqtt-subscription-recovery.md`.

Reconnection (A4): C4 adds no reconnection policy of its own. Only Paho's native
behaviour is used (network loop via `loop_start`). A disconnection is reported
honestly and never disguised as a healthy connection.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Protocol

from boilerack.adapters.config import MqttConfig
from boilerack.transport.mqtt import (
    ConnectionHandler,
    Message,
    MessageHandler,
    MqttWill,
    Publication,
    PublishHandle,
)

logger = logging.getLogger(__name__)

# `MQTT_ERR_SUCCESS` is 0 in Paho. Try to import the official constant to stay faithful
# to the API, without coupling the import of this module to Paho: tests inject a client
# and need no network dependency at import time. `MQTTErrorCode` is an integer
# enumeration, so `int` covers both the imported constant and the fallback, and
# `rc != _MQTT_ERR_SUCCESS` compares integers in both cases.
_MQTT_ERR_SUCCESS: int
try:  # pragma: no cover - depends on Paho being installed
    from paho.mqtt.client import MQTT_ERR_SUCCESS as _MQTT_ERR_SUCCESS
except Exception:  # pragma: no cover
    _MQTT_ERR_SUCCESS = 0


class PahoLike(Protocol):
    """Subset of the Paho v2 API actually used by the adapter.

    Allows tests to inject a fake client without depending on Paho.
    """

    on_connect: Any
    on_disconnect: Any
    on_publish: Any
    on_message: Any

    def connect(self, host: str, port: int, keepalive: int) -> Any: ...
    def disconnect(self) -> Any: ...
    def loop_start(self) -> Any: ...
    def loop_stop(self) -> Any: ...
    def subscribe(self, topic: str, qos: int = 0) -> Any: ...
    def will_set(
        self, topic: str, payload: Any = None, qos: int = 0, retain: bool = False
    ) -> Any: ...
    def will_clear(self) -> Any: ...
    def publish(
        self, topic: str, payload: bytes, qos: int = 0, retain: bool = False
    ) -> Any: ...


def _reason_is_success(reason_code: object) -> bool:
    """True if a Paho v2 `reason_code` (or an integer) indicates success."""
    if reason_code is None:
        return True
    is_failure = getattr(reason_code, "is_failure", None)
    if is_failure is not None:
        return not bool(is_failure)
    try:
        # `reason_code` is an `object`: the conversion is only attempted under `try`, and
        # its failure is caught just below. The actual error code is `call-overload`, not
        # `arg-type`. Under `strict` the conversion returns `Any`, so `no-any-return` is
        # needed as well as `call-overload`; mypy reports it as uncovered otherwise.
        return int(reason_code) == 0  # type: ignore[call-overload, no-any-return]
    except (TypeError, ValueError):
        return False


class PahoMqttClient:
    """`MqttClient` adapter built on Paho v2.

    The Paho client is injectable: tests provide a fake client. Without injection, a real
    Paho client is built lazily (the Paho import is deferred to `_build_client`).
    """

    def __init__(self, config: MqttConfig, *, client: PahoLike | None = None) -> None:
        self._config = config
        self._lock = threading.Lock()
        self._pending: dict[int, PublishHandle] = {}
        # Early ACK credits (PUBACK received while a `publish()` is still registering its
        # `mid`). Bounded: they exist only while a correlation window is open
        # (`_registering > 0`) and are purged as soon as no publication is registering.
        self._early_acks: set[int] = set()
        # Number of `publish()` calls currently in their registration window (between the
        # `client.publish()` call and the registration of the handle).
        self._registering = 0
        self._handler: MessageHandler | None = None
        # C11: connection lifecycle callback. `None` is legitimate: a consumer with no
        # presence obligation, such as the transactional core, registers none. This is
        # not a silent fallback but the absence of a recipient.
        self._connection_handler: ConnectionHandler | None = None
        self._connected = False
        # W0: logical subscriptions requested by the caller, `topic -> qos`. A `dict`
        # carries exactly the contracted semantics: one entry per topic, insertion order
        # preserved, and redeclaring a QoS updates the value without moving the key. No
        # dedicated structure, no public registry.
        self._subscription_registry: dict[str, int] = {}

        self._client: PahoLike = client if client is not None else self._build_client(config)
        # Wire up the Paho v2 callbacks.
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_publish = self._on_publish
        self._client.on_message = self._on_message

    @staticmethod
    def _build_client(config: MqttConfig) -> PahoLike:
        # Paho is imported only here: tests inject a client and never depend on Paho. No
        # home-grown reconnection policy is installed; Paho's native behaviour is relied
        # upon. `paho.mqtt.client` does not explicitly re-export `CallbackAPIVersion`, and
        # `strict` forbids implicit re-export. The defect is in the third-party package,
        # not ours: the attribute exists and is documented by Paho.
        from paho.mqtt.client import (  # type: ignore[attr-defined]
            CallbackAPIVersion,
            Client,
        )

        client = Client(CallbackAPIVersion.VERSION2, client_id=config.client_id)
        if config.username is not None:
            client.username_pw_set(config.username, config.password)
        if config.tls:
            client.tls_set()
        return client

    # -- connection lifecycle ------------------------------------------------

    def connect(self, will: MqttWill | None = None) -> None:
        """Sets the will, then opens the connection, in that exact order.

        Paho documents that `will_set()` "must be called before connect() to have any
        effect": the will is packed into the CONNECT. The order is therefore encapsulated
        here rather than left to the caller.

        `will=None` calls `will_clear()`: otherwise a will set for an earlier connection
        would silently survive into a new connection that is not supposed to carry one.

        The will stays attached to the Paho client and is re-sent in every CONNECT: a native
        reconnection keeps it and no action is required. No application-level reconnection
        policy is added.
        """
        cfg = self._config
        if will is not None:
            self._client.will_set(
                will.topic, will.payload, qos=will.qos, retain=will.retain
            )
        else:
            self._client.will_clear()
        self._client.connect(cfg.host, cfg.port, cfg.keepalive)
        # Paho's native network loop (background thread). No application-level
        # reconnection policy is added.
        self._client.loop_start()

    def disconnect(self) -> None:
        self._client.loop_stop()
        self._client.disconnect()
        with self._lock:
            self._connected = False

    def subscribe(self, topic: str, qos: int = 0) -> None:
        """Records the intent, then passes it to the client (W0 §7).

        Recording precedes transmission and is unconditional: it depends neither on the
        connection state nor on the outcome of the transmission. If `client.subscribe`
        raises, the intent stays recorded and will be re-sent on the next successful CONNACK.

        Known consequence (W0 §7.1): there is no removal. A subscription requested once binds
        this object until the end of its life.

        A second identical call is transmitted like the first (the caller asked twice) but
        does not create a second entry.
        """
        with self._lock:
            self._subscription_registry[topic] = qos
        # Outside the lock: W0 §14 forbids any call into Paho while holding it.
        self._client.subscribe(topic, qos)

    def _restore_subscriptions(self) -> None:
        """Re-sends every recorded subscription (W0 §8).

        Works on a snapshot taken under the lock, never on the live structure: a concurrent
        `subscribe()` must not modify the collection being iterated. That can happen, since
        C11 P12 establishes that a callback may occur while the caller is starting up.

        A failure is logged with its topic, is not propagated into the Paho loop, does not
        remove the intent, and does not interrupt the following ones. No health indicator is
        created: `online` does not mean "subscriptions restored" (W0 §11.2).
        """
        with self._lock:
            instant = tuple(self._subscription_registry.items())
        for topic, qos in instant:
            try:
                self._client.subscribe(topic, qos)
            except Exception as exc:
                logger.warning(
                    "subscription restore failed, intent kept "
                    "topic=%s qos=%s exc=%s",
                    topic,
                    qos,
                    type(exc).__name__,
                )

    # -- publication ---------------------------------------------------------

    def publish(
        self, topic: str, payload: bytes, qos: int = 0, retain: bool = False
    ) -> PublishHandle:
        publication = Publication(topic=topic, payload=payload, qos=qos, retain=retain)
        handle = PublishHandle(publication)

        # Open the correlation window: from now on (even before `client.publish()`), an
        # early PUBACK arriving on the network thread is recognised as legitimate. The
        # lock is not held during `client.publish()` (no external callback under the
        # lock, no re-entrancy risk).
        with self._lock:
            self._registering += 1
        confirm_now = False
        failed = False
        try:
            info = self._client.publish(topic, payload, qos=qos, retain=retain)
            rc = getattr(info, "rc", _MQTT_ERR_SUCCESS)
            mid = getattr(info, "mid", None)

            if rc != _MQTT_ERR_SUCCESS:
                # Established, immediate failure: the broker/transport refused delivery.
                failed = True
            else:
                with self._lock:
                    if mid in self._early_acks:
                        # The PUBACK preceded this registration (race A2): a legitimate credit
                        # for this publication, consumed here.
                        self._early_acks.discard(mid)
                        confirm_now = True
                    else:
                        # `mid` comes from a `getattr` on the object returned by Paho: the
                        # adapter decodes nothing and stores it as is. The registry is keyed
                        # by what the transport provided, without reinterpreting it.
                        self._pending[mid] = handle  # type: ignore[index]
        finally:
            # Close the window. Once no publication is registering, any unconsumed early
            # ACK credit is obsolete and is purged. An orphan ACK (duplicate PUBACK,
            # unknown `mid`, or `mid` due for later reuse) can therefore never survive
            # quiescence, nor confirm a later publication without a new PUBACK.
            with self._lock:
                self._registering -= 1
                if self._registering == 0:
                    self._early_acks.clear()

        if failed:
            handle._mark_failed()
            logger.warning(
                "MQTT publication refused immediately topic=%s", topic
            )
        elif confirm_now:
            handle._mark_confirmed()
        return handle

    # -- Paho callbacks ------------------------------------------------------

    def _on_publish(
        self,
        client: object,
        userdata: object,
        mid: int,
        reason_code: object = None,
        properties: object = None,
    ) -> None:
        confirmed_handle: PublishHandle | None = None
        with self._lock:
            handle = self._pending.pop(mid, None)
            if handle is None:
                # No handle registered for this `mid`. Two cases:
                # - a publication is being registered (`_registering > 0`): legitimate
                #   early PUBACK -> deposit a bounded credit, which that `publish()` will
                #   consume or quiescence will purge;
                # - otherwise (`_registering == 0`): orphan ACK (duplicate PUBACK, unknown
                #   or obsolete `mid`) -> drop it. It creates no lasting right to
                #   confirmation.
                if self._registering > 0:
                    self._early_acks.add(mid)
                return
            confirmed_handle = handle
        # Outside the lock: the handle is ours. Confirmation is idempotent.
        if not (confirmed_handle.confirmed or confirmed_handle.failed):
            confirmed_handle._mark_confirmed()

    def _on_message(self, client: object, userdata: object, message: Any) -> None:
        handler = self._handler
        if handler is None:
            logger.warning(
                "MQTT message received with no registered handler, ignored topic=%s",
                getattr(message, "topic", "?"),
            )
            return
        # Payload handed over as raw bytes: no JSON decoding here. A non-UTF-8 binary
        # payload stays bytes.
        msg = Message(
            topic=message.topic,
            payload=bytes(message.payload),
            qos=getattr(message, "qos", 0),
            retain=getattr(message, "retain", False),
            dup=getattr(message, "dup", False),
        )
        try:
            handler(msg)
        except Exception:
            # A handler exception must never propagate into the Paho loop: it is logged,
            # not re-raised.
            logger.exception(
                "message handler raised an exception topic=%s", msg.topic
            )

    def _on_connect(
        self,
        client: object,
        userdata: object,
        flags: object,
        reason_code: object,
        properties: object = None,
    ) -> None:
        established = _reason_is_success(reason_code)
        with self._lock:
            self._connected = established
        if established:
            logger.info("MQTT connection established")
        else:
            # C11: a failed CONNACK is never an established connection. Reporting it is
            # the only way to stop an assumed state from outliving a contrary fact;
            # otherwise a later success would no longer be a transition, and presence
            # recovery would be lost.
            logger.warning("MQTT connection failed reason=%s", reason_code)
        # Notify outside the lock: no external callback is called under the lock, an
        # invariant of this module.
        self._emit_line(established)
        if established:
            # W0 §9: restoration comes after the presence notification. This order is
            # normative: the notification does not fail, whereas restoration can, and
            # C11 must never depend on W0. A failed CONNACK restores nothing (W0 §8).
            self._restore_subscriptions()

    def _on_disconnect(
        self,
        client: object,
        userdata: object,
        disconnect_flags: object = None,
        reason_code: object = None,
        properties: object = None,
    ) -> None:
        # A disconnection is reported honestly, never masked.
        with self._lock:
            self._connected = False
        logger.warning("MQTT disconnected reason=%s", reason_code)
        self._emit_line(False)

    def _emit_line(self, connected: bool) -> None:
        """Passes a transition to the registered callback, never letting an exception out.

        Paho would re-raise a callback exception in its network loop (`suppress_exceptions`
        defaults to `False`), possibly breaking it. The exception is therefore logged and
        absorbed here, at the boundary, where it can harm nothing else.
        """
        handler = self._connection_handler
        if handler is None:
            return
        try:
            handler(connected)
        except Exception:  # broad but not blind: logged, never re-raised
            logger.exception("connection handler raised connected=%s", connected)

    # -- input ----------------------------------------------------------------

    def set_message_handler(self, handler: MessageHandler) -> None:
        self._handler = handler

    def set_connection_handler(self, handler: ConnectionHandler) -> None:
        """Registers the connection lifecycle callback (C11). No side effect.

        Pure registration: no socket, no process, no immediate notification. The current state
        is not replayed to a late-registered callback: that would fabricate a transition that
        did not take place.
        """
        self._connection_handler = handler

    # -- inspection ----------------------------------------------------------

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._connected

    @property
    def pending_publish_count(self) -> int:
        with self._lock:
            return len(self._pending)
