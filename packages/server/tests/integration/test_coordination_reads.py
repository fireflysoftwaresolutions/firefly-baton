"""The coordination reads outside a scope lock, on the real schema: a scope's claims for a read-only check, the
claims to warn before their hold ends, the organizations the sweeper and the warnings job visit, and the sessions
a claim request or a pull request check names.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.execution.adapters.persistence.execution import SqlSessions
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.units import in_unit, slice_of

claims = ClaimRepository()
sessions = SqlSessions()


@pytest.fixture
async def coordination(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, ClaimRepository, SqlSessions, pool_size=3) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "coordination")


async def session_in(baton: Any, org: Any, *, branch: str | None = None, ended: bool = False) -> uuid.UUID:
    session_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id, "
            "source_id, branch, state, ended_at) VALUES ($1, $2, $3, 'claude-code', 'heartbeat', 'device_hook', "
            "now() + interval '10 minutes', $4, $5, $6, $7, $8)",
            org.id,
            session_id,
            org.agent_id,
            org.member_id,
            org.source_id,
            branch,
            "ended" if ended else "active",
            dt.datetime.now(dt.UTC) if ended else None,
        )
    return session_id


async def named_claim(
    baton: Any,
    org: Any,
    session_id: uuid.UUID,
    name: str,
    *,
    state: str = "granted",
    hold: dt.timedelta = dt.timedelta(hours=8),
    claim_id: uuid.UUID | None = None,
) -> uuid.UUID:
    claim_id = claim_id or uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO claims (org_id, id, kind, scope, scope_key, lease_class, holder_session_id, "
            "holder_member_id, mode, state, named_key, created_via, fencing_token, granted_at, hold_until, queued_at, "
            "wait_until, ended_at) VALUES ($1, $2, 'named', $3, "
            "hashtextextended('baton:claim-scope:' || $1::uuid::text || ':' || $3, 0), 'session', $4, $5, "
            "'exclusive', $6, $7, 'cli', nextval('baton.fencing_token_seq'), now(), now() + $8::interval, now(), "
            "now() + interval '1 hour', CASE WHEN $6 IN ('waiting', 'granted') THEN NULL ELSE now() END)",
            org.id,
            claim_id,
            f"named:{name}",
            session_id,
            org.member_id,
            state,
            f"lock:{name}",
            hold,
        )
    return claim_id


async def test_a_scopes_claims_are_read_without_its_lock_and_only_for_that_scope(
    baton: Any, coordination: Any, organization: Any
) -> None:
    session_id = await session_in(baton, organization)
    granted = await named_claim(baton, organization, session_id, "deploy")
    waiting = await named_claim(baton, organization, session_id, "deploy", state="waiting")
    await named_claim(baton, organization, session_id, "deploy", state="released")
    await named_claim(baton, organization, session_id, "migrate")
    found = await in_unit(settings(organization), lambda: claims.scope_claims(organization.id, "named:deploy"))
    assert sorted(claim.id for claim in found) == sorted([granted, waiting])
    async with baton.connect() as observer:  # no advisory lock was taken for the read
        held = await observer.fetchval("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'")
    assert held == 0


async def test_claims_ending_in_a_window_are_the_granted_holds_in_it_earliest_first(
    baton: Any, coordination: Any, organization: Any
) -> None:
    session_id = await session_in(baton, organization)
    # ids in the opposite order of the holds: the list is by hold, not by id
    later = await named_claim(
        baton, organization, session_id, "a", hold=dt.timedelta(minutes=9), claim_id=uuid.UUID(int=1, version=4)
    )
    sooner = await named_claim(
        baton, organization, session_id, "b", hold=dt.timedelta(minutes=5), claim_id=uuid.UUID(int=2, version=4)
    )
    await named_claim(baton, organization, session_id, "c", hold=dt.timedelta(minutes=20))  # past the window
    await named_claim(baton, organization, session_id, "d", hold=dt.timedelta(minutes=6), state="released")
    now = dt.datetime.now(dt.UTC)
    found = await in_unit(
        settings(organization),
        lambda: claims.ending_between(organization.id, now, now + dt.timedelta(minutes=10)),
    )
    assert [claim.id for claim in found] == [sooner, later]


async def test_the_sweeper_visits_organizations_with_something_due_and_the_warnings_job_every_one(
    baton: Any, coordination: Any, organization: Any, other_organization: Any
) -> None:
    session_id = await session_in(baton, organization)
    await named_claim(baton, organization, session_id, "deploy", hold=dt.timedelta(minutes=-1))  # its hold has passed
    resolver = TransactionSettings.resolver("sweeper")  # no organization bound yet
    due = await in_unit(resolver, claims.due_organizations)
    every = await in_unit(resolver, claims.organizations)
    assert organization.id in due
    assert other_organization.id not in due
    assert {organization.id, other_organization.id} <= set(every)
    assert every == sorted(every)


async def test_a_sessions_member_and_the_sessions_on_a_branch_leave_out_ended_ones(
    baton: Any, coordination: Any, organization: Any
) -> None:
    on_branch = await session_in(baton, organization, branch="feat/x")
    await session_in(baton, organization, branch="feat/y")
    ended = await session_in(baton, organization, branch="feat/x", ended=True)

    async def reads() -> tuple[Any, ...]:
        return (
            await sessions.member_of(organization.id, on_branch),
            await sessions.member_of(organization.id, ended),
            await sessions.member_of(organization.id, uuid.uuid4()),
            await sessions.on_branch(organization.id, organization.source_id, "feat/x"),
        )

    assert await in_unit(settings(organization), reads) == (
        organization.member_id,
        None,
        None,
        ({on_branch}, {organization.member_id}),
    )
