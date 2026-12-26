"""Revision 0072: a run step names the part of the work it works on (D761, data-model.md, "run_steps").

- A step of a many-instance playbook step names its part (``part_text_id``, a text of its organization); one instance
  names none. A later version moves the earlier one to history with its part, so an as_of read keeps it.
- The revision adds the column to ``run_steps`` and its history beside the running version: while a transaction of
  the running version writes a run step, or a text (which the new foreign key locks), the revision waits without a
  queued lock request and without holding the run steps, so reads of run steps go on.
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

BEFORE = "0071"
SALT, COMMITMENT = b"s" * 16, b"c" * 32


async def text(connection: Any, org: Organization, body: str) -> uuid.UUID:
    text_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
        "VALUES ($1, $2, 'note', $3, $4, $5, $6)",
        org.id,
        text_id,
        org.member_id,
        body,
        SALT,
        COMMITMENT,
    )
    return text_id


async def a_run(database: BatonDatabase, org: Organization) -> uuid.UUID:
    """A running run of a live session, as the server writes one."""
    session, run = uuid.uuid4(), uuid.uuid4()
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
        goal = await text(connection, org, "Review the installers' survey")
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


STEP = (
    "INSERT INTO baton.run_steps (org_id, id, run_id, number, name, state, part_text_id) "
    "VALUES ($1, $2, $3, $4, 'Review a chapter', 'pending', $5)"
)


async def test_a_step_names_the_part_it_works_on_and_its_history_keeps_it(baton: BatonDatabase) -> None:
    org = await create_organization(baton)
    run = await a_run(baton, org)
    step, single = uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        part = await text(connection, org, "Chapter 4: the installers' survey")
        await connection.execute(STEP, org.id, step, run, 1, part)
        await connection.execute(STEP, org.id, single, run, 2, None)
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.run_steps SET state = 'running' WHERE org_id = $1 AND id = $2", org.id, step
        )
    async with baton.connect() as connection:
        parts = dict(
            await connection.fetch("SELECT id, part_text_id FROM baton.run_steps WHERE id = ANY($1)", [step, single])
        )
        history = await connection.fetchval(
            "SELECT part_text_id FROM baton.run_steps_history WHERE id = $1 AND state = 'pending'", step
        )
    assert parts == {step: part, single: None}
    assert history == part


async def test_a_part_is_a_text_of_the_steps_organization(baton: BatonDatabase) -> None:
    org, other = await create_organization(baton), await create_organization(baton)
    run = await a_run(baton, org)
    async with baton.transaction("baton_app", other.id) as connection:
        theirs = await text(connection, other, "Another organization's chapter")
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        async with baton.transaction("baton_app", org.id) as connection:
            await connection.execute(STEP, org.id, uuid.uuid4(), run, 1, theirs)


async def revision_waits(database: BatonDatabase, deadline: float) -> None:
    """Until the revision's transaction is waiting, for a lock or between its attempts at the locks."""
    loop = asyncio.get_running_loop()
    async with database.connect() as observer:
        while loop.time() < deadline:
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND usename = 'baton_owner' "
                "AND state = 'active' AND wait_event_type IN ('Lock', 'Timeout')"
            ):
                return
    raise AssertionError("revision 0072 never waited for the running version's transaction")


FIRST_WRITES = ("a run step", "a text")
"""What the running version's transaction writes before the revision starts: a run step holds ``run_steps``, which
the revision locks first; a text holds ``texts``, which it locks after, so it must let go of the run steps to wait."""


async def read_steps_while_the_revision_waits(
    database: BatonDatabase, first_write: str
) -> tuple[int | None, str, Any, int]:
    org = await create_organization(database)
    run = await a_run(database, org)
    step = uuid.uuid4()
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.run_steps (org_id, id, run_id, number, name, state) "
            "VALUES ($1, $2, $3, 1, 'Review a chapter', 'pending')",
            org.id,
            step,
            run,
        )
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as writer:  # a write of the running version
        if first_write == "a run step":
            await writer.execute(
                "UPDATE baton.run_steps SET state = 'running' WHERE org_id = $1 AND id = $2", org.id, step
            )
        else:
            await text(writer, org, "A reviewer's note")
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0072",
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
    assert steps is not None
    return revision.returncode, output.decode(errors="replace")[-2000:], version, int(steps)


@pytest.mark.parametrize("first_write", FIRST_WRITES)
def test_run_steps_are_read_while_the_revision_waits_for_a_transaction_of_the_running_version(
    database_factory: Callable[..., BatonDatabase], first_write: str
) -> None:
    database = database_factory("baton_revision_0072_locks", BEFORE)

    returncode, output, version, steps = database.run(read_steps_while_the_revision_waits(database, first_write))

    assert returncode == 0, output
    assert (version, steps) == ("0072", 1)
