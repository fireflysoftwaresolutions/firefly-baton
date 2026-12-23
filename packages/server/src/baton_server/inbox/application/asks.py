"""Standing asks (D493): an ask baton keeps current while what it asks still waits, in the caller's unit of work.

The context that owns the record says who may answer it now, what waits and since when; this keeps exactly one open
item per such member about the record: it adds the missing ones, restates the others, and closes the items of
members it no longer names, a second open item of one member included. Ending the ask closes every open item.
Calling it again with the same facts changes nothing, so a replayed cause leaves one item per member.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection

from pyfly.container import service

from baton_server.inbox.application.ports import InboxRepository
from baton_server.inbox.domain.inbox import InboxItem, InboxKind
from baton_server.shared.kernel.clock import DatabaseClock


@service
class StandingAsks:
    def __init__(self, items: InboxRepository, clock: DatabaseClock) -> None:
        self._items = items
        self._clock = clock

    async def keep(
        self,
        org_id: uuid.UUID,
        *,
        ref_type: str,
        ref_id: str,
        project_id: uuid.UUID | None,
        member_ids: Collection[uuid.UUID],
        summary: str,
        since: dt.datetime,
        group_key: str | None = None,
    ) -> None:
        """One open notice per member of ``member_ids`` about the record, saying ``summary``, its ``created_at``
        ``since`` (when the earliest of what waits began to wait); the other open items about it close. A new item
        takes ``group_key``, which lets its context find every open ask of one kind (``InboxRepository.group``)."""
        wanted = frozenset(member_ids)
        now = await self._clock.now()
        kept: set[uuid.UUID] = set()
        for item in await self._items.open_for_ref(org_id, ref_type, ref_id):
            if item.member_id in wanted and item.member_id not in kept:
                kept.add(item.member_id)
                if item.restate(summary, since):
                    await self._items.save(item)
            else:
                item.close(now)
                await self._items.save(item)
        for member_id in sorted(wanted - kept):
            await self._items.add(
                InboxItem.new(
                    org_id=org_id,
                    member_id=member_id,
                    kind=InboxKind.NOTICE,
                    ref_type=ref_type,
                    ref_id=ref_id,
                    summary=summary,
                    project_id=project_id,
                    now=since,
                    group_key=group_key,
                )
            )

    async def end(self, org_id: uuid.UUID, *, ref_type: str, ref_id: str) -> None:
        """Nothing waits any more: every open item about the record closes."""
        now = await self._clock.now()
        for item in await self._items.open_for_ref(org_id, ref_type, ref_id):
            item.close(now)
            await self._items.save(item)
