# The SQL names tables from the test itself, never from input.
"""Revision 0065 on a database at 0064: the monthly partitions of the journal and of every history table.

1. The daily job's ``baton_journal_ensure_partitions`` cuts a new month at midnight UTC, whatever the time zone of
   the session that calls it.
2. A new month starts where the month before it ends and ends where the month after it starts, when those were cut
   in another time zone, so a change of zone leaves no gap and no overlap.
3. A history partition named for a month whose bounds do not read as one range stops the retention with an error
   that names it, instead of being skipped every night.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from typing import Any

import asyncpg
import pytest

from packages.server.tests.integration.conftest import BatonDatabase, create_organization, migrate

BEFORE = "0064"
TABLE = "member_capabilities_history"

BOUNDS = r"""
SELECT (regexp_match(pg_get_expr(c.relpartbound, c.oid), 'FROM \(''([^'']+)''\) TO \(''([^'']+)''\)'))[1]::timestamptz,
       (regexp_match(pg_get_expr(c.relpartbound, c.oid), 'FROM \(''([^'']+)''\) TO \(''([^'']+)''\)'))[2]::timestamptz
  FROM pg_class c WHERE c.oid = to_regclass($1)
"""
"""A partition's lower and upper bounds, read in the reading session's DateStyle (ISO)."""


@pytest.fixture
def fresh(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    database = database_factory("baton_revision_0065", BEFORE)
    migrate(database, "0065")
    return database


def month_ahead(months: int) -> dt.datetime:
    """Midnight UTC of the first day of the month ``months`` after this one, in UTC."""
    today = dt.datetime.now(dt.UTC)
    year, month = divmod(today.year * 12 + today.month - 1 + months, 12)
    return dt.datetime(year, month + 1, 1, tzinfo=dt.UTC)


def name(table: str, month: dt.datetime) -> str:
    return f"{table}_y{month:%Y}m{month:%m}"


async def bounds(connection: Any, table: str, month: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    found = await connection.fetchrow(BOUNDS, f"baton.{name(table, month)}")
    assert found is not None, name(table, month)
    return found[0], found[1]


async def ensure(database: BatonDatabase, months_ahead: int, time_zone: str) -> None:
    """The daily job's call, as ``baton_app``, in a session of ``time_zone``."""
    async with database.connect() as connection:
        await connection.execute(f"SET TimeZone TO '{time_zone}'")
        await connection.execute("SET ROLE baton_app")
        await connection.fetchval("SELECT baton.baton_journal_ensure_partitions($1)", months_ahead)


@pytest.mark.parametrize("time_zone", ["America/New_York", "Asia/Kathmandu"])
async def test_a_new_month_is_cut_at_midnight_utc_whatever_the_callers_time_zone(
    fresh: BatonDatabase, time_zone: str
) -> None:
    await ensure(fresh, 8, time_zone)

    async with fresh.connect() as connection:
        for table in ("journal_entries", TABLE):
            assert await bounds(connection, table, month_ahead(8)) == (month_ahead(8), month_ahead(9)), table
            assert (await bounds(connection, table, month_ahead(7)))[1] == month_ahead(8), table


async def test_a_new_month_starts_and_ends_where_its_neighbors_cut_in_another_time_zone_do(
    fresh: BatonDatabase,
) -> None:
    """Month +10 was cut by a job in Kathmandu (UTC+05:45): months +9 and +11, cut now, meet its bounds exactly."""
    ten, eleven = month_ahead(10), month_ahead(11)
    async with fresh.connect() as connection:
        await connection.execute(
            "SET TimeZone TO 'Asia/Kathmandu'; SET ROLE baton_owner; "
            + "".join(
                f"CREATE TABLE baton.{name(table, ten)} PARTITION OF baton.{table} "
                f"FOR VALUES FROM ('{ten:%Y-%m-%d}') TO ('{eleven:%Y-%m-%d}'); "
                for table in ("journal_entries", TABLE)
            )
            + "RESET ROLE; RESET TimeZone"
        )
    await ensure(fresh, 11, "UTC")

    async with fresh.connect() as connection:
        for table in ("journal_entries", TABLE):
            lower, upper = await bounds(connection, table, ten)
            assert lower == ten - dt.timedelta(hours=5, minutes=45), table  # Kathmandu's midnight
            assert (await bounds(connection, table, month_ahead(9)))[1] == lower, table
            assert (await bounds(connection, table, eleven))[0] == upper, table


async def test_a_history_partition_whose_bounds_do_not_read_stops_the_retention_by_name(fresh: BatonDatabase) -> None:
    org = await create_organization(fresh)
    async with fresh.connect() as connection:
        await connection.execute(
            f"SET ROLE baton_owner; CREATE TABLE baton.{TABLE}_y2001m01 PARTITION OF baton.{TABLE} "
            "FOR VALUES FROM (MINVALUE) TO ('2001-02-01'); RESET ROLE"
        )
    async with fresh.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(org.id))
        with pytest.raises(asyncpg.InvalidTableDefinitionError, match=f"{TABLE}_y2001m01"):
            await connection.fetchval("SELECT baton.baton_history_apply_retention($1, 100)", org.id)
