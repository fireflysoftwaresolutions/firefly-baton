"""The retry policy for transactions that lost a race: serialization failures, deadlocks and lock timeouts.

A command that fails with ``40001`` (serialization failure, also raised by the journal's chain guard when another
append moved the head), ``40P01`` (deadlock detected) or ``55P03`` (lock not available: ``lock_timeout``) is run
again from the start in a new transaction, up to three times, after 10, 40 and 160 ms with jitter. After that the
command fails with :class:`DatabaseBusy`, which the web layer answers with 503 and ``Retry-After: 1``
(data-model.md, "Transactions per command"). Nothing else is retried, and never a commit whose outcome is unknown.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field

from pyfly.data.transaction import CommitOutcomeUnknownError

from baton_server.shared.kernel.errors import Unavailable

RETRYABLE_SQLSTATES = frozenset({"40001", "40P01", "55P03"})


class DatabaseBusy(Unavailable):
    """A command lost its race against others more times than the policy retries; the client may retry shortly."""

    def __init__(self, sqlstate: str) -> None:
        super().__init__("The database is busy with conflicting work; retry shortly.", retry_after_seconds=1)
        self.sqlstate = sqlstate


def sqlstate(error: BaseException) -> str | None:
    """The PostgreSQL SQLSTATE behind ``error``: on the error, its ``orig`` (SQLAlchemy) or its causes."""
    seen: set[int] = set()
    pending: list[BaseException | None] = [error]
    while pending:
        current = pending.pop(0)
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        for attribute in ("sqlstate", "pgcode"):
            value = getattr(current, attribute, None)
            if isinstance(value, str) and len(value) == 5:
                return value
        orig = getattr(current, "orig", None)
        pending.extend([orig if isinstance(orig, BaseException) else None, current.__cause__, current.__context__])
    return None


def retryable(error: BaseException) -> str | None:
    """The SQLSTATE that makes ``error`` worth a new attempt, or None."""
    if isinstance(error, CommitOutcomeUnknownError):
        return None  # it may have committed: a second attempt could apply the command twice
    code = sqlstate(error)
    return code if code in RETRYABLE_SQLSTATES else None


@dataclass(frozen=True)
class RetryPolicy:
    """Backoff before each new attempt; ``jitter`` spreads each delay over ``delay * (1 ± jitter)``."""

    delays: Sequence[float] = (0.010, 0.040, 0.160)
    jitter: float = 0.5
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    random: Callable[[], float] = field(default_factory=lambda: random.SystemRandom().random)

    async def run[T](self, attempt: Callable[[], Awaitable[T]]) -> T:
        """Run ``attempt``; run it again after a retryable failure while delays remain."""
        for delay in (*self.delays, None):
            try:
                return await attempt()
            except Exception as error:
                code = retryable(error)
                if code is None:
                    raise
                if delay is None:
                    raise DatabaseBusy(code) from error
                await self.sleep(delay * (1 - self.jitter + 2 * self.jitter * self.random()))
        raise AssertionError("unreachable: the last attempt either returns or raises")
