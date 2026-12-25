# ruff: noqa: E501
# SQL statements, one per line.
"""The events each device replayed on a UTC day of database time (``replay_counts``, revision 0088), kept in
PostgreSQL 17 with row-level security on, so every replica counts one device's replays to the same 10,000 a day
(contracts/hooks.md, "Replay").

- A device's count starts at zero each UTC day and adds each replay's events; the day is UTC's whatever the time
  zone of the database session; adding no event writes nothing.
- Two replays of one device at once both count: the second waits for the first's row, then adds to it.
- The hourly cleanup forgets the days before yesterday in every organization; a member's erasure takes her devices'
  counts and leaves the others'.
- On 300,000 counts of 50 organizations, each statement reads its rows on the primary key and none reads a large
  table whole.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from pyfly.context import ApplicationContext
from sqlalchemy import text

from baton_server.execution.adapters.persistence.replay_counts import ADD_TO_TODAY, TODAYS_COUNT, SqlReplayCounts
from baton_server.privacy.adapters.persistence.sweep import REPLAY_COUNTS, SqlErasureSweep
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.maintenance import CLEANUPS, MaintenanceJobs, batch_statement
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.conftest import BatonDatabase, Organization
from packages.server.tests.integration.test_maintenance import jobs_slice
from packages.server.tests.integration.units import in_unit, slice_of


@pytest.fixture
async def context(baton: BatonDatabase) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlReplayCounts, SqlErasureSweep, pool_size=4) as started:
        yield started


@pytest.fixture
async def jobs(baton: BatonDatabase, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MaintenanceJobs]:
    monkeypatch.setattr(MaintenanceJobs, "BATCH_SIZE", 2)  # batches of two rows, so the cleanup loops
    async with jobs_slice(baton) as jobs:
        yield jobs


def replay(org: Organization) -> TransactionSettings:
    return TransactionSettings.system(org.id, "replay-counts")


async def another_device(baton: BatonDatabase, org: Organization, member_id: uuid.UUID, name: str) -> uuid.UUID:
    device = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.devices (org_id, id, member_id, kind, name, platform) VALUES ($1, $2, $3, 'local', $4, 'linux')",
            org.id,
            device,
            member_id,
            name,
        )
    return device


async def counts_of(baton: BatonDatabase, org: Organization) -> list[tuple[uuid.UUID, int, int]]:
    """Each count of the organization: its device, how many UTC days before today, and its events."""
    async with baton.connect() as connection:
        rows = await connection.fetch(
            "SELECT device_id, (now() AT TIME ZONE 'UTC')::date - day AS days_ago, events FROM baton.replay_counts "
            "WHERE org_id = $1 ORDER BY device_id, day DESC",
            org.id,
        )
    return [(row["device_id"], row["days_ago"], row["events"]) for row in rows]


async def counted(baton: BatonDatabase, org: Organization, device: uuid.UUID, days_ago: int, events: int) -> None:
    async with baton.transaction("baton_app", org.id, journaled=False) as connection:
        await connection.execute(
            "INSERT INTO baton.replay_counts (org_id, device_id, day, events) "
            "VALUES ($1, $2, (now() AT TIME ZONE 'UTC')::date - $3::int, $4)",
            org.id,
            device,
            days_ago,
            events,
        )


async def test_a_devices_count_starts_at_zero_each_day_and_adds_each_replay(
    baton: BatonDatabase, context: ApplicationContext, organization: Organization
) -> None:
    org = organization
    counts = SqlReplayCounts()
    laptop = await another_device(baton, org, org.member_id, "field laptop")
    await counted(baton, org, org.device_id, 1, 9_000)  # yesterday's replays count to yesterday only

    assert await in_unit(replay(org), lambda: counts.today(org.id, org.device_id), read_only=True) == 0
    assert await in_unit(replay(org), lambda: counts.add(org.id, org.device_id, 120)) == 120
    assert await in_unit(replay(org), lambda: counts.add(org.id, org.device_id, 380)) == 500
    assert await in_unit(replay(org), lambda: counts.today(org.id, org.device_id), read_only=True) == 500
    assert await in_unit(replay(org), lambda: counts.today(org.id, laptop), read_only=True) == 0
    assert await counts_of(baton, org) == sorted([(org.device_id, 0, 500), (org.device_id, 1, 9_000)])


async def test_a_count_is_of_the_utc_day_whatever_the_time_zone_of_the_session(
    baton: BatonDatabase, context: ApplicationContext, organization: Organization
) -> None:
    """14 hours ahead of UTC and 12 behind: at any hour, one of the two zones is on another day than UTC."""
    org = organization
    counts = SqlReplayCounts()
    for zone in ("Etc/GMT-14", "Etc/GMT+12"):
        device = await another_device(baton, org, org.member_id, f"laptop in {zone}")

        async def work(device: uuid.UUID = device, zone: str = zone) -> tuple[int, int, dt.date]:
            async with unit_session() as session:
                await session.execute(text(f"SET LOCAL TIME ZONE '{zone}'"))
                now: dt.datetime = (await session.execute(text("SELECT now()"))).scalar_one()
            added = await counts.add(org.id, device, 7)
            return added, await counts.today(org.id, device), now.astimezone(dt.UTC).date()

        added, today, utc_day = await in_unit(replay(org), work)
        async with baton.connect() as connection:
            day = await connection.fetchval(
                "SELECT day FROM baton.replay_counts WHERE org_id = $1 AND device_id = $2", org.id, device
            )
        assert (added, today, day) == (7, 7, utc_day), zone


async def test_adding_no_event_writes_nothing_and_answers_the_days_count(
    baton: BatonDatabase, context: ApplicationContext, organization: Organization
) -> None:
    org = organization
    counts = SqlReplayCounts()
    assert await in_unit(replay(org), lambda: counts.add(org.id, org.device_id, 0)) == 0
    assert await counts_of(baton, org) == []
    await in_unit(replay(org), lambda: counts.add(org.id, org.device_id, 40))
    assert await in_unit(replay(org), lambda: counts.add(org.id, org.device_id, 0)) == 40
    assert await counts_of(baton, org) == [(org.device_id, 0, 40)]


async def an_upsert_waits(baton: BatonDatabase, deadline: float) -> None:
    """Until a transaction of the runtime role waits for a lock on a statement of the replay counts."""
    loop = asyncio.get_running_loop()
    async with baton.connect() as observer:
        while loop.time() < deadline:
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND usename = 'baton_app' "
                "AND wait_event_type = 'Lock' AND query LIKE '%replay_counts%'"
            ):
                return
    raise AssertionError("the second replay's count never waited for the first's")


async def test_two_replays_of_one_device_at_once_lose_no_count(
    baton: BatonDatabase, context: ApplicationContext, organization: Organization
) -> None:
    """The first replay adds 300 and holds its unit open; the second adds 200 meanwhile, waits for the first's row,
    and adds to it once the first commits: 500, not 200 or 300, and no unit fails."""
    org = organization
    counts = SqlReplayCounts()
    first_added, first_may_commit = asyncio.Event(), asyncio.Event()

    async def first() -> int:
        async def work() -> int:
            total = await counts.add(org.id, org.device_id, 300)
            first_added.set()
            await first_may_commit.wait()
            return total

        return await in_unit(replay(org), work)

    async def second() -> int:
        await asyncio.wait_for(first_added.wait(), timeout=30)
        return await in_unit(replay(org), lambda: counts.add(org.id, org.device_id, 200))

    running = asyncio.gather(first(), second())
    try:
        await asyncio.wait_for(first_added.wait(), timeout=30)
        await an_upsert_waits(baton, asyncio.get_running_loop().time() + 30)
    finally:
        first_may_commit.set()
        answers = await running

    assert answers == [300, 500]
    assert await in_unit(replay(org), lambda: counts.today(org.id, org.device_id), read_only=True) == 500


async def test_the_hourly_cleanup_forgets_the_days_before_yesterday_in_every_organization(
    baton: BatonDatabase, jobs: MaintenanceJobs, organization: Organization, other_organization: Organization
) -> None:
    for org in (organization, other_organization):
        for days_ago in (0, 1, 2, 3, 30):
            await counted(baton, org, org.device_id, days_ago, 100 + days_ago)

    await jobs.remove_expired_rows()

    for org in (organization, other_organization):
        assert await counts_of(baton, org) == [(org.device_id, 0, 100), (org.device_id, 1, 101)]


async def test_a_members_erasure_takes_her_devices_counts_and_keeps_bens(
    baton: BatonDatabase, context: ApplicationContext, organization: Organization
) -> None:
    org = organization
    ben = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name, email) "
            "VALUES ($1, $2, 'person', 'active', 'member', 'Ben', 'ben@example.test')",
            org.id,
            ben,
        )
    her_laptop = await another_device(baton, org, org.member_id, "field laptop")
    bens_laptop = await another_device(baton, org, ben, "bens laptop")
    for device in (org.device_id, her_laptop, bens_laptop):
        for days_ago in (0, 1):
            await counted(baton, org, device, days_ago, 250)

    sweep = context.get_bean(SqlErasureSweep)
    await in_unit(replay(org), lambda: sweep.sweep(org.id, org.member_id, "former member 1"))

    assert await counts_of(baton, org) == [(bens_laptop, 0, 250), (bens_laptop, 1, 250)]


# -- the statements' plans on production-shaped counts -----------------------------------------------------------

A = "md5('replay-org-1')::uuid"
PLAN_DATA = r"""
-- 50 organizations of 500 members with 4 devices each, and every device's counts of today, yesterday and the day
-- before (which the next cleanup removes): 100,000 devices and 300,000 counts
INSERT INTO baton.devices (org_id, id, member_id, kind, name, platform, sys_from_txn, sys_from_at)
SELECT md5('replay-org-' || o)::uuid, md5('replay-device-' || o || '-' || d)::uuid,
       md5('replay-member-' || o || '-' || (d % 500))::uuid, 'local', 'laptop ' || d, 'macos', gen_random_uuid(), now()
  FROM generate_series(1, 50) o, generate_series(1, 2000) d;
