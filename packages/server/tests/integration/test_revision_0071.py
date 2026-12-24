"""Revision 0071 beside the running version: a run's session becomes optional while the server keeps writing runs.

Dropping ``NOT NULL`` takes ``progress_runs`` in ``ACCESS EXCLUSIVE`` mode for a catalog change. A transaction of the
running version that holds a run row makes the revision wait; the revision must wait without queueing a lock request
(``NOWAIT``, retried), or every later read and write of runs would wait behind it until that transaction ends. Here
a reader of runs answers while the revision waits, and the revision completes once the transaction commits.
"""

from __future__ import annotations

import asyncio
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

BEFORE = "0070"
SALT, COMMITMENT = b"s" * 16, b"c" * 32


async def a_run(database: BatonDatabase, org: Organization) -> uuid.UUID:
    """A running run of a live session, as the server writes one."""
    session, goal, run = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, host_kind, liveness, "
            "trust, state, lease_end) VALUES ($1, $2, $3, $4, $5, $6, 'claude-code', 'heartbeat', 'device_hook', "
            "'active', now() + interval '10 minutes')",
            org.id,
            session,
            org.member_id,
            org.agent_id,
            org.device_id,
            org.project_id,
        )
        await connection.execute(
            "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
            "VALUES ($1, $2, 'goal', $3, 'Survey the installers', $4, $5)",
            org.id,
            goal,
            org.member_id,
            SALT,
            COMMITMENT,
        )
        await connection.execute(
            "INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            org.id,
            run,
            session,
            org.member_id,
            org.project_id,
            goal,
        )
    return run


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
    raise AssertionError("revision 0071 never waited for the running version's transaction")


async def read_runs_while_the_revision_waits(database: BatonDatabase) -> tuple[int | None, str, Any, int]:
    org = await create_organization(database)
    run = await a_run(database, org)
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as holder:
        await holder.execute(
            "UPDATE baton.progress_runs SET version = version + 1 WHERE org_id = $1 AND id = $2", org.id, run
        )
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0071",
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        async with database.transaction("baton_app", org.id) as reader:
            await reader.execute("SET LOCAL lock_timeout = '2s'")
            runs = await reader.fetchval("SELECT count(*) FROM baton.progress_runs WHERE org_id = $1", org.id)
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
    assert runs is not None
    return revision.returncode, output.decode(errors="replace")[-2000:], version, int(runs)


def test_runs_are_read_while_the_revision_waits_for_a_transaction_that_holds_a_run(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0071_locks", BEFORE)

    returncode, output, version, runs = database.run(read_runs_while_the_revision_waits(database))

    assert returncode == 0, output
    assert (version, runs) == ("0071", 1)
