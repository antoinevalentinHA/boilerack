"""Runtime seam of the transactional path (lot W3).

Assembles W0 + W1 + W2 into a single object, `TransactionSurface`, driven by the
runner's loop. This module decides nothing: it applies.

    W1 -> which topic, which QoS, which ACK prefix
    W2 -> which thread, which cadence, which order, which startup, which shutdown
    W0 -> the subscription survives a reconnection without this module's involvement

W4 boundary: closed by default
    `build_transaction_surface` requires a `VClient` (hence `read` and `write`) and a
    `Profile`. Both exist: the writing `VClient` since W4-B (`adapters.vclient_write`) and
    the real `Profile` since W4-D (`core.production_profile`).

    What keeps the path closed is therefore not a missing dependency: a caller that
    assembles them gets a working surface. The only production code that does so is
    `lifecycle` (W4-E), and only when the configuration sets
    `[transaction_surface].enabled` to `true`. This is a weaker guarantee than an
    impossibility, so dedicated tests make it falsifiable rather than declarative.

What this module does not do
    No JSON decoding, no validation, no deduplication: W1 §11.3 hands the raw payload to the
    core, which is the sole judge. No ACK retry, no SUBACK, no second MQTT client, no lock
    added to the core.
"""

from __future__ import annotations

import logging
from typing import Final

from boilerack._deprecation import warn_renamed
from boilerack.adapters.config import MqttConfig
from boilerack.clock import Clock
from boilerack.command_intake import CommandIntake
from boilerack.core.engine import DEFAULT_QUEUE_CAPACITY, TransactionalCore
from boilerack.core.profile import Profile
from boilerack.transport.mqtt import Message, MqttClient
from boilerack.transport.vclient import VClient

__all__ = ["COMMAND_QOS", "TransactionSurface", "build_transaction_surface"]

logger = logging.getLogger(__name__)

#: Subscription QoS for the command topic. W1 §7.3 requires it to be explicit: the default
#: of `MqttClient.subscribe` is 0, and relying on it would mean requesting QoS 0 without
#: saying so.
COMMAND_QOS: Final = 1


class TransactionSurface:
    """Wired transactional path, driven from outside by its owner.

    Three methods, called in this exact order by the runner's loop (W2 §13.3), after
    `run_due()`:

        install()        once, before connect()
        admit_one()      at most one admission per iteration
        execute_one()    at most one execution per iteration

    None of these methods is called from Paho's network thread. The only code running there
    is `_deposit`, which performs nothing but a bounded deposit.
    """

    def __init__(
        self,
        *,
        core: TransactionalCore,
        intake: CommandIntake,
        mqtt: MqttClient,
        command_topic: str,
    ) -> None:
        self._core = core
        self._intake = intake
        self._mqtt = mqtt
        self._command_topic = command_topic
        self._installed = False

    # -- installation, before connect ----------------------------------------

    def install(self) -> None:
        """Register the handler, then subscribe. Must be called before `connect()`.

        The order matters twice:

        - W2 §18.3: the handler must be in place before any callback is possible.
          `PahoMqttClient._handler` is written here and read by `_on_message` without a lock;
          performing the write before `connect()` makes this absence of a lock safe by
          construction, never by timing. C11 applies the same reasoning to
          `mark_connected()`;
        - W1 §7.2: a single subscription, to this one topic, with no wildcard.

        The subscription is requested even while disconnected: W0 records the intent
        unconditionally and reissues it after each successful CONNACK. This module therefore
        duplicates no reconnection logic.

        `TransactionalCore.attach()` is not used: it would wire `submit` directly to the
        callback, which W2 §12.1.2 forbids at runtime.
        """
        if self._installed:
            raise RuntimeError("the transactional surface is already installed.")
        self._mqtt.set_message_handler(self._deposit)
        self._mqtt.subscribe(self._command_topic, qos=COMMAND_QOS)
        self._installed = True
        logger.info("command path OPEN: listening on %s", self._command_topic)

    # -- Paho callback context: deposit and nothing else ---------------------

    def _deposit(self, message: Message) -> None:
        """The only code executed on Paho's network thread (W2 §14.1).

        Does not publish, does not read `vclient`, touches no core structure, takes no lock
        and never blocks. The value returned by `offer` is deliberately ignored: an
        overflow is logged, not acknowledged (W2 §16.4).
        """
        self._intake.offer(message)

    # -- owner: admission, then execution ------------------------------------

    def admit_one(self) -> bool:
        """Admit at most one message. Return `True` if a message was admitted.

        W2 §13.1: one admission per iteration. It is the only cadence at which admission does
        not feed the core faster than execution drains it; the core's queue depth therefore
        returns to zero at the end of each nominal iteration.

        The value returned by `submit` is ignored: W1 §11.4 forbids basing any behaviour on it,
        since acknowledgement goes through MQTT.
        """
        message = self._intake.poll()
        if message is None:
            return False
        self._core.submit(message)
        return True

    def execute_one(self) -> None:
        """Execute at most one admitted transaction (W2 §13.1).

        `process_next()` returns `None` and does nothing when the queue is empty: "at most one"
        is never turned into "exactly one".

        `drain()` is called neither here nor at shutdown (W2 §19.5, §21): it inherits the
        unboundedness of the write, and a full drain exceeds the `TimeoutStopSec` margin
        established by C12 §10.
        """
        self._core.process_next()

    def admettre_un(self) -> bool:
        """Former name of `admit_one`."""
        warn_renamed("TransactionSurface.admettre_un()", "admit_one()")
        return self.admit_one()

    def executer_un(self) -> None:
        """Former name of `execute_one`."""
        warn_renamed("TransactionSurface.executer_un()", "execute_one()")
        self.execute_one()

    # -- inspection ----------------------------------------------------------

    @property
    def core(self) -> TransactionalCore:
        return self._core

    @property
    def intake(self) -> CommandIntake:
        return self._intake

    @property
    def command_topic(self) -> str:
        return self._command_topic

    @property
    def installed(self) -> bool:
        return self._installed


