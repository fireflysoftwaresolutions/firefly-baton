"""The replica's lesson cache as a pyfly bean: a service that asks for the ``LessonCache`` port gets it."""

from __future__ import annotations

import uuid

from pyfly.testing import service_slice

from baton_server.knowledge.application.cache import ReplicaLessonCache
from baton_server.knowledge.application.ports import LessonCache

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")


async def test_the_container_binds_the_lesson_cache_port_to_the_replica_cache() -> None:
    async with await service_slice(ReplicaLessonCache) as context:
        cache = context.get_bean(LessonCache)
        await cache.put(ORG, "recall", [], since=await cache.changes(ORG))
        assert isinstance(cache, ReplicaLessonCache)
        assert await cache.get(ORG, "recall") == ()
