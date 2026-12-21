"""``PositionPort`` on PostgreSQL: the SQL of shared.persistence.positions, which the ``as_of`` reader shares."""

from __future__ import annotations

import datetime as dt
import uuid

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository

from baton_server.journal.adapters.persistence.models import JournalTransactionModel
from baton_server.journal.application.ports import AsOf, JournalExtent, PositionPort
from baton_server.shared.persistence import positions


@repository
class SqlPositions(Repository[JournalTransactionModel, tuple[uuid.UUID, int]], PositionPort):
    async def commit_position(self) -> int:
        return await positions.commit_position(self._require_session())

    async def resolve(self, org_id: uuid.UUID, as_of: int | dt.datetime) -> AsOf:
        resolved = await positions.resolve(self._require_session(), org_id, as_of)
        return AsOf(resolved.position, resolved.committed_at, resolved.head)

    async def head(self, org_id: uuid.UUID) -> int:
        return await positions.head(self._require_session(), org_id)

    async def extent(self, org_id: uuid.UUID) -> JournalExtent:
        found = await positions.extent(self._require_session(), org_id)
        return JournalExtent(found.head, found.oldest, found.oldest_committed_at)
