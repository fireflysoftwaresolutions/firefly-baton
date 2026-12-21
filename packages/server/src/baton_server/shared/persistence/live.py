"""The live event writer: the events of a command are written as the last statements of its transaction.

``append`` buffers an event in the open unit; at commit, after every other statement, the writer takes the global
live lock, inserts the buffered events with ids from ``live_event_seq`` (so ids follow commit order, ADR 0007) and
sends one ``baton_live`` notification per organization with the highest id it wrote. Readers re-read
``live_events`` from their last seen id, so one notification covers every event of the transaction.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text

from baton_server.shared.persistence.locks import ScopeLocks
from baton_server.shared.persistence.notify import Channel, notify
from baton_server.shared.persistence.session import ambient_session
from baton_server.shared.persistence.unit_of_work import LAST, PostgresUnitOfWork

_BUFFER = "baton.live_events"
_INSERT = text(
    "INSERT INTO baton.live_events (id, org_id, project_id, audience, type, event) "
    "VALUES (nextval('baton.live_event_seq'), :org_id, :project_id, :audience, :type, CAST(:event AS jsonb)) "
    "RETURNING id"
)


@dataclass(frozen=True, slots=True)
class LiveEvent:
    """One event for the stream: ``audience`` is ``project:<uuid>``, ``member:<uuid>``, ``admins:`` or ``org:``;
    ``type`` is the CloudEvents type without the ``io.firefly.baton.`` prefix; ``event`` holds ids, never text."""

    org_id: uuid.UUID
    project_id: uuid.UUID | None
    audience: str
    type: str
    event: dict[str, Any]


class LiveEventWriter:
    def __init__(self, unit_of_work: PostgresUnitOfWork) -> None:
        self._unit_of_work = unit_of_work

    async def append(self, event: LiveEvent) -> None:
        """Buffer ``event`` in the open unit; it is written when the unit commits, and dropped if it rolls back."""
        if not event.audience.startswith(("project:", "member:", "admins:", "org:")):
            raise ValueError(f"unknown live event audience {event.audience!r}")
        session = ambient_session()
        buffered: list[LiveEvent] = session.info.setdefault(_BUFFER, [])
        buffered.append(event)
        self._unit_of_work.before_commit(LAST, self._flush)

    async def _flush(self) -> None:
        session = ambient_session()
        buffered: list[LiveEvent] = session.info.pop(_BUFFER, [])
        if not buffered:
            return
        await ScopeLocks().lock_live()
        highest: dict[uuid.UUID, int] = {}
        for event in buffered:
            written = await session.execute(
                _INSERT,
                {
                    "org_id": event.org_id,
                    "project_id": event.project_id,
                    "audience": event.audience,
                    "type": event.type,
                    "event": json.dumps(event.event, sort_keys=True),
                },
            )
            highest[event.org_id] = int(written.scalar_one())
        for org_id, live_id in highest.items():
            await notify(Channel.LIVE, f"{org_id}:{live_id}")
