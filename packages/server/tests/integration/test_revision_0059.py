# ruff: noqa: S608
# The SQL names tables from the test itself, never from input.
"""Revision 0059 (and 0061) on a database at 0058: every history table keyed by the organization gets
``<table>_retention_ix`` on ``(org_id, sys_to_at)``, built concurrently on every monthly partition and valid, and on a
partition made after the upgrade too; and a history retention batch starts where the organization's mark says the
rows past the cutoff begin, so it reads no partition and no position an earlier batch removed, in the same run or the
next one, and still reads a month the mark passed once rows there cross a later cutoff. A batch reads each partition
up to its own end in any session time zone (0061), and a legal hold an admin sets while a batch reads the
organization keeps every row. The plans at the NFR-6 scale are in test_maintenance_nfr6.py; the job's result per
organization is in test_plans_teams_schema.py.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import re
from collections.abc import Callable
from typing import Any

import asyncpg
import pytest

from packages.server.tests.integration.conftest import BatonDatabase, create_organization, migrate
from packages.server.tests.integration.test_retention_sessions import a_batch_waits

BEFORE = "0058"
TABLE = "member_capabilities_history"
RETENTION_INDEXES = """
SELECT parent.relname AS history,
       (SELECT pg_get_indexdef(x.indexrelid) FROM pg_index x
         WHERE x.indexrelid = to_regclass('baton.' || parent.relname || '_retention_ix')) AS definition,
       (SELECT x.indisvalid FROM pg_index x
         WHERE x.indexrelid = to_regclass('baton.' || parent.relname || '_retention_ix')) AS valid,
       ARRAY(SELECT child.relname::text FROM pg_inherits h JOIN pg_class child ON child.oid = h.inhrelid
              WHERE h.inhparent = parent.oid
                AND NOT EXISTS (SELECT 1 FROM pg_inherits ih JOIN pg_index ix ON ix.indexrelid = ih.inhrelid
                                 WHERE ih.inhparent = to_regclass('baton.' || parent.relname || '_retention_ix')
                                   AND ix.indrelid = child.oid AND ix.indisvalid)) AS without
  FROM pg_class parent
 WHERE parent.relnamespace = 'baton'::regnamespace AND parent.relkind = 'p' AND NOT parent.relispartition
   AND parent.relname LIKE '%\\_history'
   AND EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = parent.oid AND a.attname = 'org_id')
 ORDER BY 1
"""
"""Each history table keyed by the organization, its retention index, and the partitions without a valid one."""


@pytest.fixture(scope="module")
def upgraded(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    database = database_factory("baton_revision_0059", BEFORE)
    database.run(create_organization(database))
    migrate(database, "head")  # the function as 0061 replaced it
    return database


async def test_every_history_table_of_an_organization_has_its_retention_index_on_every_partition(
    upgraded: BatonDatabase,
) -> None:
    async with upgraded.connect() as connection:
        rows = await connection.fetch(RETENTION_INDEXES)
        partitions = await connection.fetchval(
            "SELECT count(*) FROM pg_inherits WHERE inhparent = 'baton.claims_history'::regclass"
        )
        month = await connection.fetchval("SELECT (date_trunc('month', now()) + interval '30 months')::date")
        assert partitions is not None
        assert month is not None
        await connection.execute(
            f"CREATE TABLE baton.claims_history_y{month:%Y}m{month:%m} PARTITION OF baton.claims_history "
            f"FOR VALUES FROM ('{month}') TO ('{(month + dt.timedelta(days=32)).replace(day=1)}')"
        )
        after = {row["history"]: row["without"] for row in await connection.fetch(RETENTION_INDEXES)}
        indexed = await connection.fetchval(
            "SELECT count(*) FROM pg_inherits WHERE inhparent = 'baton.claims_history_retention_ix'::regclass"
        )

    assert len(rows) == 61  # every history table but organizations_history, keyed by (id, sys_to_at, …)
    for row in rows:
        assert row["definition"] == (
            f"CREATE INDEX {row['history']}_retention_ix ON ONLY baton.{row['history']} USING btree (org_id, sys_to_at)"
        ), row["history"]
        assert (row["valid"], list(row["without"])) == (True, []), row["history"]
    assert partitions >= 4  # the months the migrations made
    assert (after["claims_history"], indexed) == ([], partitions + 1)  # and the one made after the upgrade


def month_start(months_back: int) -> dt.date:
    today = dt.datetime.now(dt.UTC).date().replace(day=1)
    year, month = divmod(today.year * 12 + today.month - 1 - months_back, 12)
    return dt.date(year, month + 1, 1)


def at(month: dt.date, hours: float) -> dt.datetime:
    return dt.datetime(month.year, month.month, 1, tzinfo=dt.UTC) + dt.timedelta(hours=hours)


def partition(table: str, month: dt.date) -> str:
    return f"{table}_y{month:%Y}m{month:%m}"


async def versions(database: BatonDatabase, org: Any, table: str, ends: list[dt.datetime]) -> None:
    """Ended versions of the organization's rows in ``table`` (member capabilities or team members), one per end,
    written as the history trigger writes them, each month's partition made as the owner, as the daily job made it."""
    async with database.connect() as connection:
        for month in sorted({end.date().replace(day=1) for end in ends}):
            await connection.execute(
                "SET TimeZone TO 'UTC'; "  # midnight UTC, as the daily job's partitions on a UTC server
                f"SET ROLE baton_owner; CREATE TABLE IF NOT EXISTS baton.{partition(table, month)} PARTITION OF "
                f"baton.{table} FOR VALUES FROM ('{month}') TO ('{(month + dt.timedelta(days=32)).replace(day=1)}'); "
                "RESET ROLE"
            )
        key = "capability" if table == "member_capabilities_history" else "team_id"
        await connection.execute(
            f"INSERT INTO baton.{table} (org_id, member_id, {key}, sys_from_txn, sys_from_at, sys_to_txn, sys_to_at) "
            f"SELECT $1, $2, {'gen_random_uuid()::text' if key == 'capability' else 'gen_random_uuid()'}, "
            "gen_random_uuid(), e - interval '1 year', gen_random_uuid(), e FROM unnest($3::timestamptz[]) e",
            org.id,
            org.member_id,
            ends,
        )