def build_transaction_surface(
    *,
    mqtt: MqttClient,
    clock: Clock,
    config: MqttConfig,
    vclient: VClient,
    profile: Profile,
    queue_capacity: int = DEFAULT_QUEUE_CAPACITY,
    intake_capacity: int | None = None,
) -> TransactionSurface:
    """Compose the transactional path. The **only place** where it is assembled.

    `mqtt` is the instance already constructed by the composition root: W1 §7.5 allows only one
    MQTT client at runtime, and W2 §26 restates it. No second instance, no second `client_id`,
    no second network loop.

    `clock` must be the instance already given to the runner and the publisher (W2, A-9):
    otherwise the core's time and the loop's would diverge.

    Configuration authorities: `config.command_topic` and `config.ack_topic_prefix` are passed
    explicitly. The `TransactionalCore` default remains a library default, but the composition
    does not rely on it: W1 §8.3 removed the double authority, and letting the default apply
    would recreate it.

    Intake capacity (W2 §16.3): the capacity MUST be >= the core's `queue_capacity`. This
    function is the only place that knows both values, so the floor is checked here. By default
    the intake capacity equals `queue_capacity`.

    Working assumption: this floor is not derived from a measured arrival rate. That rate is
    unknown I5 of W2, and this repository does not claim to resolve it. `queue_capacity` is used
    because it is the only quantity in the repository expressing how many pending commands
    Boilerack is designed to hold, and because this floor survives a change of cadence. No user
    configuration key is created: C10 and W1 §18 forbid it.
    """
    if intake_capacity is None:
        intake_capacity = queue_capacity
    if intake_capacity < queue_capacity:
        raise ValueError(
            "W2 §16.3: the intake capacity must be >= the core's queue_capacity "
            f"(intake={intake_capacity}, core={queue_capacity})."
        )
    core = TransactionalCore(
        clock=clock,
        vclient=vclient,
        mqtt=mqtt,
        profile=profile,
        queue_capacity=queue_capacity,
        ack_topic_prefix=config.ack_topic_prefix,
    )
    return TransactionSurface(
        core=core,
        intake=CommandIntake(intake_capacity),
        mqtt=mqtt,
        command_topic=config.command_topic,
    )
