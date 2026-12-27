"""Doubles hors ligne pour les tests d'adaptateurs C4.

Aucun reseau, aucun broker, aucun processus reel. Le faux client Paho reproduit
la surface `PahoLike` reellement utilisee par l'adaptateur et laisse le test
declencher explicitement les callbacks (`on_connect`, `on_disconnect`,
`on_publish`, `on_message`), y compris pour simuler la course PUBACK.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from boilerack.transport import Message

START = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def rid(n: int) -> str:
    """UUID v4 canonique minuscule, deterministe et distinct par `n`."""
    return f"00000000-0000-4000-8000-{n:012d}"


def command_payload(request_id, role, value, *, ttl_seconds=60.0, start=START):
    """Payload JSON de commande valide, pour les tests d'integration."""
    body = {
        "request_id": request_id,
        "ts": start.isoformat(),
        "expires_at": (start + timedelta(seconds=ttl_seconds)).isoformat(),
        "source": "test",
        "role": role,
        "value": value,
    }
    return json.dumps(body).encode("utf-8")


def command_message(payload_bytes, *, topic="boilerack/command", qos=1, dup=False):
    return Message(topic=topic, payload=payload_bytes, qos=qos, dup=dup)


@dataclass
class FakeMessageInfo:
    """Reproduit `MQTTMessageInfo` : code retour immediat + `mid`."""

    rc: int
    mid: int


@dataclass
class FakeMqttMessage:
    """Reproduit un message Paho entrant."""

    topic: str
    payload: bytes
    qos: int = 0
    retain: bool = False
    dup: bool = False


@dataclass
class FakePahoClient:
    """Faux client Paho injectable, deterministe et hors ligne."""

    next_mid: int = 1
    publish_rc: int = 0  # 0 = MQTT_ERR_SUCCESS
    # Si vrai, `publish()` déclenche `on_publish(mid)` SYNCHRONEMENT avant de
    # rendre la main : simule fidèlement un PUBACK qui arrive PENDANT la fenêtre
    # d'enregistrement (la seule course réelle possible, le `mid` étant attribué
    # à l'intérieur de `client.publish()`).
    ack_during_publish: bool = False
    # Si renseigné, `publish()` déclenche AUSSI `on_publish(orphan)` pour ce mid
    # étranger PENDANT la fenêtre (simule un ACK orphelin arrivant alors qu'une
    # publication concurrente enregistre encore) : sert à prouver la purge à la
    # quiescence.
    orphan_ack_during_publish: "int | None" = None
    # -- W0 : observation des souscriptions ---------------------------------
    # Reference vers l'adaptateur teste, pour inspecter son etat AU MOMENT
    # PRECIS d'un `subscribe`. C'est la seule facon deterministe de prouver
    # « enregistrement avant transmission » et « aucune emission sous verrou »
    # sans concurrence reelle, sans sleep et sans test probabiliste.
    adaptateur: object = None
    #: Topics dont `subscribe` leve, pour eprouver le chemin d'echec.
    echec_subscribe: set = field(default_factory=set)
    #: Journal ORDONNE et commun, partage avec le rappel de connexion du test :
    #: c'est lui qui rend observable l'ordre notification / restauration.
    journal: list = field(default_factory=list)
    #: Une observation par appel a `subscribe`.
    observations: list = field(default_factory=list)
    # journaux d'appels
    connected_args: tuple | None = None
    loop_started: int = 0
    loop_stopped: int = 0
    disconnected: int = 0
    subscriptions: list = field(default_factory=list)
    published: list = field(default_factory=list)
    # callbacks cables par l'adaptateur
    on_connect: object = None
    on_disconnect: object = None
    on_publish: object = None
    on_message: object = None

    # -- surface PahoLike ----------------------------------------------------

    def connect(self, host, port, keepalive):
        self.connected_args = (host, port, keepalive)

    def disconnect(self):
        self.disconnected += 1

    def loop_start(self):
        self.loop_started += 1

    def loop_stop(self):
        self.loop_stopped += 1

    def subscribe(self, topic, qos=0):
        self.subscriptions.append((topic, qos))
        self.journal.append(("subscribe", topic, qos))
        if self.adaptateur is not None:
            # Le verrou est-il LIBRE a cet instant ? `acquire(blocking=False)`
            # rend un verdict immediat et deterministe, sans jamais bloquer.
            libre = self.adaptateur._lock.acquire(blocking=False)
            if libre:
                self.adaptateur._lock.release()
            self.observations.append(
                {
                    "topic": topic,
                    "qos": qos,
                    "verrou_libre": libre,
                    # L'intention est-elle DEJA enregistree quand la
                    # transmission survient ? C'est la preuve de l'ordre.
                    "deja_enregistre": topic in self.adaptateur._subscription_registry,
                    "registre": dict(self.adaptateur._subscription_registry),
                }
            )
        if topic in self.echec_subscribe:
            raise RuntimeError(f"subscribe en echec (simule) : {topic}")

    def publish(self, topic, payload, qos=0, retain=False):
        mid = self.next_mid
        self.next_mid += 1
        self.published.append(
            {"topic": topic, "payload": payload, "qos": qos, "retain": retain, "mid": mid}
        )
        if self.publish_rc == 0 and self.on_publish is not None:
            if self.orphan_ack_during_publish is not None:
                # ACK orphelin arrivant PENDANT la fenêtre ouverte.
                self.on_publish(self, None, self.orphan_ack_during_publish, None, None)
            if self.ack_during_publish:
                # PUBACK racing in pendant l'enregistrement (fenêtre de corrélation
                # ouverte cote adaptateur), sur le meme thread, hors verrou.
                self.on_publish(self, None, mid, None, None)
        return FakeMessageInfo(rc=self.publish_rc, mid=mid)

    # -- declencheurs de callbacks (cote test) -------------------------------

    def fire_on_publish(self, mid):
        self.on_publish(self, None, mid, None, None)

    def fire_on_message(self, message):
        self.on_message(self, None, message)

    def fire_on_connect(self, *, success=True):
        rc = 0 if success else 1
        self.on_connect(self, None, {}, rc, None)

    def fire_on_disconnect(self, *, reason=0):
        self.on_disconnect(self, None, None, reason, None)
