"""Bounded, deterministic FIFO queue.

Minimal primitive the core uses to bound pending work. It knows nothing of
`request_id`, deduplication, business priority or workers: it is a data
structure, not a scheduler.

Rejection on saturation is explicit (`QueueFull`), and so is getting from an
empty queue (`QueueEmpty`): no ambiguous sentinel value is returned.
"""

from __future__ import annotations

from collections import deque
from typing import Generic, TypeVar

T = TypeVar("T")


class QueueFull(Exception):
    """Raised when `put` is called on a full queue."""


class QueueEmpty(Exception):
    """Raised when `get` is called on an empty queue."""


class BoundedQueue(Generic[T]):
    """Fixed-capacity FIFO queue.

    Tracks the current depth and the maximum reached since creation, so that
    pressure can be observed without instrumenting the core.
    """

    def __init__(self, capacity: int) -> None:
        if capacity <= 0:
            raise ValueError(f"capacity must be strictly positive: {capacity!r}")
        self._capacity = capacity
        self._items: deque[T] = deque()
        self._max_depth_observed = 0

    def put(self, item: T) -> None:
        """Admit an item, or raise `QueueFull` if the queue is full."""
        if len(self._items) >= self._capacity:
            raise QueueFull(f"queue full (capacity={self._capacity})")
        self._items.append(item)
        if len(self._items) > self._max_depth_observed:
            self._max_depth_observed = len(self._items)

    def get(self) -> T:
        """Remove and return the oldest item, or raise `QueueEmpty`."""
        if not self._items:
            raise QueueEmpty("queue empty")
        return self._items.popleft()

    @property
    def capacity(self) -> int:
        return self._capacity

    @property
    def depth(self) -> int:
        """Number of items currently queued."""
        return len(self._items)

    @property
    def max_depth_observed(self) -> int:
        """Maximum depth reached since creation."""
        return self._max_depth_observed

    def __len__(self) -> int:
        return len(self._items)
