"""Revision 0088 on a database at 0087 that holds an organization's 2,000 devices: ``replay_counts``, the events each
device replayed on a UTC day of database time, so every replica counts one device's replays to the same 10,000 a day
(contracts/hooks.md, "Replay").

- A count names a device of its organization and at least one event; the runtime role reads, adds, raises and removes
  counts, the read-only role only reads them; the devices stay as they were.
- The table's foreign key to ``devices`` needs a lock that device writes hold: while a transaction of the running
  version writes a device, the revision waits without a queued lock request, so the other devices are written
  meanwhile.

The counts port and its reads are in test_replay_counts.py.
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from collections.abc import Callable
from typing import Any

import asyncpg
import pytest

from packages.server.tests.integration.conftest import (
    SERVER_PACKAGE,
    BatonDatabase,
    Organization,
    create_organization,
    migrate,
)

BEFORE = "0087"
DEVICES = r"""
INSERT INTO baton.devices (org_id, id, member_id, kind, name, platform, last_seen_at)
SELECT current_setting('baton.org_id')::uuid, gen_random_uuid(), $1, 'local', 'field laptop ' || g, 'macos',
       now() - make_interval(mins => g)
  FROM generate_series(1, 1999) g
"""
DEVICE_ROWS = "SELECT count(*) AS n, max(last_seen_at) AS last_seen, sum(version) AS versions FROM baton.devices"

type Upgraded = tuple[BatonDatabase, Organization, Organization, tuple[Any, ...]]


async def device_rows(database: BatonDatabase) -> tuple[Any, ...]:
    async with database.connect() as connection:
        row = await connection.fetchrow(DEVICE_ROWS)
    assert row is not None
    return tuple(row)


@pytest.fixture(scope="module")
def upgraded(database_factory: Callable[..., BatonDatabase]) -> Upgraded:
    """The database at 0088, two organizations, and their devices as they were at 0087."""
    database = database_factory("baton_revision_0088", BEFORE)

    async def seed() -> tuple[Organization, Organization, tuple[Any, ...]]:
        org, other = await create_organization(database), await create_organization(database)
        async with database.transaction("baton_app", org.id) as connection:
            await connection.execute(DEVICES, org.member_id, timeout=120)
        return org, other, await device_rows(database)

    org, other, before = database.run(seed())
    migrate(database, "0088")
    return database, org, other, before


async def test_a_count_names_a_device_of_its_organization_and_at_least_one_event(upgraded: Upgraded) -> None:
    database, org, other, _ = upgraded
    add = "INSERT INTO baton.replay_counts (org_id, device_id, day, events) VALUES ($1, $2, current_date, $3)"
    async with database.transaction("baton_app", org.id, journaled=False) as connection:
        await connection.execute(add, org.id, org.device_id, 500)
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with connection.transaction():
                await connection.execute(add, org.id, other.device_id, 500)  # the other organization's device
        with pytest.raises(asyncpg.CheckViolationError):
            async with connection.transaction():
                await connection.execute(
                    "INSERT INTO baton.replay_counts (org_id, device_id, day, events) "
                    "VALUES ($1, $2, current_date - 1, 0)",
                    org.id,
                    org.device_id,
                )
        stored = await connection.fetch("SELECT device_id, events FROM baton.replay_counts WHERE org_id = $1", org.id)
    assert [tuple(row) for row in stored] == [(org.device_id, 500)]


async def test_the_runtime_role_keeps_the_counts_and_the_read_only_role_reads_them(upgraded: Upgraded) -> None:
    database, *_ = upgraded
    async with database.connect() as connection:
        granted = await connection.fetch(
            "SELECT grantee, string_agg(privilege_type, ', ' ORDER BY privilege_type) AS privileges "
            "FROM information_schema.role_table_grants WHERE table_schema = 'baton' AND table_name = 'replay_counts' "
            "AND grantee IN ('baton_app', 'baton_readonly') GROUP BY grantee ORDER BY grantee"
        )
    assert [tuple(row) for row in granted] == [
        ("baton_app", "DELETE, INSERT, SELECT, UPDATE"),
        ("baton_readonly", "SELECT"),
    ]


async def test_the_devices_stay_as_they_were(upgraded: Upgraded) -> None:
    database, _, _, before = upgraded
    assert before[0] == 2001  # the organization's 2,000 devices and the other organization's one
    assert await device_rows(database) == before


async def revision_waits(database: BatonDatabase, deadline: float) -> None:
    """Until the revision's transaction is waiting, for a lock or between its attempts at it."""
    loop = asyncio.get_running_loop()
    async with database.connect() as observer:
        while loop.time() < deadline:
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND usename = 'baton_owner' "
                "AND state = 'active' AND wait_event_type IN ('Lock', 'Timeout')"
            ):
                return
    raise AssertionError("revision 0088 never waited for the running version's transaction")


async def write_devices_while_the_revision_waits(database: BatonDatabase) -> tuple[int | None, str, Any, Any]:
    """A transaction of the running version writes a device and holds it while the revision runs; another writes
    another device with a lock timeout of 2 seconds, which a lock request queued ahead of it would run out."""
    org = await create_organization(database)
    laptop = uuid.uuid4()
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.devices (org_id, id, member_id, kind, name, platform) "
            "VALUES ($1, $2, $3, 'local', 'field laptop', 'macos')",
            org.id,
            laptop,
            org.member_id,
        )
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as writer:
        await writer.execute(
            "UPDATE baton.devices SET last_seen_at = now() WHERE org_id = $1 AND id = $2", org.id, org.device_id
        )
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0088",
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        async with database.transaction("baton_app", org.id) as other:
            await other.execute("SET LOCAL lock_timeout = '2s'")
            await other.execute(
                "UPDATE baton.devices SET last_seen_at = now() WHERE org_id = $1 AND id = $2", org.id, laptop
            )
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
        seen = await connection.fetchval(
            "SELECT last_seen_at IS NOT NULL FROM baton.devices WHERE org_id = $1 AND id = $2", org.id, laptop
        )
    return revision.returncode, output.decode(errors="replace")[-2000:], version, seen


def test_devices_are_written_while_the_revision_waits_for_a_transaction_that_writes_one(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0088_locks", BEFORE)

    returncode, output, version, seen = database.run(write_devices_while_the_revision_waits(database))

    assert returncode == 0, output
    assert (version, seen) == ("0088", True)
