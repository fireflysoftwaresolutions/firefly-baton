"""How often a call renews its session on a replica: at most once every 15 seconds (D358).

Both inbound paths renew a session as a call of it: a REST call with a session token (execution's
``SessionCallHeartbeat`` filter) and an MCP tool call that resolves its session (the MCP ``ToolKit``). A CLI calls a few
times a minute, but a session an SDK or a chat drives can call many times a second, and each renewal is a write unit
that updates the session row, and the session's active interval, before the call. Fifteen seconds loses nothing a
renewal is for: the lease is minutes long, a session turns idle after minutes without activity and stale after 90
seconds without a beat, and an interval's tail is 5 minutes. The throttle is in process: each replica counts its own
renewals, so a session whose calls go to two replicas renews at most twice in the interval.
"""

from __future__ import annotations

import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from typing import Final

BEAT_EVERY_SECONDS: Final = 15.0
"""At most one beat per session in this time on a replica (D358)."""


class BeatThrottle:
    """Which sessions are due a beat on this replica: one whose last beat here is ``BEAT_EVERY_SECONDS`` old or
    more, or that has not beaten here. Marks older than that are forgotten as later beats come, so the throttle holds
    only the sessions that beat in the last 15 seconds."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic, every: float = BEAT_EVERY_SECONDS) -> None:
        self._clock = clock
        self._every = every
        self._beaten: OrderedDict[uuid.UUID, float] = OrderedDict()  # oldest beat first

    def due(self, session_id: uuid.UUID) -> bool:
        """Whether ``session_id`` beats now; a session that does is marked as beaten now."""
        now = self._clock()
        while self._beaten:
            oldest, at = next(iter(self._beaten.items()))
            if now - at < self._every:
                break
            del self._beaten[oldest]
        if session_id in self._beaten:
            return False
        self._beaten[session_id] = now
        return True

    def tracked(self) -> int:
        """How many sessions beat here in the last 15 seconds (as of the last beat)."""
        return len(self._beaten)
