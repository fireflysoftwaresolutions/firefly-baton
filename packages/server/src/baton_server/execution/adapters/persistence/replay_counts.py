"""``replay_counts`` (revision 0088): the events each device replayed on a UTC day of database time.

A tenant table under forced row-level security, not tracked in history: a limit, not a record. The day is the UTC
day of the unit's database time (``now()``, the transaction's start), whatever the session's time zone, so a read
and an add of one unit name the same day and the hourly cleanup's days before yesterday are UTC's too.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Final

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from sqlalchemy import text

from baton_server.execution.adapters.persistence.models import ReplayCountModel
from baton_server.execution.application.ports import ReplayCounts

# Today is the UTC day of the unit's database time, CAST(timezone('UTC', now()) AS date), in both statements.
TODAYS_COUNT: Final = (
    "SELECT c.events FROM baton.replay_counts c "
    "WHERE c.org_id = :org_id AND c.day = CAST(timezone('UTC', now()) AS date) AND c.device_id = :device_id"
)
ADD_TO_TODAY: Final = (
    "INSERT INTO baton.replay_counts AS c (org_id, device_id, day, events) "
    "VALUES (:org_id, :device_id, CAST(timezone('UTC', now()) AS date), :events) "
    "ON CONFLICT ON CONSTRAINT replay_counts_pkey DO UPDATE SET events = c.events + EXCLUDED.events "
    "RETURNING c.events"
)


@repository
class SqlReplayCounts(Repository[ReplayCountModel, tuple[uuid.UUID, dt.date, uuid.UUID]], ReplayCounts):
    async def today(self, org_id: uuid.UUID, device_id: uuid.UUID) -> int:
        """One probe of ``replay_counts_pkey``: all three of its columns."""
        found = await self._require_session().scalar(text(TODAYS_COUNT), {"org_id": org_id, "device_id": device_id})
        return int(found or 0)

    async def add(self, org_id: uuid.UUID, device_id: uuid.UUID, events: int) -> int:
        """One upsert on ``replay_counts_pkey``. A unit that adds to a device's day another unit already added to
        waits for that unit's row and, under READ COMMITTED, adds to its committed count: no count is lost."""
        if events < 1:
            return await self.today(org_id, device_id)
        total = await self._require_session().scalar(
            text(ADD_TO_TODAY), {"org_id": org_id, "device_id": device_id, "events": events}
        )
        return int(total)
