"""MQTT connection state shared by the callback and business threads (lot C11).

Exact counterpart of `SignalStop` in C9: a dedicated object that receives
transitions from any thread and that only one thread consumes. It has a single
responsibility: answering "is a presence recovery due now?".

Why a separate module
    The publisher cannot host this primitive: a test enforces that it imports
    neither `threading` nor `asyncio`, and it holds no lock. The
    `boilerack.transport.mqtt` boundary is a pure declaration (Protocols and
    dataclasses) where a concurrent class does not belong. The composition root
    assembles and carries no mechanics. This leaf module therefore follows the
    placement of `clock.py` and `bounded_queue.py`.

Why a single lock is enough
    The public methods are short critical sections: none calls another, none
    invokes caller-supplied code, none does I/O. Neither nesting nor reentrancy
    is possible.

What this primitive is not
    Not a queue: the only useful information is "is a recovery due", which is
    idempotent and has no history. Not a clock. Not a state machine: two booleans
    are enough, and nothing more is added.
"""

from __future__ import annotations

import threading

__all__ = ["ConnectionState"]


class ConnectionState:
    """Current connection state, plus a cancellable recovery marker.

    Transition table (contract C11 §8.2):

    | Event                                | State             | Marker       |
    |--------------------------------------|-------------------|--------------|
    | `notify(True)`, state not connected  | becomes connected | **armed**    |
    | `notify(True)`, already connected    | unchanged         | unchanged    |
    | `notify(False)`                      | not connected     | **disarmed** |
    | `mark_connected()`                   | connected         | disarmed     |
    | `disarm()`                           | unchanged         | disarmed     |

    The resulting normative invariant:

        When the business thread consumes a recovery, the last observed
        transition must still be a successful connection. Any disconnection after
        arming cancels the pending recovery.

    This is why a simple monotonic marker is forbidden: it would announce
    `online` while the bridge is disconnected.
    """

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._connected = False
        self._recovery_pending = False

    # -- written from any thread ---------------------------------------------

    def notify(self, connected: bool) -> None:
        """Record a transition that was actually observed.

        Called from the transport's callback context, hence possibly from a thread
        other than the runner's. Does not block, does not raise.

        Arming only happens on a not connected -> connected transition: two
        successive connection notifications therefore yield a single recovery.
        """
        with self._guard:
            if connected:
                if not self._connected:
                    self._connected = True
                    self._recovery_pending = True
            else:
                self._connected = False
                self._recovery_pending = False

    # -- written from the business thread ------------------------------------

    def mark_connected(self) -> None:
        """Set the optimistic baseline: connected, no pending recovery.

        Called by `start()` **before opening the connection**, hence before any
        call that could make a callback possible. This placement is safe by
        construction, not by timing: no notification can precede it.

        The baseline is optimistic (no confirmation has been received yet), but
        any real notification then takes precedence over it, whenever it occurs.
        A failure to connect therefore resets the state, and a later success does
        count as a transition.
        """
        with self._guard:
            self._connected = True
            self._recovery_pending = False

    def disarm(self) -> None:
        """Cancel any pending recovery, leaving the connection state untouched.

        Called by `stop()`. Deliberately independent of any disconnection
        notification: the safety of the shutdown must not depend on a callback
        that the transport is not required to emit.
        """
        with self._guard:
            self._recovery_pending = False

    # -- consumption, business thread only -----------------------------------

    def consume_recovery(self) -> bool:
        """Return `True` at most once per transition, and disarm.

        Returns `True` if and only if a recovery is armed **and** the current
        state is still connected. In any other case, returns `False` without
        changing anything.
        """
        with self._guard:
            if self._recovery_pending and self._connected:
                self._recovery_pending = False
                return True
            return False

    # -- inspection ----------------------------------------------------------

    @property
    def connected(self) -> bool:
        """Last observed state. For observability and tests only.

        No production code reads this property: recovery is decided by
        `consume_recovery()`, never by repeatedly polling a state.
        """
        with self._guard:
            return self._connected
