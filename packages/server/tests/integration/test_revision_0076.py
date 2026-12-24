"""Revision 0076: a session hears of others' claims on its place (data-model.md, "session_notices.kind").

- ``session_notices`` takes a ``claim_overlap`` notice and every kind the domain names, and still refuses a kind
  the domain does not name; the check is valid once the upgrade ends.
- The revision widens the check beside the running version: while a transaction of the running version writes a
  notice, the revision waits without a queued lock request, so reads of notices go on.
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
import uuid
from collections.abc import Callable
from typing import Any

import asyncpg
import pytest

from baton_server.execution.domain.work import NOTICE_KINDS
from packages.server.tests.integration.conftest import (
    SERVER_PACKAGE,
    BatonDatabase,
    Organization,
    create_organization,
)

BEFORE = "0075"
QUOTED = re.compile(r"'([a-z_]+)'")
NOTICE = (
    "INSERT INTO baton.session_notices (org_id, id, session_id, kind, payload) "
    "VALUES ($1, gen_random_uuid(), $2, $3, '{}'::jsonb)"
)


async def a_session(connection: Any, org: Organization) -> uuid.UUID:
    session = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, source_id, host_kind, "
        "liveness, trust, lease_end) VALUES ($1, $2, $3, $4, $5, $6, $7, 'claude-code', 'heartbeat', 'device_hook', "
        "now() + interval '1 hour')",
        org.id,
        session,
        org.member_id,
        org.agent_id,
        org.device_id,
        org.project_id,
        org.source_id,
    )
    return session


async def test_a_session_takes_a_claim_overlap_notice_and_every_kind_the_domain_names(baton: BatonDatabase) -> None:
    org = await create_organization(baton)
    kinds = sorted({*NOTICE_KINDS, "claim_overlap"})
    async with baton.transaction("baton_app", org.id) as connection:
        session = await a_session(connection, org)
        for kind in kinds:
            await connection.execute(NOTICE, org.id, session, kind)
        stored = await connection.fetch(
            "SELECT kind FROM baton.session_notices WHERE org_id = $1 AND session_id = $2", org.id, session
        )
    assert sorted(row["kind"] for row in stored) == kinds
    with pytest.raises(asyncpg.CheckViolationError, match="session_notices_kind_check"):
        async with baton.transaction("baton_app", org.id) as connection:
            await connection.execute(NOTICE, org.id, session, "claim_overlaps")


async def test_the_kind_check_lists_the_domain_kinds_and_claim_overlap_and_is_valid(baton: BatonDatabase) -> None:
    async with baton.connect() as connection:
        check = await connection.fetchrow(
            "SELECT pg_get_constraintdef(c.oid) AS definition, c.convalidated FROM pg_constraint c "
            "WHERE c.conrelid = 'baton.session_notices'::regclass AND c.conname = 'session_notices_kind_check'"
        )
    assert check is not None
    assert set(QUOTED.findall(check["definition"])) == {*NOTICE_KINDS, "claim_overlap"}
    assert check["convalidated"]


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
    raise AssertionError("revision 0076 never waited for the running version's transaction")


async def read_notices_while_the_revision_waits(database: BatonDatabase) -> tuple[int | None, str, Any, Any]:
    org = await create_organization(database)
    async with database.transaction("baton_app", org.id) as connection:
        session = await a_session(connection, org)
        await connection.execute(NOTICE, org.id, session, "claim_lost")
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as writer:  # a write of the running version: a notice
        await writer.execute(NOTICE, org.id, session, "lease_warning")
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0076",
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        async with database.transaction("baton_app", org.id) as reader:
            await reader.execute("SET LOCAL lock_timeout = '2s'")
            notices = await reader.fetchval("SELECT count(*) FROM baton.session_notices WHERE org_id = $1", org.id)
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
    return revision.returncode, output.decode(errors="replace")[-2000:], version, notices


def test_notices_are_read_while_the_revision_waits_for_a_transaction_that_writes_one(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0076_locks", BEFORE)

    returncode, output, version, notices = database.run(read_notices_while_the_revision_waits(database))

    assert returncode == 0, output
    assert (version, notices) == ("0076", 1)