INSERT INTO baton.replay_counts (org_id, device_id, day, events)
SELECT md5('replay-org-' || o)::uuid, md5('replay-device-' || o || '-' || d)::uuid,
       (now() AT TIME ZONE 'UTC')::date - k, 1 + (d * 7 + k) % 10000
  FROM generate_series(1, 50) o, generate_series(1, 2000) d, generate_series(0, 2) k;
"""


def walk(node: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = [node]
    for child in node.get("Plans", []):
        nodes.extend(walk(child))
    return nodes


@pytest.fixture(scope="module")
def planned(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    database = database_factory("baton_replay_count_plans")

    async def load() -> None:
        async with database.connect() as connection:
            async with connection.transaction():
                await connection.execute("SET LOCAL session_replication_role = replica")  # no members or organizations
                await connection.execute(PLAN_DATA, timeout=300)
            await connection.execute("VACUUM ANALYZE baton.devices, baton.replay_counts", timeout=300)

    database.run(load())
    return database


async def analyzed(database: BatonDatabase, sql: str, *arguments: Any) -> list[dict[str, Any]]:
    """The plan ``sql`` ran on as ``baton_app`` with organization A set, rolled back."""
    async with database.connect() as connection:
        transaction = connection.transaction()
        await transaction.start()
        try:
            await connection.execute("SET LOCAL ROLE baton_app")
            await connection.execute(f"SELECT set_config('baton.org_id', {A}::text, true)")
            document = await connection.fetchval(f"EXPLAIN (ANALYZE, FORMAT JSON) {sql}", *arguments)
        finally:
            await transaction.rollback()
    return walk(json.loads(str(document))[0]["Plan"])


READS_ON_AN_INDEX = {"Index Scan", "Index Only Scan", "Bitmap Heap Scan", "Bitmap Index Scan"}


def statement_of(name: str) -> str:
    """The statement as the server sends it, its parameters numbered for asyncpg."""
    if name == "read":
        return TODAYS_COUNT.replace(":org_id", "$1::uuid").replace(":device_id", "$2::uuid")
    if name == "add":
        return (
            ADD_TO_TODAY.replace(":org_id", "$1::uuid").replace(":device_id", "$2::uuid").replace(":events", "$3::int")
        )
    if name == "cleanup":
        cleanup = next(cleanup for cleanup in CLEANUPS if cleanup.table == "replay_counts")
        return batch_statement(cleanup).replace(":cutoff", "$1::timestamptz").replace(":batch_size", "$2")
    return REPLAY_COUNTS.replace(":org_id", "$1::uuid").replace(":member_id", "$2::uuid")


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        pytest.param("read", (A, "md5('replay-device-1-77')::uuid"), id="the replay's read of the device's day"),
        pytest.param(
            "add", (A, "md5('replay-device-1-77')::uuid", "500"), id="the replay's upsert of the device's day"
        ),
        pytest.param(
            "cleanup",
            ("now() - interval '1 day'", "5000"),
            id="the hourly cleanup's batch of the days before yesterday",
        ),
        pytest.param("erasure", (A, "md5('replay-member-1-77')::uuid"), id="the erasure's counts of her devices"),
    ],
)
async def test_each_statement_reads_the_counts_on_the_primary_key_and_no_large_table_whole(
    planned: BatonDatabase, name: str, arguments: tuple[str, ...]
) -> None:
    async with planned.connect() as connection:
        values = [await connection.fetchval(f"SELECT {argument}") for argument in arguments]
    nodes = await analyzed(planned, statement_of(name), *values)

    shape = [(node["Node Type"], node.get("Index Name") or node.get("Relation Name")) for node in nodes]
    assert [node for node in nodes if node["Node Type"] == "Seq Scan"] == [], shape
    counts = [
        node
        for node in nodes
        if node.get("Relation Name") == "replay_counts" or str(node.get("Index Name", "")).startswith("replay_counts")
    ]
    # the counts are read by row address or on their key, never otherwise
    assert {node["Node Type"] for node in counts} <= {*READS_ON_AN_INDEX, "Tid Scan", "ModifyTable"}, shape
    assert {node["Index Name"] for node in counts if "Index Name" in node} <= {"replay_counts_pkey"}, shape
    arbiters = [node.get("Conflict Arbiter Indexes") for node in counts if node["Node Type"] == "ModifyTable"]
    assert any("Index Name" in node for node in counts) or arbiters == [["replay_counts_pkey"]], shape
    # each read of the counts takes at most the organization's rows of one day, never all of its days
    reads = [node for node in counts if node["Node Type"] in READS_ON_AN_INDEX]
    assert all(node["Actual Rows"] * max(node["Actual Loops"], 1) <= 2_000 for node in reads), shape
