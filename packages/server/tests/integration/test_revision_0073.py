"""Revision 0073: a decision says by when it is needed (data-model.md, "a decision's deadline").

- A decision names its deadline (``due_at``) or none; a later version moves the earlier one to history with its
  deadline, so an as_of read keeps it.
- The revision adds the column to ``decisions`` and its history beside the running version: while a transaction of
  the running version writes a decision, the revision waits without a queued lock request, so reads of decisions go
  on.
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

BEFORE = "0072"
SALT, COMMITMENT = b"s" * 16, b"c" * 32
OPTIONS = '[{"letter": "A", "text": "The north"}, {"letter": "B", "text": "The coast"}]'


async def question(connection: Any, org: Organization) -> uuid.UUID:
    text_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
        "VALUES ($1, $2, 'question', $3, 'Which region comes first?', $4, $5)",
        org.id,
        text_id,
        org.member_id,
        SALT,
        COMMITMENT,
    )
    return text_id


async def test_a_decision_keeps_its_deadline_and_its_history_keeps_it(baton: BatonDatabase) -> None:
    org = await create_organization(baton)
    due, open_ended = uuid.uuid4(), uuid.uuid4()
    deadline = dt.datetime(2026, 12, 31, 17, 0, tzinfo=dt.UTC)
    async with baton.transaction("baton_app", org.id) as connection:
        for decision, due_at in ((due, deadline), (open_ended, None)):
            await connection.execute(
                "INSERT INTO baton.decisions (org_id, id, project_id, question_text_id, options, recommended, mode, "
                "due_at) VALUES ($1, $2, $3, $4, $5::jsonb, 'A', 'auto', $6)",
                org.id,
                decision,
                org.project_id,
                await question(connection, org),
                OPTIONS,
                due_at,
            )
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.decisions SET state = 'taken', chosen = 'A', version = 2 WHERE org_id = $1 AND id = $2",
            org.id,
            due,
        )
    async with baton.connect() as connection:
        deadlines = dict(
            await connection.fetch("SELECT id, due_at FROM baton.decisions WHERE id = ANY($1)", [due, open_ended])
        )
        history = await connection.fetchval("SELECT due_at FROM baton.decisions_history WHERE id = $1", due)
    assert deadlines == {due: deadline, open_ended: None}
    assert history == deadline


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
    raise AssertionError("revision 0073 never waited for the running version's transaction")


async def read_decisions_while_the_revision_waits(database: BatonDatabase) -> tuple[int | None, str, Any, int]:
    org = await create_organization(database)
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as writer:  # a write of the running version: a decision
        await writer.execute(
            "INSERT INTO baton.decisions (org_id, id, project_id, question_text_id, options, recommended, mode) "
            "VALUES ($1, $2, $3, $4, $5::jsonb, 'A', 'auto')",
            org.id,
            uuid.uuid4(),
            org.project_id,
            await question(writer, org),
            OPTIONS,
        )
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0073",
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        async with database.transaction("baton_app", org.id) as reader:
            await reader.execute("SET LOCAL lock_timeout = '2s'")
            decisions = await reader.fetchval("SELECT count(*) FROM baton.decisions WHERE org_id = $1", org.id)
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
    return revision.returncode, output.decode(errors="replace")[-2000:], version, int(decisions)


def test_decisions_are_read_while_the_revision_waits_for_a_transaction_that_writes_one(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0073_locks", BEFORE)

    returncode, output, version, decisions = database.run(read_decisions_while_the_revision_waits(database))

    assert returncode == 0, output
    assert (version, decisions) == ("0073", 0)
