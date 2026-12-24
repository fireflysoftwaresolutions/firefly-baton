# The SQL names tables from the test itself, never from input.
"""Revision 0080: the history retention reads the bounds of table partitions only.

A fresh database has 316 index partitions named like months (``activities_history_retention_ix_y2026m12``); only the
parent's name kept them from ``baton_partition_bounds``, which raises on a relation without bounds, whatever order
the planner joins the catalogs in. The test gives an index partition names that pass both name filters, so only the
partition's kind can keep it out.
"""

from __future__ import annotations

import datetime as dt

from packages.server.tests.integration.conftest import BatonDatabase, create_organization

TABLE = "member_capabilities_history"
INDEX = "member_capabilities_ended_history"
"""A partitioned index of ``TABLE`` whose name ends as a history table's does."""


def this_month() -> str:
    today = dt.datetime.now(dt.UTC)
    return f"y{today:%Y}m{today:%m}"


async def test_an_index_partition_named_like_a_history_partition_never_reaches_the_bounds_read(
    baton: BatonDatabase,
) -> None:
    org = await create_organization(baton)
    month = this_month()
    async with baton.connect() as connection:
        await connection.execute(
            f"SET ROLE baton_owner; CREATE INDEX {INDEX} ON ONLY baton.{TABLE} (sys_to_at); "
            f"CREATE INDEX member_capabilities_ended_{month} ON baton.{TABLE}_{month} (sys_to_at); "
            f"ALTER INDEX baton.{INDEX} ATTACH PARTITION baton.member_capabilities_ended_{month}; RESET ROLE"
        )
    try:
        async with baton.connect() as connection, connection.transaction():
            await connection.execute("SET LOCAL ROLE baton_app")
            await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(org.id))
            removed = await connection.fetchval("SELECT baton.baton_history_apply_retention($1, 100)", org.id)
        assert removed == 0
    finally:
        async with baton.connect() as connection:
            await connection.execute(f"SET ROLE baton_owner; DROP INDEX baton.{INDEX}; RESET ROLE")
