"""Revision 0074: an import is a versioned record (data-model.md, "imports.version"), so a change of its identity map
checks the version it read.

- An import written without a version is at version 1; a version below 1 is refused.
- The revision adds the column beside the running version: while a transaction of the running version writes an
  import, the revision waits without a queued lock request, so reads of imports go on.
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
)

BEFORE = "0073"
IMPORT = (
    "INSERT INTO baton.imports (org_id, id, source_system, source_ref, dry_run, started_by_member_id, state, "
    "completed_at) VALUES ($1, $2, 'devkit', $3, false, $4, $5, CASE WHEN $5 = 'open' THEN NULL ELSE now() END)"
)


async def an_import(connection: Any, org: Organization, state: str = "open") -> uuid.UUID:
    """An import of a devkit handoff repository; an organization has at most one open import."""
    imported = uuid.uuid4()
    await connection.execute(IMPORT, org.id, imported, f"handoff-{imported.hex[:12]}", org.member_id, state)
    return imported


async def test_an_import_starts_at_version_one_and_never_goes_below_it(baton: BatonDatabase) -> None:
    org = await create_organization(baton)
    async with baton.transaction("baton_app", org.id) as connection:
        imported = await an_import(connection, org)
    async with baton.connect() as connection:
        version = await connection.fetchval("SELECT version FROM baton.imports WHERE id = $1", imported)
    assert version == 1
    with pytest.raises(asyncpg.CheckViolationError):
        async with baton.transaction("baton_app", org.id) as connection:
            await connection.execute(
                "UPDATE baton.imports SET version = 0 WHERE org_id = $1 AND id = $2", org.id, imported
            )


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
    raise AssertionError("revision 0074 never waited for the running version's transaction")


async def read_imports_while_the_revision_waits(database: BatonDatabase) -> tuple[int | None, str, Any, Any]:
    org = await create_organization(database)
    async with database.transaction("baton_app", org.id) as connection:
        await an_import(connection, org, "completed")
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as writer:  # a write of the running version: an import
        await an_import(writer, org)
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0074",
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        async with database.transaction("baton_app", org.id) as reader:
            await reader.execute("SET LOCAL lock_timeout = '2s'")
            imports = await reader.fetchval("SELECT count(*) FROM baton.imports WHERE org_id = $1", org.id)
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
    return revision.returncode, output.decode(errors="replace")[-2000:], version, imports


def test_imports_are_read_while_the_revision_waits_for_a_transaction_that_writes_one(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0074_locks", BEFORE)

    returncode, output, version, imports = database.run(read_imports_while_the_revision_waits(database))

    assert returncode == 0, output
    assert (version, imports) == ("0074", 1)
