"""Volatile deduplication: `in_flight` registry and terminal cache.

Two distinct structures with opposite roles:

- `InFlightRegistry` reserves the `request_id`s being processed, to prevent
  duplicate work within one process lifetime. An identifier stays there until
  its terminal verdict is produced, then is removed.
- `TerminalCache` maps a `request_id` to its terminal verdict, with a
  monotonic TTL, so the verdict can be replayed without re-execution.

Doctrine (v1): this memory is volatile. It prevents duplicate work during the
life of the process, but claims no persistence across a restart or beyond TTL
expiry. The cache never contains `accepted` (not terminal).
"""

from __future__ import annotations

from boilerack.clock import Clock
from boilerack.core.ack import Ack

DEFAULT_TERMINAL_TTL_SECONDS = 60.0


class InFlightRegistry:
    """Set of `request_id`s admitted but not yet concluded."""

    def __init__(self) -> None:
        self._ids: set[str] = set()

    def reserve(self, request_id: str) -> bool:
        """Reserve an identifier. Return `False` if it was already present."""
        if request_id in self._ids:
            return False
        self._ids.add(request_id)
        return True

    def contains(self, request_id: str) -> bool:
        return request_id in self._ids

    def release(self, request_id: str) -> None:
        """Remove an identifier (when its terminal verdict is produced)."""
        self._ids.discard(request_id)

    def __len__(self) -> int:
        return len(self._ids)


class TerminalCache:
    """`request_id -> terminal verdict` cache, bounded by a monotonic TTL.

    Bounded in time, not (yet) in number of entries: purging is lazy (when an
    expired entry is accessed) or explicit (`purge()`). Under a stream of unique
    identifiers the cache grows until the next purge. This is acceptable in v1
    (volatile memory, short TTL); a size/eviction policy would belong to a later
    lot.

    The TTL is not sliding: the deadline is set once, on insertion (`put`);
    `get` never extends it.
    """

    def __init__(
        self, clock: Clock, ttl_seconds: float = DEFAULT_TERMINAL_TTL_SECONDS
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError(f"the TTL must be strictly positive: {ttl_seconds!r}")
        self._clock = clock
        self._ttl = float(ttl_seconds)
        self._entries: dict[str, tuple[Ack, float]] = {}

    def put(self, request_id: str, ack: Ack) -> None:
        """Store a terminal verdict. Refuses any non-terminal ACK."""
        if not ack.is_terminal:
            raise ValueError(
                f"the terminal cache refuses a non-terminal ACK: {ack.status.value}"
            )
        deadline = self._clock.monotonic() + self._ttl
        self._entries[request_id] = (ack, deadline)

    def get(self, request_id: str) -> Ack | None:
        """Return the verdict if present and not expired, otherwise `None`.

        An expired entry is purged on access (deterministic lazy purge).
        """
        entry = self._entries.get(request_id)
        if entry is None:
            return None
        ack, deadline = entry
        if self._clock.monotonic() >= deadline:
            del self._entries[request_id]
            return None
        return ack

    def purge(self) -> int:
        """Purge all expired entries. Return the number purged."""
        now = self._clock.monotonic()
        expired = [rid for rid, (_, deadline) in self._entries.items() if now >= deadline]
        for rid in expired:
            del self._entries[rid]
        return len(expired)

    def __len__(self) -> int:
        return len(self._entries)