async def positions(database: BatonDatabase, org: Any, commits: list[dt.datetime]) -> None:
    async with database.connect() as connection:
        await connection.execute(
            "INSERT INTO baton.journal_transactions (org_id, position, txn_id, committed_at) "
            "SELECT $1, nextval('baton.journal_position_seq'), gen_random_uuid(), c FROM unnest($2::timestamptz[]) c",
            org.id,
            commits,
        )


async def keep(database: BatonDatabase, org: Any, months: int) -> None:
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute("UPDATE baton.organizations SET retention_months = $2 WHERE id = $1", org.id, months)


async def explained_batch(database: BatonDatabase, org: Any, limit: int, time_zone: str = "UTC") -> tuple[int, str]:
    """One batch of the organization's history retention, committed, with the plan of every statement it ran, in a
    session of ``time_zone``."""
    plans: list[str] = []
    async with database.connect() as connection, connection.transaction():
        await connection.execute(f"SET LOCAL TimeZone TO '{time_zone}'")
        await connection.execute("LOAD 'auto_explain'")
        for setting in ("log_min_duration = 0", "log_nested_statements = on", "log_level = notice"):
            await connection.execute(f"SET LOCAL auto_explain.{setting}")
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(org.id))
        connection.add_log_listener(lambda _, message: plans.append(message.message))
        removed = await connection.fetchval("SELECT baton.baton_history_apply_retention($1, $2)", org.id, limit)
    assert removed is not None
    return int(removed), "\n".join(plans)


async def mark_of(database: BatonDatabase, org: Any) -> dict[str, Any]:
    async with database.connect() as connection:
        row = await connection.fetchrow(
            "SELECT partition_name, partition_from, positions_from FROM baton.history_retention_marks "
            "WHERE org_id = $1",
            org.id,
        )
    return dict(row) if row else {}


async def left(database: BatonDatabase, org: Any, table: str) -> list[dt.datetime]:
    async with database.connect() as connection:
        rows = await connection.fetch(
            f"SELECT sys_to_at FROM baton.{table} WHERE org_id = $1 AND sys_to_at < now() - interval '3 months' "
            "ORDER BY sys_to_at",
            org.id,
        )
    return [row["sys_to_at"] for row in rows]


async def test_a_batch_starts_where_the_last_stopped_and_reads_no_partition_it_emptied_in_this_run_or_the_next(
    upgraded: BatonDatabase,
) -> None:
    short, other = await create_organization(upgraded), await create_organization(upgraded)
    await keep(upgraded, short, 3)
    older, newer = month_start(6), month_start(5)
    ends = [at(month, hours) for month in (older, newer) for hours in range(1, 7)]
    commits = [at(month_start(6), 24 * day) for day in range(1, 13)]
    for org in (short, other):  # the other keeps the default 13 months
        await versions(upgraded, org, TABLE, ends)
        await positions(upgraded, org, commits)
    emptied, resumed = partition(TABLE, older), partition(TABLE, newer)

    # four versions and four positions a batch, oldest first: the older month's six, then the newer month's
    first, _ = await explained_batch(upgraded, short, 4)
    after_first = await mark_of(upgraded, short)
    second, _ = await explained_batch(upgraded, short, 4)
    after_second = await mark_of(upgraded, short)
    third, plans = await explained_batch(upgraded, short, 4)
    last, _ = await explained_batch(upgraded, short, 4)
    next_night, next_plans = await explained_batch(upgraded, short, 4)  # a new run: the job keeps nothing

    assert (first, second, third, last, next_night) == (8, 8, 8, 0, 0)
    assert after_first == {"partition_name": emptied, "partition_from": ends[3], "positions_from": commits[3]}
    assert after_second == {"partition_name": resumed, "partition_from": ends[7], "positions_from": commits[7]}
    for batch in (plans, next_plans):  # neither the third batch nor the next run read the month the second emptied
        assert re.search(rf"\b{emptied}\b", batch) is None
        assert re.search(rf"\b{resumed}\b", batch) is not None
    assert (await left(upgraded, short, TABLE), len(await left(upgraded, other, TABLE))) == ([], 12)
    assert await mark_of(upgraded, short) == {
        "partition_name": resumed,
        "partition_from": ends[11],
        "positions_from": commits[11],
    }


