"""The reading side of the live stream: one LISTEN connection per replica, and reads of ``live_events``.

The LISTEN connection is dedicated, outside the pool and never through a transaction pooler (data-model.md,
"Connections, timeouts and pooling"). Notifications are delivered only on commit and can be lost while the
connection is down, so after a reconnect the source yields :data:`RECONNECTED` once: the reader re-reads from its
last seen id of each organization and empties its caches (data-model.md, "LISTEN and NOTIFY").

``live_events`` is under the tenant policy, so :meth:`PostgresLiveSource.events_after` reads one organization's
events through :class:`LiveEventRepository` in a read unit with that organization bound.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncGenerator, Sequence
from typing import Any

import asyncpg

from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.live import LiveEventRepository, LiveRow
from baton_server.shared.persistence.notify import Channel

RECONNECTED = ("baton_reconnected", "")
"""Yielded once after the LISTEN connection was lost and opened again: notifications may have been missed."""


def asyncpg_dsn(url: str) -> str:
    """The driver's form of a SQLAlchemy URL (``postgresql+asyncpg://`` becomes ``postgresql://``)."""
    for prefix in ("postgresql+asyncpg://", "postgres+asyncpg://"):
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix) :]
    if url.startswith(("postgresql://", "postgres://")):
        return url
    raise ValueError("the live source needs a PostgreSQL URL")


class PostgresLiveSource:
    def __init__(
        self,
        dsn: str,
        events: LiveEventRepository,
        *,
        connect_args: dict[str, Any] | None = None,
        reconnect_delays: Sequence[float] = (0.1, 0.5, 1.0),
    ) -> None:
        self._dsn = asyncpg_dsn(dsn)
        self._events = events
        self._connect_args = dict(connect_args or {})
        self._reconnect_delays = tuple(reconnect_delays)

    async def listen(self, channels: Sequence[str]) -> AsyncGenerator[tuple[str, str]]:
        """Yield ``(channel, payload)`` for every notification on ``channels``, reconnecting when the connection
        is lost (then :data:`RECONNECTED` first). Runs until the caller stops iterating."""
        wanted = [Channel(channel).value for channel in channels]
        if not wanted:
            raise ValueError("listen to at least one channel")
        attempt = 0
        reconnected = False
        while True:
            queue: asyncio.Queue[tuple[str, str] | None] = asyncio.Queue()
            try:
                connection = await asyncpg.connect(self._dsn, **self._connect_args)
            except (OSError, asyncpg.PostgresError):
                await asyncio.sleep(self._reconnect_delays[min(attempt, len(self._reconnect_delays) - 1)])
                attempt += 1
                continue
            attempt = 0
            try:
                connection.add_termination_listener(lambda _connection, queue=queue: queue.put_nowait(None))
                for channel in wanted:
                    await connection.add_listener(
                        channel, lambda _c, _pid, name, payload, queue=queue: queue.put_nowait((name, payload))
                    )
                if reconnected:
                    yield RECONNECTED
                while (item := await queue.get()) is not None:
                    yield item
            finally:
                if not connection.is_closed():
                    await connection.close()
            reconnected = True

    async def oldest_id(self, org_id: uuid.UUID) -> int | None:
        """The id of the organization's oldest kept event (None when it has none), read like ``events_after``."""
        with bind_transaction_settings(TransactionSettings.system(org_id, "live-fan-out")):
            return await self._events.find_oldest_id(org_id)

    async def events_after(self, org_id: uuid.UUID, last_id: int, limit: int = 500) -> list[LiveRow]:
        """The organization's events after ``last_id``, oldest first, at most ``limit`` (1 to 500)."""
        if not 1 <= limit <= 500:
            raise ValueError("limit is 1 to 500")

        with bind_transaction_settings(TransactionSettings.system(org_id, "live-fan-out")):
            return await self._events.find_after(org_id, last_id, limit)
