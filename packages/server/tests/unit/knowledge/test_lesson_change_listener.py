"""What a replica's lesson cache listener does with each notification of ``baton_lessons_changed`` (D798): it empties
that organization's cached lessons, every organization's after a lost LISTEN connection, and ignores a payload that
names no organization; a read that began before a change keeps nothing it read."""

import uuid

from pyfly.core import Config

from baton_server.knowledge.adapters.persistence.changes import LessonChangeListener
from baton_server.knowledge.application.cache import ReplicaLessonCache
from baton_server.shared.persistence.live_source import RECONNECTED

ACME = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
GLOBEX = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e70")
KEY = "project:research"


def listener() -> tuple[LessonChangeListener, ReplicaLessonCache]:
    cache = ReplicaLessonCache()
    config = Config({"pyfly": {"data": {"relational": {"url": "postgresql+asyncpg://baton@localhost/baton"}}}})
    return LessonChangeListener(config, cache), cache


async def cached(cache: ReplicaLessonCache) -> None:
    for org_id in (ACME, GLOBEX):
        await cache.put(org_id, KEY, [], since=await cache.changes(org_id))


async def test_a_change_empties_the_cached_lessons_of_its_organization_only() -> None:
    found, cache = listener()
    await cached(cache)
    await found.changed("baton_lessons_changed", str(ACME))
    assert (await cache.get(ACME, KEY), await cache.get(GLOBEX, KEY)) == (None, ())


async def test_a_reconnected_listener_empties_every_organizations_cached_lessons() -> None:
    found, cache = listener()
    await cached(cache)
    await found.changed(*RECONNECTED)
    assert (await cache.get(ACME, KEY), await cache.get(GLOBEX, KEY)) == (None, None)


async def test_a_payload_that_names_no_organization_empties_nothing() -> None:
    found, cache = listener()
    await cached(cache)
    await found.changed("baton_lessons_changed", "not-an-organization")
    assert (await cache.get(ACME, KEY), await cache.get(GLOBEX, KEY)) == ((), ())


async def test_a_read_that_began_before_a_change_of_its_organization_keeps_nothing_it_read() -> None:
    """The read saw the lessons before a write committed; the write's notification came while it ran."""
    found, cache = listener()
    acme, globex = await cache.changes(ACME), await cache.changes(GLOBEX)
    await found.changed("baton_lessons_changed", str(ACME))
    await cache.put(ACME, KEY, [], since=acme)
    await cache.put(GLOBEX, KEY, [], since=globex)
    assert (await cache.get(ACME, KEY), await cache.get(GLOBEX, KEY)) == (None, ())
    await cache.put(ACME, KEY, [], since=await cache.changes(ACME))  # a read that began after it
    assert await cache.get(ACME, KEY) == ()


async def test_a_read_that_began_before_a_reconnect_keeps_nothing_it_read_for_any_organization() -> None:
    found, cache = listener()
    acme, globex = await cache.changes(ACME), await cache.changes(GLOBEX)
    await found.changed(*RECONNECTED)
    await cache.put(ACME, KEY, [], since=acme)
    await cache.put(GLOBEX, KEY, [], since=globex)
    assert (await cache.get(ACME, KEY), await cache.get(GLOBEX, KEY)) == (None, None)
