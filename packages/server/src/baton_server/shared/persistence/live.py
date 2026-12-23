"""The live event writer: the events of a command are written as the last statements of its transaction.

``append`` buffers an event in the open unit; at commit, after every other statement (``before_commit`` with the
``LAST`` key), :class:`LiveEventRepository` takes the global live lock, inserts the buffered events with ids from
``live_event_seq`` (so ids follow commit order, ADR 0007) and sends one ``baton_live`` notification per organization
with the highest id it wrote. Readers re-read ``live_events`` from their last seen id, so one notification covers
every event of the transaction. ``live_events`` has one write path, this repository.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from pyfly.container import component, repository
from pyfly.data.relational.sqlalchemy import Repository
from sqlalchemy import func, insert, select

from baton_server.shared.persistence.locks import lock_live
from baton_server.shared.persistence.models import LiveEventModel
from baton_server.shared.persistence.notify import Channel, notify_on
from baton_server.shared.persistence.positions import POSITION_ATTRIBUTE
from baton_server.shared.persistence.synchronization import LAST, before_commit, open_unit

_BUFFER = "baton.live_events"
_AUDIENCES = ("project:", "member:", "admins:", "org:")


@dataclass(frozen=True, slots=True)
class LiveEvent:
    """One event for the stream: ``audience`` is ``project:<uuid>``, ``member:<uuid>``, ``admins:`` or ``org:``;
    ``type`` is the CloudEvents type without the ``io.firefly.baton.`` prefix; ``event`` holds ids, never text."""

    org_id: uuid.UUID
    project_id: uuid.UUID | None
    audience: str
    type: str
    event: dict[str, Any]


@dataclass(frozen=True, slots=True)
class LiveRow:
    id: int
    org_id: uuid.UUID
    project_id: uuid.UUID | None
    audience: str
    type: str
    event: dict[str, Any]
    created_at: dt.datetime


@repository
class LiveEventRepository(Repository[LiveEventModel, int]):
    async def write_all(self, events: Sequence[LiveEvent]) -> dict[uuid.UUID, int]:
        """Insert ``events`` under the live lock and announce each organization's highest id; returns them."""
        session = self._require_session()
        await lock_live(session)
        highest: dict[uuid.UUID, int] = {}
        for event in events:
            written = await session.execute(
                insert(LiveEventModel)
                .values(
                    id=func.nextval("baton.live_event_seq"),
                    org_id=event.org_id,
                    project_id=event.project_id,
                    audience=event.audience,
                    type=event.type,
                    event=event.event,
                )
                .returning(LiveEventModel.id)
            )
            highest[event.org_id] = int(written.scalar_one())
        for org_id, live_id in highest.items():
            await notify_on(session, Channel.LIVE, f"{org_id}:{live_id}")
        return highest

    async def find_oldest_id(self, org_id: uuid.UUID) -> int | None:
        """The id of the organization's oldest kept event, or None when it has none (``live_events_org_ix``); a
        reconnect with an older id has missed pruned events (R10.2)."""
        return await self._require_session().scalar(
            select(func.min(LiveEventModel.id)).where(LiveEventModel.org_id == org_id)
        )

    async def find_after(self, org_id: uuid.UUID, last_id: int, limit: int) -> list[LiveRow]:
        """The organization's events after ``last_id``, oldest first, at most ``limit``."""
        rows = await self._require_session().scalars(
            select(LiveEventModel)
            .where(LiveEventModel.org_id == org_id, LiveEventModel.id > last_id)
            .order_by(LiveEventModel.id)
            .limit(limit)
        )
        return [
            LiveRow(
                id=row.id,
                org_id=row.org_id,
                project_id=row.project_id,
                audience=row.audience,
                type=row.type,
                event=row.event,
                created_at=row.created_at,
            )
            for row in rows
        ]


@component
class LiveEventWriter:
    def __init__(self, events: LiveEventRepository) -> None:
        self._events = events

    async def append(self, event: LiveEvent) -> None:
        """Buffer ``event`` in the open unit; it is written when the unit commits, and dropped if it rolls back."""
        if not event.audience.startswith(_AUDIENCES):
            raise ValueError(f"unknown live event audience {event.audience!r}")
        unit = open_unit()
        unit.attributes.setdefault(_BUFFER, []).append(event)
        before_commit(LAST, self._flush)

    async def _flush(self) -> None:
        """The buffered events, each event of a journal entry (one with a ``batonchain``) with the unit's journal
        position as ``batonposition``, allocated just before (events.md, "Live stream")."""
        unit = open_unit()
        buffered: list[LiveEvent] = unit.attributes.pop(_BUFFER, [])
        if not buffered:
            return
        position = unit.attributes.get(POSITION_ATTRIBUTE)
        for event in buffered:
            if event.event.get("batonchain") is not None:
                event.event["batonposition"] = position
        await self._events.write_all(buffered)
