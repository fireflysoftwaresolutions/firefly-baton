"""Revision 0084: a run step keeps its first close (``run_steps.first_closed_at``, C-SN-07, ADR 0058).

- A reopen clears a step's close and keeps its first close; the version the reopen ends goes to history with it, so
  an as_of read of the step keeps the first close it had then.
- The revision adds the column to ``run_steps`` and its history beside the running version: while a transaction of
  the running version writes a run step, the revision waits without a queued lock request, so reads of run steps go
  on; it rewrites no row, so a step closed before it keeps only its ``closed_at``, which the reads take as its first
  close.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import sys
import uuid
from collections.abc import Callable
from typing import Any

from packages.server.tests.integration.conftest import (
    SERVER_PACKAGE,
    BatonDatabase,
    Organization,
    create_organization,
)
from packages.server.tests.integration.test_revision_0072 import a_run

BEFORE = "0083"
CLOSED = dt.datetime(2026, 12, 30, 16, tzinfo=dt.UTC)
EVIDENCE = '{"glyph": "✓", "text_id": null, "result_ids": []}'
CLOSE = "UPDATE baton.run_steps SET state = 'done', evidence = $4::jsonb, closed_at = $3 WHERE org_id = $1 AND id = $2"
"""A close as a server before revision 0084 wrote it."""
CLOSE_KEPT = (
    "UPDATE baton.run_steps SET state = 'done', evidence = $4::jsonb, closed_at = $3, first_closed_at = $3 "
    "WHERE org_id = $1 AND id = $2"
)


async def a_closed_step(database: BatonDatabase, org: Organization, *, first_close: bool) -> uuid.UUID:
    """A step of a running run closed done on December 30, with its first close kept when ``first_close``."""
    run, step = await a_run(database, org), uuid.uuid4()
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.run_steps (org_id, id, run_id, number, name, state) "
            "VALUES ($1, $2, $3, 1, 'Collect the regional programmes', 'running')",
            org.id,
            step,
            run,
        )
        await connection.execute(
            CLOSE_KEPT if first_close else CLOSE,
            org.id,
            step,
            CLOSED,
            EVIDENCE,
        )
    return step


async def test_a_reopened_step_keeps_its_first_close_and_its_history_the_closed_version(
    baton: BatonDatabase,
) -> None:
    org = await create_organization(baton)
    step = await a_closed_step(baton, org, first_close=True)
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.run_steps SET state = 'running', evidence = NULL, closed_at = NULL "
            "WHERE org_id = $1 AND id = $2",
            org.id,
            step,
        )
    async with baton.connect() as connection:
        now = await connection.fetchrow("SELECT closed_at, first_closed_at FROM baton.run_steps WHERE id = $1", step)
        closed_version = await connection.fetchrow(
            "SELECT closed_at, first_closed_at FROM baton.run_steps_history WHERE id = $1 AND state = 'done'", step
        )
    assert now is not None
    assert closed_version is not None
    assert (now["closed_at"], now["first_closed_at"]) == (None, CLOSED)
    assert (closed_version["closed_at"], closed_version["first_closed_at"]) == (CLOSED, CLOSED)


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
    raise AssertionError("revision 0084 never waited for the running version's transaction")


async def read_steps_while_the_revision_waits(database: BatonDatabase) -> tuple[Any, ...]:
    org = await create_organization(database)
    step = await a_closed_step(database, org, first_close=False)
    files = (  # the table's file and each history partition's (the partitioned history itself has none)
        "SELECT array_agg(pg_relation_filenode(oid) ORDER BY oid) FROM pg_class "
        "WHERE oid = 'baton.run_steps'::regclass "
        "OR oid IN (SELECT inhrelid FROM pg_inherits WHERE inhparent = 'baton.run_steps_history'::regclass)"
    )
    async with database.connect() as connection:
        before = await connection.fetchval(files)
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as writer:  # a write of the running version: a run step
        await writer.execute(
            "UPDATE baton.run_steps SET needs_recheck = true WHERE org_id = $1 AND id = $2", org.id, step
        )
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0084",
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        async with database.transaction("baton_app", org.id) as reader:
            await reader.execute("SET LOCAL lock_timeout = '2s'")
            steps = await reader.fetchval("SELECT count(*) FROM baton.run_steps WHERE org_id = $1", org.id)
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
        kept = await connection.fetchrow(
            "SELECT closed_at, first_closed_at FROM baton.run_steps WHERE org_id = $1 AND id = $2", org.id, step
        )
        rewritten = await connection.fetchval(files) != before  # a rewrite gives a table a new file
    assert kept is not None
    return (
        revision.returncode,
        output.decode(errors="replace")[-2000:],
        version,
        steps,
        (kept["closed_at"], kept["first_closed_at"]),
        rewritten,
    )


def test_run_steps_are_read_while_the_revision_waits_and_no_closed_step_is_rewritten(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0084_locks", BEFORE)

    returncode, output, version, steps, kept, rewritten = database.run(read_steps_while_the_revision_waits(database))

    assert returncode == 0, output
    assert (version, steps, kept, rewritten) == ("0084", 1, (CLOSED, None), False)
