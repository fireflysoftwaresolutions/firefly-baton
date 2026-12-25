"""Revision 0085: the queue of the commits pushes name (``pushed_commits``, contracts/hooks.md "Pushed commits").

The revision adds the table beside the running version. Its foreign keys need ``projects`` and ``sources`` in
``SHARE ROW EXCLUSIVE`` mode: while a transaction of the running version writes a project, the revision waits without
a queued lock request, so other writes of projects go on meanwhile and none waits behind it.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Callable
from typing import Any

from packages.server.tests.integration.conftest import SERVER_PACKAGE, BatonDatabase, create_organization
from packages.server.tests.integration.test_revision_0084 import revision_waits

BEFORE = "0084"


async def write_projects_while_the_revision_waits(database: BatonDatabase) -> tuple[Any, ...]:
    org = await create_organization(database)
    other = await create_organization(database)
    rename = "UPDATE baton.projects SET name = $3 WHERE org_id = $1 AND id = $2"
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as writer:  # a write of the running version: a project
        await writer.execute(rename, org.id, org.project_id, "Pricing survey")
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0085",
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        async with database.transaction("baton_app", other.id) as second:
            await second.execute("SET LOCAL lock_timeout = '2s'")
            renamed = await second.execute(rename, other.id, other.project_id, "Market sizing")
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
        queue = await connection.fetchval("SELECT to_regclass('baton.pushed_commits') IS NOT NULL")
    return revision.returncode, output.decode(errors="replace")[-2000:], version, renamed, queue


def test_projects_are_written_while_the_revision_waits_and_the_queue_follows(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0085_locks", BEFORE)

    returncode, output, version, renamed, queue = database.run(write_projects_while_the_revision_waits(database))

    assert returncode == 0, output
    assert (version, renamed, queue) == ("0085", "UPDATE 1", True)
