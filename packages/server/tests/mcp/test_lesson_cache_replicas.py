"""Replicas of the server on one PostgreSQL 17 (data-model.md, "LISTEN and NOTIFY"): a lesson written through one
replica empties every replica's lesson cache for the organization within a second, so each reads the lesson fresh
instead of serving its cached list for up to a minute (D798).

The server runs as one replica. A second replica is its lesson cache and the listener bean that empties it, started on
its own LISTEN connection to the same database: pyfly keeps one transaction context per process, so a second whole
server cannot share this process.

The work is research: a market study's lesson about checking a source's date before citing it.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from pyfly.core import Config

from baton_server.journal.adapters.persistence import TextRepository
from baton_server.journal.domain.entries import StoredText
from baton_server.knowledge.adapters.persistence.changes import LessonChangeListener
from baton_server.knowledge.application.cache import ReplicaLessonCache
from baton_server.knowledge.application.ports import LessonRepository
from baton_server.knowledge.domain.lessons import Lesson, ScopeKind, Severity
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.events import TextField
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running

pytestmark = pytest.mark.asyncio(loop_scope="module")

KEY = "project:research"
FRESH_WITHIN = 1.0


async def listening(listener: LessonChangeListener) -> None:
    """Until the listener's LISTEN connection is up: a notification sent before it would never reach it."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 10.0
    while listener.down_for() is not None:
        assert loop.time() < deadline, "the listener never opened its LISTEN connection"
        await asyncio.sleep(0.02)


@pytest_asyncio.fixture(loop_scope="module")
async def other_replica(baton: Any) -> AsyncIterator[tuple[ReplicaLessonCache, LessonChangeListener]]:
    cache = ReplicaLessonCache()
    config = Config({"pyfly": {"data": {"relational": {"url": baton.url("baton_app", driver="asyncpg")}}}})
    listener = LessonChangeListener(config, cache)
    await listener.start()
    try:
        await listening(listener)
        yield cache, listener
    finally:
        await listener.stop()


async def lesson_of(replica: Running, org: Organization) -> Lesson:
    prevention = TextField("prevention", "Check the source's date first", org.member_id)
    text = StoredText.commit(uuid.uuid4(), prevention)
    await replica.bean(TextRepository).add(org.id, text)
    return Lesson(
        id=uuid.uuid4(),
        org_id=org.id,
        human_id="L-iie2a0000001",
        scope_kind=ScopeKind.PROJECT,
        project_id=org.project_id,
        initiative_id=None,
        title="Check a source's date before citing it",
        kind="pitfall",
        severity=Severity.MEDIUM,
        prevention=TextField("prevention", text.body, org.member_id, text.id, text.commitment),
        first_seen=dt.date(2026, 12, 1),
        last_seen=dt.date(2026, 12, 24),
        created_at=dt.datetime(2026, 12, 24, 9, 0, tzinfo=dt.UTC),
        recorded_trust=TrustLevel.DEVICE_CLI,
        recorded_by_member_id=org.member_id,
    )


async def emptied(cache: ReplicaLessonCache, org_id: uuid.UUID) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + FRESH_WITHIN
    while await cache.get(org_id, KEY) is not None:
        assert loop.time() < deadline, "the replica still serves its cached lessons"
        await asyncio.sleep(0.02)


async def test_a_lesson_written_through_one_replica_empties_the_others_lesson_cache_within_a_second(
    application: Running, organization: Organization, other_replica: tuple[ReplicaLessonCache, LessonChangeListener]
) -> None:
    cache, _ = other_replica
    await cache.put(organization.id, KEY, [], since=await cache.changes(organization.id))
    unrelated = uuid.uuid4()
    await cache.put(unrelated, KEY, [], since=await cache.changes(unrelated))

    written: list[Lesson] = []

    async def write() -> None:
        written.append(await lesson_of(application, organization))
        await application.bean(LessonRepository).add(written[0])

    await application.in_unit(organization.id, organization.member_id, write)

    await emptied(cache, organization.id)
    assert await cache.get(unrelated, KEY) == ()  # another organization's lessons stay cached

    await cache.put(organization.id, KEY, [], since=await cache.changes(organization.id))

    async def confirm() -> None:
        lesson = written[0]
        lesson.title, lesson.version = "Check a source's publication date before citing it", lesson.version + 1
        await application.bean(LessonRepository).save(lesson, based_on=lesson.version - 1)

    await application.in_unit(organization.id, organization.member_id, confirm)

    await emptied(cache, organization.id)


async def test_the_server_listens_for_lesson_changes_with_its_own_replica_cache(application: Running) -> None:
    listener = application.bean(LessonChangeListener)
    await listening(listener)
    assert listener.cache is application.bean(ReplicaLessonCache)