async def test_a_month_the_mark_passed_is_read_again_from_the_marks_cutoff_and_an_ended_month_is_skipped(
    upgraded: BatonDatabase,
) -> None:
    """The mark as a batch whose cutoff fell in the middle of a month left it, with a row planted behind it in each
    place the batch must not read: the batch reads the month the mark passed from the mark's cutoff, the partition it
    stopped in from where it stopped, and skips the month that had ended."""
    org = await create_organization(upgraded)
    await keep(upgraded, org, 3)
    ended, month = month_start(7), month_start(6)
    cutoff = at(month, 24 * 15)  # the old cutoff, in the middle of the month
    other_table = "team_members_history"  # read after member_capabilities_history in each month
    behind = {
        partition(TABLE, ended): at(ended, 2),
        partition(TABLE, month): at(month, 24),
        partition(other_table, month): at(month, 24 * 20 - 1),
    }
    crossed = [at(month, 24 * 16), at(month, 24 * 17)]  # past the old cutoff, before today's
    after_stop = [at(month, 24 * 20), at(month, 24 * 21)]
    async with upgraded.transaction("baton_app", org.id) as connection:
        await connection.fetchval("SELECT baton.baton_history_apply_retention($1, 1)", org.id)  # makes the mark
    await versions(upgraded, org, TABLE, [behind[partition(TABLE, ended)], behind[partition(TABLE, month)], *crossed])
    await versions(upgraded, org, other_table, [behind[partition(other_table, month)], *after_stop])
    async with upgraded.connect() as connection:  # the mark as that batch left it
        await connection.execute(
            "UPDATE baton.history_retention_marks SET cutoff_at = $2, partition_name = $3, partition_from = $4 "
            "WHERE org_id = $1",
            org.id,
            cutoff,
            partition(other_table, month),
            after_stop[0],
        )

    removed, plans = await explained_batch(upgraded, org, 100)

    assert re.search(rf"\b{partition(TABLE, ended)}\b", plans) is None  # the month that had ended is skipped
    assert removed == 4  # the two that crossed the old cutoff and the two from where the batch stopped
    assert await left(upgraded, org, TABLE) == [behind[partition(TABLE, ended)], behind[partition(TABLE, month)]]
    assert await left(upgraded, org, other_table) == [behind[partition(other_table, month)]]


async def test_a_batch_in_another_time_zone_reads_a_partition_up_to_its_own_end(upgraded: BatonDatabase) -> None:
    """A partition the daily job made on a UTC server ends at midnight UTC. A batch whose session runs at UTC+9, with
    the mark's cutoff three hours before that midnight, still reads the partition's last hours: revision 0059 took the
    month's end from the name, as midnight in Tokyo, skipped the partition, and never removed those rows."""
    org = await create_organization(upgraded)
    await keep(upgraded, org, 3)
    month, after = month_start(8), month_start(7)
    end = at(after, 0)  # the partition's own end, midnight UTC
    other_table = "team_members_history"  # read after member_capabilities_history in each month
    async with upgraded.transaction("baton_app", org.id) as connection:
        await connection.fetchval("SELECT baton.baton_history_apply_retention($1, 1)", org.id)  # makes the mark
    await versions(upgraded, org, TABLE, [end - dt.timedelta(hours=1)])
    await versions(upgraded, org, other_table, [at(month, 1)])
    async with upgraded.connect() as connection:  # a batch whose cutoff fell in the month's last hours left it so
        await connection.execute(
            "UPDATE baton.history_retention_marks SET cutoff_at = $2, partition_name = $3, partition_from = $4 "
            "WHERE org_id = $1",
            org.id,
            end - dt.timedelta(hours=3),
            partition(other_table, month),
            at(month, 2),
        )

    removed, plans = await explained_batch(upgraded, org, 100, time_zone="Asia/Tokyo")

    assert removed == 1
    assert re.search(rf"\b{partition(TABLE, month)}\b", plans) is not None
    assert await left(upgraded, org, TABLE) == []
    assert await left(upgraded, org, other_table) == [at(month, 1)]  # behind the mark: not read


