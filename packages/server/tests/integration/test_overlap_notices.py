"""The overlap notices a grant writes in its own unit on PostgreSQL (R10.3, AC-140): one ``claim_overlap`` row for
every other member's session live in the claim's project on its source, written as one INSERT ... SELECT, never to
the holder's own sessions, never to another project's sessions on the same source (D185), never to a session on a
branch the claim's branch scope does not cover, and never to an ended session. The row keeps ids and the scope."""

from __future__ import annotations

import dataclasses
import datetime as dt
import secrets
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_protocol.ids import encode
from baton_server.coordination.domain.events import EVERY_BRANCH_KEY, ClaimGranted
from baton_server.execution.adapters.persistence.execution import SqlNotices, SqlSessions
from baton_server.execution.application.notices import OverlapNotices
from baton_server.execution.domain.sessions import EndReason, Liveness, Session, SessionState
from baton_server.execution.domain.work import Notice
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.units import in_unit, slice_of

T0 = dt.datetime(2026, 12, 24, 10, 0, tzinfo=dt.UTC)
sessions = SqlSessions()
notices = SqlNotices()


@pytest.fixture
async def execution(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlSessions, SqlNotices, pool_size=4) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "execution")


async def member(baton: Any, org: Any, name: str) -> uuid.UUID:
    found = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name, email) "
            "VALUES ($1, $2, 'person', 'active', 'member', $3, $4)",
            org.id,
            found,
            name,
            f"{name.lower()}-{secrets.token_hex(4)}@{org.slug}.test",
        )
    return found


async def project(baton: Any, org: Any) -> uuid.UUID:
    """A second project of the organization, bound to the same source as the first (D185)."""
    found = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Fees', $4)",
            org.id,
            found,
            f"{org.slug}/fees-{secrets.token_hex(3)}",
            org.team_id,
        )
    return found


async def second_source(baton: Any, org: Any) -> uuid.UUID:
    """Another source of the organization, bound to the first project too, so a session there is in the project."""
    found = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO sources (org_id, id, kind, normalized_url, display_url) VALUES ($1, $2, 'git', $3, $3)",
            org.id,
            found,
            f"github.com/{org.slug}/notes-{secrets.token_hex(3)}",
        )
        await connection.execute(
            "INSERT INTO source_bindings (org_id, id, project_id, source_id, path_prefix, prefix_range) "
            "VALUES ($1, $2, $3, $4, '', '(,)')",
            org.id,
            uuid.uuid4(),
            org.project_id,
            found,
        )
    return found


def live(org: Any, member_id: uuid.UUID, **changes: Any) -> Session:
    session = Session(
        org_id=org.id,
        id=uuid.uuid4(),
        agent_id=org.agent_id,
        host_kind="claude-code",
        liveness=Liveness.HEARTBEAT,
        trust=TrustLevel.DEVICE_HOOK,
        started_at=T0,
        last_heartbeat_at=T0,
        last_activity_at=T0,
        lease_end=T0 + dt.timedelta(minutes=10),
        member_id=member_id,
        device_id=org.device_id,
        project_id=org.project_id,
        source_id=org.source_id,
        host_session_id=secrets.token_hex(8),
        branch="feat/refunds",
    )
    return dataclasses.replace(session, **changes)


def grant(org: Any, holder: uuid.UUID, *, branch_key: tuple[str, ...] = EVERY_BRANCH_KEY) -> ClaimGranted:
    return ClaimGranted(org.id, uuid.uuid4(), org.project_id, org.source_id, holder, "src/api/**", branch_key)


async def told(org: Any, fact: ClaimGranted, *present: Session) -> dict[uuid.UUID, list[Notice]]:
    """The sessions stored, the grant's notices written in one unit, then each session's notices taken."""

    async def write() -> None:
        for session in present:
            await sessions.add(session)
        await OverlapNotices(notices).on_claim_granted(fact)

    await in_unit(settings(org), write)
    taken: dict[uuid.UUID, list[Notice]] = {}
    for session in present:
        taken[session.id] = await in_unit(settings(org), lambda s=session: notices.take(org.id, s.id, 10))
    return taken


async def test_another_members_live_session_on_the_claims_place_gets_one_notice_of_ids(
    execution: ApplicationContext, baton: Any, organization: Any
) -> None:
    ben = await member(baton, organization, "Ben")
    ana = live(organization, organization.member_id)
    fact = grant(organization, ben)
    taken = await told(organization, fact, ana)
    (notice,) = taken[ana.id]
    assert (notice.kind, notice.ref, notice.summary) == ("claim_overlap", encode("clm", fact.claim_id), "")
    assert notice.facts == {
        "claim": str(fact.claim_id),
        "holder": str(ben),
        "project": str(organization.project_id),
        "scope": "src/api/**",
    }


async def test_a_session_of_another_project_on_the_same_source_gets_none(
    execution: ApplicationContext, baton: Any, organization: Any
) -> None:
    ben = await member(baton, organization, "Ben")
    fees = live(organization, organization.member_id, project_id=await project(baton, organization))
    taken = await told(organization, grant(organization, ben), fees)
    assert taken[fees.id] == []


async def test_the_holders_own_other_session_gets_none(
    execution: ApplicationContext, baton: Any, organization: Any
) -> None:
    ben = await member(baton, organization, "Ben")
    bens_other = live(organization, ben)
    anas = live(organization, organization.member_id)
    taken = await told(organization, grant(organization, ben), bens_other, anas)
    assert (len(taken[bens_other.id]), len(taken[anas.id])) == (0, 1)


async def test_a_session_on_a_branch_the_claim_does_not_cover_gets_none_and_one_with_no_branch_gets_it(
    execution: ApplicationContext, baton: Any, organization: Any
) -> None:
    ben = await member(baton, organization, "Ben")
    cai = await member(baton, organization, "Cai")
    on_main = live(organization, organization.member_id, branch="main")
    covered = live(organization, cai, branch="feat/refunds")
    no_branch = live(organization, cai, branch=None)
    taken = await told(organization, grant(organization, ben, branch_key=("feat", "*")), on_main, covered, no_branch)
    assert [len(taken[session.id]) for session in (on_main, covered, no_branch)] == [0, 1, 1]


async def test_an_ended_session_and_a_session_on_another_source_of_the_project_get_none(
    execution: ApplicationContext, baton: Any, organization: Any
) -> None:
    ben = await member(baton, organization, "Ben")
    ended = live(
        organization,
        organization.member_id,
        state=SessionState.ENDED,
        ended_at=T0 + dt.timedelta(minutes=1),
        end_reason=EndReason.HOST_END,
    )
    elsewhere = live(organization, organization.member_id, source_id=await second_source(baton, organization))
    taken = await told(organization, grant(organization, ben), ended, elsewhere)
    assert taken == {ended.id: [], elsewhere.id: []}
