"""Cross-thread intake of incoming MQTT commands (lot W3).

Implements W2 §14 and §16. This is the only structure the Paho callback context
is allowed to touch: it deposits the raw `Message` and returns.

Why a standard queue rather than a home-made abstraction
    W2 §14.2 finds that no primitive of the repository fits (`ConnectionState`
    carries an idempotent boolean without history, `SignalStop` counts bytes,
    and `BoundedQueue` is not thread-safe), then notes that the standard library
    already offers exactly what is needed. `queue.Queue` is bounded and
    thread-safe; this class only gives it the contracted semantics, without
    reimplementing its mechanics.

What this class guarantees
    - non-blocking deposit: `offer()` never makes Paho's network thread wait. W2
      §6 fact 5: a callback that does not return prevents `loop_misc()` from
      being reached, which freezes the keepalive and makes the broker disconnect;
    - bounded: the capacity is fixed, and overflow is an observable fact, never
      memory growth fed by the network (W2 §16.1);
    - overflow is logged and counted, without any ACK (W2 §16.4): there was no
      admission, hence no `request_id` known to the core, hence nothing to
      acknowledge and no C3 promise at stake.

What this class is not
    Neither a core queue (`BoundedQueue` alone carries `queue_full`), nor a
    deduplication point, nor a decoder. It carries bytes already wrapped by the
    adapter, without reading them.

Consumed by a single thread
    `poll()` is called by the owner in the sense of W2 §12, never by the callback
    thread. The pattern is that of `ConnectionState` and `SignalStop`: written
    from any thread, consumed by only one.
"""

from __future__ import annotations

import logging
import queue

from boilerack.transport.mqtt import Message

__all__ = ["CommandIntake"]

logger = logging.getLogger(__name__)


class CommandIntake:
    """Bounded, thread-safe queue, filled by Paho and consumed by the owner.

    The capacity is supplied by the caller: the composition knows both this value
    and the core's `queue_capacity`, so it is the one that enforces the floor of
    W2 §16.3. This class remains a leaf with no dependency on `boilerack.core`.
    """

    def __init__(self, capacity: int) -> None:
        if not isinstance(capacity, int) or isinstance(capacity, bool):
            raise ValueError(f"capacity must be an integer: {capacity!r}")
        if capacity <= 0:
            raise ValueError(f"capacity must be strictly positive: {capacity!r}")
        self._capacity = capacity
        self._slot_queue: queue.Queue[Message] = queue.Queue(maxsize=capacity)
        self._overflow_count = 0

    # -- deposit, from any thread --------------------------------------------

    def offer(self, message: Message) -> bool:
        """Deposit a message. Never blocks. Returns `False` if the intake is full.

        This return value neither produces nor implies any ACK: it serves
        observability and tests, not acknowledging a requester.
        """
        try:
            self._slot_queue.put_nowait(message)
        except queue.Full:
            self._overflow_count += 1
            # W2 §16.4: logged, without ACK, and not to be equated with the outage
            # window of W1 §17.3 -- here the bridge is connected and healthy.
            logger.warning(
                "command intake full, message dropped without acknowledgement "
                "capacity=%d topic=%s overflows=%d",
                self._capacity,
                message.topic,
                self._overflow_count,
            )
            return False
        return True

    # -- consumption, owner only ---------------------------------------------

    def poll(self) -> Message | None:
        """Remove the oldest message, or return `None` if the intake is empty.

        Never blocks. Called only from the owner context (W2 §12).
        """
        try:
            return self._slot_queue.get_nowait()
        except queue.Empty:
            return None

    # -- inspection ----------------------------------------------------------

    @property
    def capacity(self) -> int:
        return self._capacity

    @property
    def depth(self) -> int:
        """Current depth. Indicative: another thread may deposit in the meantime."""
        return self._slot_queue.qsize()

    @property
    def overflows(self) -> int:
        """Number of messages dropped for lack of room since creation."""
        return self._overflow_count
