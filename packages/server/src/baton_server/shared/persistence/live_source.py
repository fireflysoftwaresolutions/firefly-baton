"""The reading side of the live stream: one LISTEN connection per replica, and reads of ``live_events``.

The LISTEN connection is dedicated, outside the pool and never through a transaction pooler (data-model.md,
"Connections, timeouts and pooling"). Notifications are delivered only on commit and can be lost while the
connection is down, so after a reconnect the source yields :data:`RECONNECTED` once: the reader re-reads from its
last seen id of each organization and empties its caches (data-model.md, "LISTEN and NOTIFY").

``live_events`` is under the tenant policy, so :meth:`PostgresLiveSource.events_after` reads one organization's
events in a short read-only unit with that organization set.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import uuid
from collections.abc import AsyncGenerator, Sequence
from dataclasses import dataclass
from typing import Any

import asyncpg
from sqlalchemy import text

from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.notify import Channel
from baton_server.shared.persistence.session import ambient_session
from baton_server.shared.persistence.unit_of_work import PostgresUnitOfWork

RECONNECTED = ("baton_reconnected", "")
"""Yielded once after the LISTEN connection was lost and opened again: notifications may have been missed."""

_EVENTS_AFTER = text(
    "SELECT id, org_id, project_id, audience, type, event, created_at FROM baton.live_events "
    "WHERE org_id = :org_id AND id > :last_id ORDER BY id LIMIT :limit"
)


@dataclass(frozen=True, slots=True)
class LiveRow:
    id: int
    org_id: uuid.UUID
    project_id: uuid.UUID | None
    audience: str
    type: str
    event: dict[str, Any]
    created_at: dt.datetime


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
        unit_of_work: PostgresUnitOfWork,
        *,
        connect_args: dict[str, Any] | None = None,
        reconnect_delays: Sequence[float] = (0.1, 0.5, 1.0),
    ) -> None:
        self._dsn = asyncpg_dsn(dsn)
        self._unit_of_work = unit_of_work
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

    async def events_after(self, org_id: uuid.UUID, last_id: int, limit: int = 500) -> list[LiveRow]:
        """The organization's events after ``last_id``, oldest first, at most ``limit`` (1 to 500)."""
        if not 1 <= limit <= 500:
            raise ValueError("limit is 1 to 500")

        async def read() -> list[LiveRow]:
            rows = await ambient_session().execute(
                _EVENTS_AFTER, {"org_id": org_id, "last_id": last_id, "limit": limit}
            )
            return [
                LiveRow(
                    id=int(row.id),
                    org_id=row.org_id,
                    project_id=row.project_id,
                    audience=row.audience,
                    type=row.type,
                    event=json.loads(row.event) if isinstance(row.event, str) else row.event,
                    created_at=row.created_at,
                )
                for row in rows
            ]

        return await self._unit_of_work.run(TransactionSettings.system(org_id, "live-fan-out"), read, read_only=True)
