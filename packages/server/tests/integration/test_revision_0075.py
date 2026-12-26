"""Revision 0075: an approval keeps the inputs its approver wrote (data-model.md, "approvals.approver_wrote").

- An approval of a result or a step names the count and the first inputs the approver wrote, or nothing; a later
  version of the approval moves the earlier one to history with what it names, so an as_of read keeps it. Anything
  but a JSON object is refused.
- The revision adds the column to ``approvals`` and its history beside the running version: while a transaction of
  the running version writes an approval, the revision waits without a queued lock request, so reads of approvals go
  on.
"""

from __future__ import annotations

import asyncio
import json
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

BEFORE = "0074"
APPROVAL = (
    "INSERT INTO baton.approvals (org_id, id, target_kind, target_id, verdict, approver_member_id, approver_wrote, "
    "approver_device_label) VALUES ($1, $2, $3, $4, 'approved', $5, $6::jsonb, 'web_console')"
)


async def approve(connection: Any, org: Organization, target_kind: str, wrote: str | None) -> uuid.UUID:
    approval = uuid.uuid4()
    await connection.execute(APPROVAL, org.id, approval, target_kind, uuid.uuid4(), org.member_id, wrote)
    return approval


async def test_an_approval_keeps_what_its_approver_wrote_and_its_history_keeps_it(baton: BatonDatabase) -> None:
    org = await create_organization(baton)
    wrote = {"count": 1, "inputs": [{"result_id": str(uuid.uuid4()), "version": 2}]}
    async with baton.transaction("baton_app", org.id) as connection:
        of_a_step = await approve(connection, org, "step", json.dumps(wrote))
        of_a_plan = await approve(connection, org, "plan", None)
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.approvals SET approver_device_label = NULL WHERE org_id = $1 AND id = $2", org.id, of_a_step
        )
    async with baton.connect() as connection:
        now = dict(
            await connection.fetch(
                "SELECT id, approver_wrote FROM baton.approvals WHERE id = ANY($1)", [of_a_step, of_a_plan]
            )
        )
        history = await connection.fetch("SELECT approver_wrote FROM baton.approvals_history WHERE id = $1", of_a_step)
    assert {approval: json.loads(value) if value else None for approval, value in now.items()} == {
        of_a_step: wrote,
        of_a_plan: None,
    }
    assert [json.loads(row["approver_wrote"]) for row in history] == [wrote]


async def test_what_an_approver_wrote_is_an_object(baton: BatonDatabase) -> None:
    org = await create_organization(baton)
    with pytest.raises(asyncpg.CheckViolationError, match="approvals_approver_wrote_check"):
        async with baton.transaction("baton_app", org.id) as connection:
            await approve(connection, org, "result", "[]")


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
    raise AssertionError("revision 0075 never waited for the running version's transaction")


async def read_approvals_while_the_revision_waits(database: BatonDatabase) -> tuple[int | None, str, Any, Any]:
    org = await create_organization(database)
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as writer:  # a write of the running version: an approval
        await writer.execute(
            "INSERT INTO baton.approvals (org_id, id, target_kind, target_id, verdict, approver_member_id) "
            "VALUES ($1, $2, 'result', $3, 'approved', $4)",
            org.id,
            uuid.uuid4(),
            uuid.uuid4(),
            org.member_id,
        )
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0075",
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        async with database.transaction("baton_app", org.id) as reader:
            await reader.execute("SET LOCAL lock_timeout = '2s'")
            approvals = await reader.fetchval("SELECT count(*) FROM baton.approvals WHERE org_id = $1", org.id)
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
    return revision.returncode, output.decode(errors="replace")[-2000:], version, approvals


def test_approvals_are_read_while_the_revision_waits_for_a_transaction_that_writes_one(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0075_locks", BEFORE)

    returncode, output, version, approvals = database.run(read_approvals_while_the_revision_waits(database))

    assert returncode == 0, output
    assert (version, approvals) == ("0075", 0)
