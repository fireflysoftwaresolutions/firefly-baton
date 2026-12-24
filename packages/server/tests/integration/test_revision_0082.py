"""Revision 0082: a pending handoff keeps naming the claims a revocation released from it (``handoff_items`` kind
``released_claim``, ADR 0052, D356; AC-391).

- ``handoff_items`` take a ``released_claim`` row beside the carried ones and still refuse any other kind.
- A database at 0081 leaves readiness down until the revision runs; after it, readiness is up and the wider check is
  validated.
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
from baton_server.shared.persistence.schema_readiness import SchemaReadiness
from packages.server.tests.integration.conftest import SERVER_PACKAGE, BatonDatabase, Organization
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
        revision = await asyncio.create_subprocess_exec(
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
    assert (after.status, after.details["database"]) == ("UP", "0082")
    assert check is not None
    assert check["convalidated"]
    assert check["definition"] == (
        "CHECK ((kind = ANY (ARRAY['claim'::text, 'item'::text, 'run'::text, 'released_claim'::text])))"
    )
