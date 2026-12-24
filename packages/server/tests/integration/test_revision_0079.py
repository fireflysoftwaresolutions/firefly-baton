# The SQL names tables from the test itself, never from input.
"""Revision 0079: a partition's bounds are read in one place, ``baton_partition_bounds`` (revision 0065).

1. A history partition whose bounds do not read stops the retention with an error that names it and says how to
   attach it, before the retention removes anything; a batch reads only the partitions that begin before the
   organization's cutoff, so its mark never moves to a later month.
2. The daily job's ``baton_journal_ensure_partitions`` skips only the month of a table whose neighbor's bounds do not
   read, with a warning that names the neighbor; every other table gets its months.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import asyncpg
import pytest

from packages.server.tests.integration.conftest import BatonDatabase, create_organization

BROKEN = "member_capabilities_history"
"""The history table whose partition is attached with bounds that do not read."""


def month_ahead(months: int) -> dt.datetime:
    """Midnight UTC of the first day of the month ``months`` after this one."""
    today = dt.datetime.now(dt.UTC)
    year, month = divmod(today.year * 12 + today.month - 1 + months, 12)
    return dt.datetime(year, month + 1, 1, tzinfo=dt.UTC)


def name(table: str, month: dt.datetime) -> str:
    return f"{table}_y{month:%Y}m{month:%m}"


async def exists(connection: Any, table: str) -> bool:
    return bool(await connection.fetchval("SELECT to_regclass($1) IS NOT NULL", f"baton.{table}"))


async def test_a_partition_whose_bounds_do_not_read_stops_the_retention_by_name_with_the_way_out(
    baton: BatonDatabase,
) -> None:
    org = await create_organization(baton)
    async with baton.connect() as connection:
        await connection.execute(
            f"SET ROLE baton_owner; CREATE TABLE baton.{BROKEN}_y2002m01 PARTITION OF baton.{BROKEN} "
            "FOR VALUES FROM (MINVALUE) TO ('2002-02-01'); RESET ROLE"
        )
    try:
        async with baton.connect() as connection, connection.transaction():
            await connection.execute("SET LOCAL ROLE baton_app")
            await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(org.id))
            with pytest.raises(asyncpg.InvalidTableDefinitionError, match=f"{BROKEN}_y2002m01") as stopped:
                await connection.fetchval("SELECT baton.baton_history_apply_retention($1, 100)", org.id)
        assert "FOR VALUES FROM" in str(stopped.value.as_dict().get("hint"))
    finally:
        async with baton.connect() as connection:
            await connection.execute(f"SET ROLE baton_owner; DROP TABLE baton.{BROKEN}_y2002m01; RESET ROLE")


async def test_a_retention_batch_leaves_its_mark_in_a_month_before_the_cutoff(baton: BatonDatabase) -> None:
    org = await create_organization(baton)
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(org.id))
        await connection.fetchval("SELECT baton.baton_history_apply_retention($1, 100)", org.id)
    async with baton.connect() as connection:
        mark = await connection.fetchval(
            "SELECT partition_name FROM baton.history_retention_marks WHERE org_id = $1", org.id
        )
        cutoff = await connection.fetchval(
            "SELECT now() - make_interval(months => retention_months) FROM baton.organizations WHERE id = $1", org.id
        )
    assert isinstance(cutoff, dt.datetime)
    month = None if mark is None else dt.datetime.strptime(mark[-7:], "%Ym%m").replace(tzinfo=dt.UTC)
    assert month is None or month < cutoff, (mark, cutoff)


async def test_a_neighbor_whose_bounds_do_not_read_holds_back_only_its_own_tables_month(baton: BatonDatabase) -> None:
    """Month +14 of one history table was attached by hand up to MAXVALUE, bounds that do not read as one month:
    month +13 of every other table, and the journal's, is cut as always; that table's waits, with a warning."""
    neighbor, before = month_ahead(14), month_ahead(13)
    warnings: list[str] = []
    async with baton.connect() as connection:
        await connection.execute(
            f"SET ROLE baton_owner; CREATE TABLE baton.{name(BROKEN, neighbor)} PARTITION OF baton.{BROKEN} "
            f"FOR VALUES FROM ('{neighbor:%Y-%m-%d}') TO (MAXVALUE); RESET ROLE"
        )
    try:
        async with baton.connect() as connection:
            connection.add_log_listener(lambda _, message: warnings.append(str(message.message)))
            await connection.execute("SET ROLE baton_app")
            await connection.fetchval("SELECT baton.baton_journal_ensure_partitions(13)")
            made = {
                table: await exists(connection, name(table, before))
                for table in ("journal_entries", "work_items_history", BROKEN)
            }
        assert made == {"journal_entries": True, "work_items_history": True, BROKEN: False}
        assert any(name(BROKEN, neighbor) in warning for warning in warnings), warnings
    finally:
        async with baton.connect() as connection:
            await connection.execute(f"SET ROLE baton_owner; DROP TABLE baton.{name(BROKEN, neighbor)}; RESET ROLE")
