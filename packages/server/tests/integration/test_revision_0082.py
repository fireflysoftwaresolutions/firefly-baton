"""Revision 0082: a pending handoff keeps naming the claims a revocation released from it (``handoff_items`` kind
``released_claim``, ADR 0052, D356; AC-391).

- ``handoff_items`` take a ``released_claim`` row beside the carried ones and still refuse any other kind.
- A database at 0081 leaves readiness down until the revision runs; after it and the revisions up to the code's
  head, readiness is up and the wider check is validated.
- The revision's transaction scans no ``handoff_items`` row: the wider check is validated after the commit, so a row
  it refuses stops only that validation, never the revision that holds the table's lock.
- The revision widens the check beside the running version: while a transaction of the running version writes a
  handoff's items, the revision waits without a queued lock request, so reads of handoff items go on.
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

from baton_server.handoffs.domain.handoffs import Receiver, ReceiverKind
from baton_server.shared.persistence.schema_readiness import SCHEMA_REVISION, SchemaReadiness
from packages.server.tests.integration.conftest import (
    SERVER_PACKAGE,
    BatonDatabase,
    Organization,
    create_organization,
)
from packages.server.tests.integration.test_handoff_repository import (
    add_all,
    handoff_context,
    handoff_of,
    handoffs,
    run,
    second_member,
)
from packages.server.tests.integration.units import slice_of

__all__ = ["handoff_context"]  # the handoffs repository's slice, for the row this file writes through SQL

BEFORE = "0081"
INSERT = "INSERT INTO handoff_items (org_id, handoff_id, kind, ref_id) VALUES ($1, $2, $3, $4)"


async def test_handoff_items_take_a_released_claim_and_still_refuse_another_kind(
    baton: BatonDatabase, handoff_context: Any, organization: Organization
) -> None:
    receiver = Receiver(ReceiverKind.MEMBER, member_id=await second_member(baton, organization))
    made = handoff_of(organization, 41, receiver)
    await add_all(organization, made)
    released = uuid.uuid4()

    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(INSERT, organization.id, made.id, "released_claim", released)
    with pytest.raises(asyncpg.CheckViolationError):
        async with baton.transaction("baton_app", organization.id) as connection:
            await connection.execute(INSERT, organization.id, made.id, "lock", uuid.uuid4())
    found = await run(organization, lambda: handoffs.get(organization.id, made.id))

    assert found is not None
    assert (found.claim_ids, found.released_claim_ids) == ((), (released,))


async def readiness_around_the_revision(database: BatonDatabase) -> tuple[Any, ...]:
    async with slice_of(database, SchemaReadiness, pool_size=2) as context:
        readiness = context.get_bean(SchemaReadiness)
        before = await readiness.health()
        revision = await asyncio.create_subprocess_exec(  # through the code's head, which readiness waits for
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            SCHEMA_REVISION,
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
        after = await readiness.health()
    async with database.connect() as connection:
        check = await connection.fetchrow(
            "SELECT pg_get_constraintdef(oid) AS definition, convalidated FROM pg_constraint "
            "WHERE conrelid = 'baton.handoff_items'::regclass AND conname = 'handoff_items_kind_check'"
        )
    return before, revision.returncode, output.decode(errors="replace")[-2000:], after, check


def test_readiness_is_down_at_0081_and_up_once_the_revision_validated_the_wider_check(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0082", BEFORE)

    before, returncode, output, after, check = database.run(readiness_around_the_revision(database))

    assert returncode == 0, output
    assert (before.status, before.details["database"]) == ("DOWN", BEFORE)
    assert (after.status, after.details["database"]) == ("UP", SCHEMA_REVISION)
    assert check is not None
    assert check["convalidated"]
    assert check["definition"] == (
        "CHECK ((kind = ANY (ARRAY['claim'::text, 'item'::text, 'run'::text, 'released_claim'::text])))"
    )


VALIDATED = (
    "SELECT convalidated FROM pg_constraint "
    "WHERE conrelid = 'baton.handoff_items'::regclass AND conname = 'handoff_items_kind_check'"
)


async def start_revision(database: BatonDatabase) -> asyncio.subprocess.Process:
    """``alembic upgrade 0082`` on ``database``, as a deployment's migration job runs it."""
    return await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "alembic",
        "upgrade",
        "0082",
        cwd=SERVER_PACKAGE,
        env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )


async def a_handoff(connection: Any, org: Organization) -> uuid.UUID:
    handoff = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.handoffs (org_id, id, project_id, sender_kind, sender_member_id, receiver_kind, "
        "receiver_team_id, context, expires_at) "
        "VALUES ($1, $2, $3, 'member', $4, 'team', $5, '{}'::jsonb, now() + interval '16 hours')",
        org.id,
        handoff,
        org.project_id,
        org.member_id,
        org.team_id,
    )
    return handoff


async def upgrade_over_a_row_the_wider_check_refuses(database: BatonDatabase) -> tuple[int | None, str, Any, Any]:
    org = await create_organization(database)
    async with database.connect() as connection:  # a kind no version of baton writes, for a scan to meet
        await connection.execute(
            "ALTER TABLE baton.handoff_items DROP CONSTRAINT handoff_items_kind_check, "
            "ADD CONSTRAINT handoff_items_kind_check CHECK (kind IN ('claim', 'item', 'run', 'parcel'))"
        )
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(INSERT, org.id, await a_handoff(connection, org), "parcel", uuid.uuid4())
    revision = await start_revision(database)
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
        validated = await connection.fetchval(VALIDATED)
    return revision.returncode, output.decode(errors="replace")[-2000:], version, validated


def test_the_revision_scans_no_handoff_item_and_validates_the_wider_check_after_its_commit(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0082_later", BEFORE)

    returncode, output, version, validated = database.run(upgrade_over_a_row_the_wider_check_refuses(database))

    assert (version, validated) == ("0082", False), output  # committed; only the validation after it met the row
    assert returncode != 0
    assert 'check constraint "handoff_items_kind_check"' in output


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
    raise AssertionError("revision 0082 never waited for the running version's transaction")


async def read_handoff_items_while_the_revision_waits(database: BatonDatabase) -> tuple[int | None, str, Any, Any]:
    org = await create_organization(database)
    async with database.transaction("baton_app", org.id) as connection:
        handoff = await a_handoff(connection, org)
        await connection.execute(INSERT, org.id, handoff, "claim", uuid.uuid4())
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as writer:  # a write of the running version: an item
        await writer.execute(INSERT, org.id, handoff, "item", uuid.uuid4())
        revision = await start_revision(database)
        await revision_waits(database, loop.time() + 120)
        async with database.transaction("baton_app", org.id) as reader:
            await reader.execute("SET LOCAL lock_timeout = '2s'")
            items = await reader.fetchval("SELECT count(*) FROM baton.handoff_items WHERE org_id = $1", org.id)
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
    return revision.returncode, output.decode(errors="replace")[-2000:], version, items


def test_handoff_items_are_read_while_the_revision_waits_for_a_transaction_that_writes_one(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0082_locks", BEFORE)

    returncode, output, version, items = database.run(read_handoff_items_while_the_revision_waits(database))

    assert returncode == 0, output
    assert (version, items) == ("0082", 1)
