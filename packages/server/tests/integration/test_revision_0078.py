"""Revision 0078: a console sign-in's direct session ends with it (data-model.md, "sessions.end_reason").

- A session ends with ``console_replaced`` when a step-up sign-in replaces the console sign-in that opened it, and
  with every end reason it ended with before; a reason nobody names is refused by ``sessions_end_reason_ck``, the one
  check of ``end_reason`` left, valid once the upgrade ends.
- The revision widens the check beside the running version: while a transaction of the running version writes a
  session, the revision waits without a queued lock request, so reads of sessions go on.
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

BEFORE = "0077"
EARLIER = (
    "host_end",
    "cli",
    "admin",
    "stale_timeout",
    "token_revoked",
    "device_lost",
    "member_removed",
    "console_logout",
)
"""The end reasons revision 0006 named."""


async def ended(connection: Any, org: Organization, reason: str) -> uuid.UUID:
    """A session of the organization's person that ended with ``reason``."""
    session = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, source_id, host_kind, "
        "liveness, trust, lease_end, state, ended_at, end_reason) VALUES ($1, $2, $3, $4, $5, $6, $7, 'direct', "
        "'calls', 'console', now(), 'ended', now(), $8)",
        org.id,
        session,
        org.member_id,
        org.agent_id,
        org.device_id,
        org.project_id,
        org.source_id,
        reason,
    )
    return session


async def test_a_session_ends_when_its_console_sign_in_is_replaced_and_with_every_earlier_reason(
    baton: BatonDatabase,
) -> None:
    org = await create_organization(baton)
    async with baton.transaction("baton_app", org.id) as connection:
        sessions = {await ended(connection, org, reason): reason for reason in (*EARLIER, "console_replaced")}
    async with baton.connect() as connection:
        stored = dict(
            await connection.fetch("SELECT id, end_reason FROM baton.sessions WHERE id = ANY($1)", list(sessions))
        )
    assert stored == sessions
    with pytest.raises(asyncpg.CheckViolationError, match="sessions_end_reason_ck"):
        async with baton.transaction("baton_app", org.id) as connection:
            await ended(connection, org, "console_replace")


async def test_the_end_reason_has_one_named_check_and_it_is_valid(baton: BatonDatabase) -> None:
    async with baton.connect() as connection:
        checks = await connection.fetch(
            "SELECT conname, convalidated FROM pg_constraint WHERE conrelid = 'baton.sessions'::regclass "
            "AND contype = 'c' AND pg_get_constraintdef(oid) LIKE '%end_reason%'"
        )
    assert [(row["conname"], row["convalidated"]) for row in checks] == [("sessions_end_reason_ck", True)]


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
    raise AssertionError("revision 0078 never waited for the running version's transaction")


async def read_sessions_while_the_revision_waits(database: BatonDatabase) -> tuple[int | None, str, Any, Any]:
    org = await create_organization(database)
    async with database.transaction("baton_app", org.id) as connection:
        await ended(connection, org, "console_logout")
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as writer:  # a write of the running version: a session
        await ended(writer, org, "host_end")
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0078",
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        async with database.transaction("baton_app", org.id) as reader:
            await reader.execute("SET LOCAL lock_timeout = '2s'")
            sessions = await reader.fetchval("SELECT count(*) FROM baton.sessions WHERE org_id = $1", org.id)
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
    return revision.returncode, output.decode(errors="replace")[-2000:], version, sessions


def test_sessions_are_read_while_the_revision_waits_for_a_transaction_that_writes_one(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0078_locks", BEFORE)

    returncode, output, version, sessions = database.run(read_sessions_while_the_revision_waits(database))

    assert returncode == 0, output
    assert (version, sessions) == ("0078", 1)
