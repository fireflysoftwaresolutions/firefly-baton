"""baton watch's client sequences on PostgreSQL (ADR 0039 decision 4), as a pyfly ``@repository`` implementing
``integration.watch.ports.WatchSequences``: one row of ``baton.watch_client_events`` per organization, device and
client sequence, so a repeated observation is answered and not recorded again.

One statement in the request's unit: ``INSERT … ON CONFLICT (org_id, device_id, client_seq) DO NOTHING RETURNING
1``. A row back means the first time; none, a repeat. The primary key is the conflict target and the only probe;
``received_at`` keeps its database default, and ``watch_client_events_age_ix`` serves the 30-day cleanup.
"""

from __future__ import annotations

import uuid

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from pyfly.data.relational.upsert import insert_if_absent
from sqlalchemy import Table

from baton_server.execution.adapters.persistence.models import WatchClientEventModel
from baton_server.integration.watch.ports import WatchSequences


def _table() -> Table:
    table = WatchClientEventModel.__table__
    if not isinstance(table, Table):
        raise TypeError("WatchClientEventModel is not mapped to a table")
    return table


@repository
class SqlWatchSequences(Repository[WatchClientEventModel, tuple[uuid.UUID, uuid.UUID, int]], WatchSequences):
    async def seen(self, org_id: uuid.UUID, device_id: uuid.UUID, client_seq: int) -> bool:
        return await insert_if_absent(
            self._require_session(),
            _table(),
            {"org_id": org_id, "device_id": device_id, "client_seq": client_seq},
            key=("org_id", "device_id", "client_seq"),
        )
