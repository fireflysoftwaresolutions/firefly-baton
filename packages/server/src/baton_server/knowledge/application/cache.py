"""The per-replica cache of active lessons (data-model.md, "Knowledge"): 60 seconds, keys under the organization
(C-BE-21), evicted for the organization on every lesson change and on ``NOTIFY baton_lessons_changed``.

A read that began before a lesson write committed can end after the write's notification emptied the cache: what it
read may be old. So the cache counts each organization's changes, and a fill keeps what it read only while the count
it read before reading the lessons (``changes``) is still the count; the recall's READ COMMITTED unit reads the lessons
in a statement that starts after that.

The age of an entry is measured with a monotonic clock: it decides only how fresh a cache is, never a lease.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Sequence
from typing import Final

from pyfly.container import component

from baton_server.knowledge.application.ports import LessonCache
from baton_server.knowledge.domain.lessons import Lesson

TTL_SECONDS: Final = 60.0


@component
class ReplicaLessonCache(LessonCache):
    def __init__(self, *, ttl_seconds: float = TTL_SECONDS, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._ttl = ttl_seconds
        self._monotonic = monotonic
        self._entries: dict[uuid.UUID, dict[str, tuple[float, tuple[Lesson, ...]]]] = {}
        self._changes: dict[uuid.UUID, int] = {}
        self._cleared = 0

    async def get(self, org_id: uuid.UUID, key: str) -> Sequence[Lesson] | None:
        entry = self._entries.get(org_id, {}).get(key)
        if entry is None:
            return None
        stored_at, lessons = entry
        if self._monotonic() - stored_at >= self._ttl:
            del self._entries[org_id][key]
            return None
        return lessons

    async def changes(self, org_id: uuid.UUID) -> int:
        return self._cleared + self._changes.get(org_id, 0)

    async def put(self, org_id: uuid.UUID, key: str, lessons: Sequence[Lesson], *, since: int) -> None:
        if await self.changes(org_id) != since:
            return
        self._entries.setdefault(org_id, {})[key] = (self._monotonic(), tuple(lessons))

    async def evict(self, org_id: uuid.UUID) -> None:
        self._changes[org_id] = self._changes.get(org_id, 0) + 1
        self._entries.pop(org_id, None)

    async def clear(self) -> None:
        self._cleared += 1
        self._entries.clear()
