"""Each replica's lesson cache emptied by ``NOTIFY baton_lessons_changed`` (data-model.md, "LISTEN and NOTIFY").

``SqlLessons`` sends the notification in the transaction that writes a lesson, so it arrives on commit only. The
listener holds its own LISTEN connection, outside the pool: on a notification it empties that organization's cached
lessons, and after a lost connection, when notifications may have been missed, every organization's (D798).
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid

from pyfly.container import component
from pyfly.context import post_construct, pre_destroy
from pyfly.core import Config
from pyfly.logging import get_logger

from baton_server.knowledge.application.ports import LessonCache
from baton_server.shared.persistence.live_source import RECONNECTED, NotificationListener
from baton_server.shared.persistence.notify import Channel

_log = get_logger(__name__)


@component
class LessonChangeListener:
    def __init__(self, config: Config, cache: LessonCache) -> None:
        self.cache = cache
        self._source = NotificationListener(str(config.get("pyfly.data.relational.url")))
        self._task: asyncio.Task[None] | None = None

    def down_for(self) -> float | None:
        """Seconds the LISTEN connection has been down, or None while it listens."""
        return self._source.down_for()

    @post_construct
    async def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="baton-lesson-cache-listener")

    @pre_destroy
    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _run(self) -> None:
        async for channel, payload in self._source.listen([Channel.LESSONS_CHANGED]):
            try:
                await self.changed(channel, payload)
            except Exception:
                _log.exception("lesson cache eviction failed", channel=channel)

    async def changed(self, channel: str, payload: str) -> None:
        if (channel, payload) == RECONNECTED:
            await self.cache.clear()
            return
        with contextlib.suppress(ValueError):
            await self.cache.evict(uuid.UUID(payload))
