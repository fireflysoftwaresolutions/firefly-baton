"""Revision 0049 on a database that holds outage replays (D367): ``client_events.replayed`` is added as ``boolean NOT
NULL DEFAULT false`` without rewriting the table, so every event already received reads false and so does every
event written without the column."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from packages.server.tests.integration.conftest import BatonDatabase, create_organization, migrate

BEFORE = "0048"


async def started(database: BatonDatabase, org: Any, session: uuid.UUID) -> None:
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id) "
            "VALUES ($1, $2, $3, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes', $4)",
            org.id,
            session,
            org.agent_id,
            org.member_id,
        )


async def received(database: BatonDatabase, org: Any, session: uuid.UUID, *sequence: int) -> None:
    async with database.transaction("baton_app", org.id) as connection:
        for client_seq in sequence:
            await connection.execute(
                "INSERT INTO baton.client_events (org_id, session_id, client_seq, kind) VALUES ($1, $2, $3, 'edit')",
                org.id,
                session,
                client_seq,
            )


async def filenode(database: BatonDatabase) -> int:
    async with database.connect() as connection:
        found = await connection.fetchval("SELECT pg_relation_filenode('baton.client_events')")
    assert found is not None
    return int(found)


def test_0049_adds_replayed_as_false_to_every_event_without_rewriting_the_table(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_client_events_replayed", BEFORE)
    session = uuid.uuid4()

    async def before() -> tuple[Any, int]:
        org = await create_organization(database)
        await started(database, org, session)
        await received(database, org, session, 1, 2, 3)
        return org, await filenode(database)

    org, stored_in = database.run(before())
    migrate(database, "0049")

    async def after() -> tuple[Any, list[tuple[int, bool]], int]:
        await received(database, org, session, 4)
        async with database.connect() as connection:
            column = await connection.fetchrow(
                "SELECT data_type, is_nullable, column_default FROM information_schema.columns "
                "WHERE table_schema = 'baton' AND table_name = 'client_events' AND column_name = 'replayed'"
            )
            rows = await connection.fetch(
                "SELECT client_seq, replayed FROM baton.client_events WHERE org_id = $1 AND session_id = $2 "
                "ORDER BY client_seq",
                org.id,
                session,
            )
        return column, [(int(row["client_seq"]), row["replayed"]) for row in rows], await filenode(database)

    column, rows, stored_after = database.run(after())

    assert tuple(column) == ("boolean", "NO", "false")
    assert rows == [(1, False), (2, False), (3, False), (4, False)]
    assert stored_after == stored_in  # the catalog changed, the table's file did not: no rewrite
