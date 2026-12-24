"""Revision 0081: a work item lock says when it was last renewed (``claims.last_renewed_at``, AC-329).

- A lock taken names no renewal; each renewal sets it to the database time its new lease end counts from, and the
  claim's history keeps each ended version's, so the lock read as of a past moment answers it as it stood then.
- The revision adds the column to ``claims`` and its history beside the running version: while a transaction of the
  running version writes a claim, the revision waits without a queued lock request, so reads of claims go on.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.coordination.application.api import CoordinationApi
from baton_server.execution.adapters.persistence.execution import SqlSessions
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.conftest import SERVER_PACKAGE, BatonDatabase, Organization, create_organization
from packages.server.tests.integration.test_board_repositories import item_in
from packages.server.tests.integration.test_claim_device_revocation import a_session
from packages.server.tests.integration.test_claim_session_journal import claim_service
from packages.server.tests.integration.test_coordination_reads import as_of, last_position, named_claim, session_in
from packages.server.tests.integration.test_replay_after_outage import POLICY, principal_of
from packages.server.tests.integration.units import in_unit, slice_of

BEFORE = "0080"


@pytest.fixture
async def context(baton: BatonDatabase) -> AsyncIterator[ApplicationContext]:
    beans = (ClaimRepository, SqlSessions, JournalRepository, ChainRepository, TextRepository)
    async with slice_of(baton, *beans, pool_size=4) as started:
        yield started


async def test_a_lock_says_when_it_was_last_renewed_now_and_as_of_a_moment_before_the_renewal(
    context: ApplicationContext, baton: BatonDatabase, organization: Organization
) -> None:
    """Ana takes the lock of the item she works on, renews it from the console, then releases it: the lock names no
    renewal until then, and the renewal's time after it, the time its new lease end counts from. Read as of the moment
    between the two, the lock is as it stood then, renewed never; read as of the renewal, after the release, it is
    still the renewed lock, live then."""
    settings = TransactionSettings(organization.id, organization.member_id, "lock-last-renewed")
    claims = claim_service(organization)
    locks = CoordinationApi(claims, ClaimRepository(), PostgresDatabaseClock())
    holder = principal_of(
        organization,
        organization.member_id,
        session_id=await a_session(baton, organization, device_id=organization.device_id),
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        item = await item_in(connection, organization, organization.project_id, "in_progress")

    taken = await in_unit(
        settings, lambda: claims.lock_item(holder, item_id=item, project_id=organization.project_id, branch=None)
    )
    taken_at = await last_position(baton, organization)
    await in_unit(settings, lambda: claims.renew_item_lock(holder, item_id=item))
    renewed_at = await last_position(baton, organization)
    renewed = await in_unit(settings, lambda: locks.item_locks(organization.id, [item]), read_only=True)
    await in_unit(settings, lambda: claims.release_item_lock(holder, item_id=item, reason="released"))

    async with baton.connect() as connection:
        row = await connection.fetchrow(
            "SELECT lease_end, last_renewed_at FROM baton.claims WHERE org_id = $1 AND id = $2",
            organization.id,
            taken.claim.id,
        )
        ended = await connection.fetch(
            "SELECT last_renewed_at FROM baton.claims_history WHERE org_id = $1 AND id = $2 ORDER BY version",
            organization.id,
            taken.claim.id,
        )
    released = await in_unit(settings, lambda: locks.item_locks(organization.id, [item]), read_only=True)
    then = await as_of(organization, taken_at, lambda moment: locks.item_locks(organization.id, [item], moment=moment))
    later = await as_of(
        organization, renewed_at, lambda moment: locks.item_locks(organization.id, [item], moment=moment)
    )

    assert row is not None
    assert taken.claim.last_renewed_at is None
    assert row["last_renewed_at"] is not None
    assert row["lease_end"] - row["last_renewed_at"] == POLICY.lock_time
    assert len(ended) >= 2, "the renewal and the release each ended a version"
    assert [version["last_renewed_at"] for version in ended] == [None] * (len(ended) - 1) + [row["last_renewed_at"]]
    assert renewed[item].last_renewed_at == row["last_renewed_at"]
    assert released == {}
    assert (then[item].claim_id, then[item].last_renewed_at) == (taken.claim.id, None)
    assert then[item].lease_end < row["lease_end"]
    assert later[item].last_renewed_at == row["last_renewed_at"]


async def test_a_lock_read_as_of_a_moment_it_was_live_is_answered_after_its_lease_ran_out(
    context: ApplicationContext, baton: BatonDatabase, organization: Organization
) -> None:
    """Ana's lock was live at the moment, and its lease ran out a millisecond after it, before any sweep ended it: read
    as of the moment, the lock is answered, live then; read now, there is none."""
    settings = TransactionSettings(organization.id, organization.member_id, "lock-last-renewed")
    claims = claim_service(organization)
    locks = CoordinationApi(claims, ClaimRepository(), PostgresDatabaseClock())
    holder = principal_of(
        organization,
        organization.member_id,
        session_id=await a_session(baton, organization, device_id=organization.device_id),
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        item = await item_in(connection, organization, organization.project_id, "in_progress")
    taken = await in_unit(
        settings, lambda: claims.lock_item(holder, item_id=item, project_id=organization.project_id, branch=None)
    )
    taken_at = await last_position(baton, organization)
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")  # the lease runs out, no version ends
        await connection.execute(
            "UPDATE baton.claims SET lease_end = (SELECT committed_at FROM baton.journal_transactions "
            "WHERE org_id = $1 AND position = $2) + interval '1 millisecond' WHERE org_id = $1 AND id = $3",
            organization.id,
            taken_at,
            taken.claim.id,
        )

    now = await in_unit(settings, lambda: locks.item_locks(organization.id, [item]), read_only=True)
    then = await as_of(organization, taken_at, lambda moment: locks.item_locks(organization.id, [item], moment=moment))

    assert now == {}
    assert then[item].claim_id == taken.claim.id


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
    raise AssertionError("revision 0081 never waited for the running version's transaction")


async def read_claims_while_the_revision_waits(database: BatonDatabase) -> tuple[int | None, str, Any, Any]:
    org = await create_organization(database)
    claim = await named_claim(database, org, await session_in(database, org), "survey")
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as writer:  # a write of the running version: a claim
        await writer.execute(
            "UPDATE baton.claims SET hold_until = now() + interval '9 hours' WHERE org_id = $1 AND id = $2",
            org.id,
            claim,
        )
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0081",
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        async with database.transaction("baton_app", org.id) as reader:
            await reader.execute("SET LOCAL lock_timeout = '2s'")
            claims = await reader.fetchval("SELECT count(*) FROM baton.claims WHERE org_id = $1", org.id)
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
    return revision.returncode, output.decode(errors="replace")[-2000:], version, claims


def test_claims_are_read_while_the_revision_waits_for_a_transaction_that_writes_one(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0081_locks", BEFORE)

    returncode, output, version, claims = database.run(read_claims_while_the_revision_waits(database))

    assert returncode == 0, output
    assert (version, claims) == ("0081", 1)
