"""The stored mentions of one source, as ``SqlMentions.replace`` writes them on PostgreSQL 17 with row-level security
on: each save of a text replaces its source's mentions with the people that text names now.

- Two saves of one source at once (two sections of one note, saved by two people) leave the mentions of the save that
  committed last, never both lists: the second waits for the first's transaction-scoped lock on the source before it
  deletes, so it sees and replaces the first's rows.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.inbox.adapters.persistence.inbox import SqlMentions
from baton_server.inbox.application.ports import MentionTarget
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.units import in_unit, slice_of

SOURCE_TYPE = "note_section"


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlMentions, pool_size=3) as started:
        yield started


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, None, "mention-replace")


async def add_member(baton: Any, org: Any, name: str) -> uuid.UUID:
    member_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name) "
            "VALUES ($1, $2, 'person', 'active', 'member', $3)",
            org.id,
            member_id,
            name,
        )
    return member_id


async def stored(baton: Any, org: Any, source_id: uuid.UUID) -> list[uuid.UUID]:
    async with baton.connect() as connection:
        rows = await connection.fetch(
            "SELECT member_id FROM baton.mentions WHERE org_id = $1 AND source_type = $2 AND source_id = $3 "
            "ORDER BY created_at, id",
            org.id,
            SOURCE_TYPE,
            source_id,
        )
    return [row["member_id"] for row in rows]


async def waits_for_a_lock(baton: Any, running: asyncio.Future[Any]) -> None:
    """Until ``running`` waits for a lock, or has ended."""
    deadline = asyncio.get_running_loop().time() + 60
    async with baton.connect() as observer:
        while not running.done() and asyncio.get_running_loop().time() < deadline:
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND usename = 'baton_app' "
                "AND wait_event_type = 'Lock'"
            ):
                return


async def test_two_saves_of_one_source_at_once_leave_the_mentions_of_the_last_one(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await add_member(baton, organization, "Ben")
    ana = organization.member_id
    source = organization.project_id
    mentions = context.get_bean(SqlMentions)
    first_wrote, first_may_commit = asyncio.Event(), asyncio.Event()

    async def first() -> None:
        await mentions.replace(organization.id, SOURCE_TYPE, source, [MentionTarget(member_id=ana)])
        first_wrote.set()
        await first_may_commit.wait()

    async def second() -> None:
        await mentions.replace(organization.id, SOURCE_TYPE, source, [MentionTarget(member_id=ben)])

    saving = asyncio.ensure_future(in_unit(settings(organization), first, retried=False))
    await first_wrote.wait()
    other = asyncio.ensure_future(in_unit(settings(organization), second, retried=False))
    await waits_for_a_lock(baton, other)
    first_may_commit.set()
    await asyncio.gather(saving, other)

    assert await stored(baton, organization, source) == [ben]