MOVES_NEW_YORK = """
SELECT n FROM generate_series(3, 12) n
 WHERE (($1::timestamptz AT TIME ZONE 'America/New_York') - make_interval(months => n)) AT TIME ZONE 'America/New_York'
       <> (($1::timestamptz AT TIME ZONE 'UTC') - make_interval(months => n)) AT TIME ZONE 'UTC'
 ORDER BY n LIMIT 1
"""
"""The least retention (3 to 12 months) whose cutoff from ``$1`` differs between New York and UTC: one that crosses a
daylight saving change in New York, so a function that forced UTC keeps another cutoff than a New York caller's."""


@pytest.mark.parametrize("month", range(1, 13))
async def test_a_retention_that_moves_new_yorks_cutoff_exists_in_every_month(
    upgraded: BatonDatabase, month: int
) -> None:
    """The cutoff test below picks its retention with ``MOVES_NEW_YORK`` at the database's ``now()``: on the 15th of
    every month (a fixed clock), and on the 1st and the last day, there is one, so the test catches a forced zone
    whenever it runs."""
    async with upgraded.connect() as connection:
        for day in (dt.datetime(2027, month, 1, 4, tzinfo=dt.UTC), dt.datetime(2027, month, 15, 12, tzinfo=dt.UTC)):
            assert await connection.fetchval(MOVES_NEW_YORK, day) is not None, day
        last = dt.datetime(2027 + month // 12, month % 12 + 1, 1, tzinfo=dt.UTC) - dt.timedelta(hours=1)
        assert await connection.fetchval(MOVES_NEW_YORK, last) is not None, last


@pytest.mark.parametrize("time_zone", ["America/New_York", "Asia/Tokyo", "UTC"])
async def test_the_batchs_cutoff_is_the_callers_now_less_the_retention(upgraded: BatonDatabase, time_zone: str) -> None:
    """Calendar months follow the session's time zone, as in every other retention's cutoff: the cutoff the batch
    keeps in the mark is the caller's ``now()`` less the retention's months in the caller's zone, to the microsecond.
    The retention crosses a daylight saving change in New York, so a function that forced its own zone keeps a cutoff
    an hour away there, in every month of the year."""
    org = await create_organization(upgraded)
    async with upgraded.connect() as connection:
        months = await connection.fetchval(MOVES_NEW_YORK, await connection.fetchval("SELECT now()"))
    assert months is not None
    await keep(upgraded, org, months)
    # a partition before the cutoff to read, so the batch moves the mark
    await versions(upgraded, org, TABLE, [at(month_start(months + 2), 1)])
    async with upgraded.connect() as connection, connection.transaction():
        await connection.execute(f"SET LOCAL TimeZone TO '{time_zone}'")
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(org.id))
        await connection.fetchval("SELECT baton.baton_history_apply_retention($1, 100)", org.id)
        row = await connection.fetchrow(
            "SELECT m.cutoff_at AS kept, now() - make_interval(months => $2) AS expected "
            "FROM baton.history_retention_marks m WHERE m.org_id = $1",
            org.id,
            months,
        )
    assert row is not None
    assert row["kept"] == row["expected"]


async def test_a_legal_hold_an_admin_sets_while_the_batch_reads_the_organization_keeps_the_history(
    upgraded: BatonDatabase,
) -> None:
    """The batch reads the organization ``FOR SHARE``: it waits for the admin's unit that sets the hold, then reads the
    hold and refuses, so no row goes."""
    org = await create_organization(upgraded)
    await keep(upgraded, org, 3)
    month = month_start(6)
    await versions(upgraded, org, TABLE, [at(month, hours) for hours in range(1, 5)])
    before = await left(upgraded, org, TABLE)

    async def batch() -> int:
        async with upgraded.transaction("baton_app", org.id, journaled=False) as connection:
            removed = await connection.fetchval("SELECT baton.baton_history_apply_retention($1, 100)", org.id)
            assert removed is not None
            return int(removed)

    async with upgraded.transaction("baton_app", org.id) as admin:
        await admin.execute("UPDATE baton.organizations SET legal_hold = true WHERE id = $1", org.id)
        running = asyncio.ensure_future(batch())
        await a_batch_waits(upgraded, running)
        waited = not running.done()

    with pytest.raises(asyncpg.ObjectInUseError, match="legal hold"):
        await asyncio.wait_for(running, timeout=60)
    assert waited
    assert len(before) == 4
    assert await left(upgraded, org, TABLE) == before
