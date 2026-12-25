"""A handoff with parked claims across two sessions on PostgreSQL 17 with row-level security (UC-8 5f, claims.md P10
and P16, ADR 0029): the handoff, claim, session and journal repositories are the real ones, with the claim, handoff
and session services over them; only the people, the inbox and the references are in memory.

Ana's coding session holds ``src/api/**`` and hands it to Ben; her session ends and the carried claim stays hers
(R35.5). Ben accepts from the console, where no coding session of his is live, so the claim parks for him with a new
token (D65). His next coding session in the project adopts it inside its start, with another new token and the
maximum hold set at the acceptance (D68), and the journal records every step with its attribution.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator, Collection, Mapping, Sequence
from typing import Any, cast

import pytest
from pyfly.container import Provider
from pyfly.context import ApplicationContext

from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.coordination.application.api import CoordinationApi, HeldToken
from baton_server.coordination.application.claims import ClaimService, ClaimSpec
from baton_server.coordination.application.ports import DocumentHome, PathProject, SourceInfo
from baton_server.coordination.application.views import ClaimViews
from baton_server.coordination.domain.claims import ClaimState, LeaseClass, ResourceKind
from baton_server.coordination.domain.policy import CoordinationPolicy
from baton_server.execution.adapters.persistence.execution import (
    SqlActivities,
    SqlLanes,
    SqlNotices,
    SqlRuns,
    SqlSessionLog,
    SqlSessions,
    SqlStatusBlocks,
)
from baton_server.execution.application.handoff_reactions import ParkedClaimAdoption
from baton_server.execution.application.ports import SessionProject
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.execution.domain.sessions import EndReason
from baton_server.handoffs.adapters.persistence.handoffs import SqlHandoffs
from baton_server.handoffs.application.ports import SessionFacts
from baton_server.handoffs.application.services import HandoffService, HandoffSpec, ReceiverSpec
from baton_server.handoffs.domain.handoffs import HandoffState, ReceiverKind
from baton_server.identity.domain.devices import Agent
from baton_server.identity.domain.organization import Organization as OrganizationRecord
from baton_server.identity.domain.tokens import TokenKind
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, ProjectRole, Scope, Surface
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.units import in_unit, slice_of
from packages.server.tests.unit.coordination.fakes import MemoryItems
from packages.server.tests.unit.execution.fakes import Coordination, Identity, Ledger, Projects
from packages.server.tests.unit.handoffs.fakes import (
    MemoryHandoffItems,
    MemoryInbox,
    MemoryPeople,
    MemoryProjects,
    MemorySessions,
)
from packages.server.tests.unit.handoffs.world import Views
from packages.server.tests.web.support import FakeReferences

REPOSITORIES = (
    ClaimRepository,
    SqlSessions,
    SqlLanes,
    SqlActivities,
    SqlRuns,
    SqlStatusBlocks,
    SqlSessionLog,
    SqlNotices,
    SqlHandoffs,
    JournalRepository,
    ChainRepository,
    TextRepository,
)
SCOPES = frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK, Scope.HANDOFFS})


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, pool_size=4) as started:
        yield started


class GitProject:
    """Coordination's ``Projects`` for the organization's one project, bound to its git source."""

    def __init__(self, org: Any) -> None:
        self._org = org

    async def project_of_path(self, org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> PathProject | None:
        return PathProject(self._org.project_id, CoordinationPolicy(), source_kind="git")

    async def projects_of_paths(
        self, org_id: uuid.UUID, source_id: uuid.UUID, paths: Sequence[str]
    ) -> Mapping[str, PathProject]:
        found = {path: await self.project_of_path(org_id, source_id, path) for path in paths}
        return {path: project for path, project in found.items() if project is not None}

    async def project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> PathProject | None:
        return PathProject(project_id, CoordinationPolicy())

    async def role_of(self, principal: Principal, project_id: uuid.UUID) -> ProjectRole | None:
        return ProjectRole.CONTRIBUTOR

    async def projects_and_roles_of_paths(
        self, principal: Principal, source_id: uuid.UUID, paths: Sequence[str]
    ) -> tuple[Mapping[str, PathProject], Mapping[uuid.UUID, ProjectRole]]:
        found = await self.projects_of_paths(principal.org_id, source_id, paths)
        return found, await self.project_roles(principal, {project.project_id for project in found.values()})

    async def project_roles(
        self, principal: Principal, project_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, ProjectRole]:
        return dict.fromkeys(project_ids, ProjectRole.CONTRIBUTOR)

    async def visible_projects(self, principal: Principal) -> frozenset[uuid.UUID]:
        return frozenset({self._org.project_id})

    async def single_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        return self._org.source_id

    async def document_home(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, uri: str | None = None, provider_id: str | None = None
    ) -> DocumentHome | None:
        return None  # the project has no library: its one source is a repository

    async def source(self, org_id: uuid.UUID, source_id: uuid.UUID) -> SourceInfo | None:
        if source_id != self._org.source_id:
            return None
        return SourceInfo(source_id, "git", frozenset({self._org.project_id}))

    async def default_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        return self._org.source_id

    async def dataset_source(
        self, org_id: uuid.UUID, project_id: uuid.UUID, namespace: str, name: str
    ) -> uuid.UUID | None:
        return None


@dataclasses.dataclass(frozen=True)
class Ben:
    member_id: uuid.UUID
    agent_id: uuid.UUID
    device_id: uuid.UUID


async def second_member(baton: Any, org: Any) -> Ben:
    ben = Ben(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name) "
            "VALUES ($1, $2, 'person', 'active', 'member', 'Ben')",
            org.id,
            ben.member_id,
        )
        await connection.execute(
            "INSERT INTO agents (org_id, id, member_id, host_kind) VALUES ($1, $2, $3, 'claude-code')",
            org.id,
            ben.agent_id,
            ben.member_id,
        )
        await connection.execute(
            "INSERT INTO devices (org_id, id, member_id, kind, name, platform) "
            "VALUES ($1, $2, $3, 'local', 'ben-xps', 'linux')",
            org.id,
            ben.device_id,
            ben.member_id,
        )
    return ben


def caller(org: Any, member: uuid.UUID, device: uuid.UUID | None, session: uuid.UUID | None = None) -> Principal:
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=SCOPES,
        trust=TrustLevel.DEVICE_HOOK if device is not None else TrustLevel.CONSOLE,
        surface=Surface.LOCAL if device is not None else Surface.CONSOLE,
        member_id=member,
        device_id=device,
        session_id=session,
        token_kind=(TokenKind.SESSION if session else TokenKind.DEVICE).value if device is not None else None,
        org_role=OrgRole.MEMBER,
    )


@dataclasses.dataclass
class Flow:
    org: Any
    claims: ClaimService
    handoffs: HandoffService
    sessions: SessionService
    executions: MemorySessions
    inbox: MemoryInbox
    identity: Identity

    async def unit(self, member: uuid.UUID, work: Any) -> Any:
        return await in_unit(TransactionSettings(self.org.id, member, "handoff-flow"), work)


def flow_for(org: Any, ben: Ben) -> Flow:
    clock = PostgresDatabaseClock()
    texts = TextRepository()
    journal = Journal(JournalRepository(), clock, reader=ChainRepository(), texts=texts, text_writer=texts)
    facts = FactBus()
    claims = ClaimService(ClaimRepository(), ClaimRepository(), SqlSessions(), GitProject(org), journal, facts, clock)
    references = FakeReferences()
    references.person(org.member_id, "Ana")
    references.person(ben.member_id, "Ben")
    views = ClaimViews(references, ClaimRepository(), MemoryItems(), clock)
    coordination = CoordinationApi(claims, ClaimRepository(), clock, views=cast("Provider[ClaimViews]", Views(views)))
    people = MemoryPeople()
    people.member_ids |= {org.member_id, ben.member_id}
    executions = MemorySessions()
    inbox = MemoryInbox()
    handoffs = HandoffService(
        SqlHandoffs(),
        coordination,
        people,
        executions,
        MemoryHandoffItems(),
        MemoryProjects(org.project_id),
        inbox,
        journal,
        facts,
        references,
        clock,
    )
    organization, _ = OrganizationRecord.found(
        org_id=org.id, slug=org.slug, name="Test organization", default_team_id=org.team_id, now=dt.datetime.now(dt.UTC)
    )
    identity = Identity(organization, lambda: dt.datetime.now(dt.UTC))
    for member, agent in ((org.member_id, org.agent_id), (ben.member_id, ben.agent_id)):
        identity.known_agents[(member, "claude-code", "")] = Agent(
            org_id=org.id,
            id=agent,
            host_kind="claude-code",
            label="",
            created_at=dt.datetime.now(dt.UTC),
            member_id=member,
        )
    project = SessionProject(org.project_id, org.source_id, f"{org.slug}/repo", dt.timedelta(minutes=10))
    sessions = SessionService(
        SqlSessions(),
        SqlLanes(),
        SqlActivities(),
        SqlRuns(),
        SqlStatusBlocks(),
        SqlSessionLog(),
        SqlNotices(),
        Projects(project),
        identity,
        Coordination(),
        Ledger(),
        journal,
        clock,
        ParkedClaimAdoption(coordination),
    )
    return Flow(org, claims, handoffs, sessions, executions, inbox, identity)


async def journal_types(baton: Any, org: Any) -> list[str]:
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT type FROM journal_entries WHERE org_id = $1 ORDER BY recorded_at, seq", org.id
        )
    return [row["type"] for row in rows]


async def test_a_handoff_parks_its_claim_for_an_offline_receiver_whose_next_session_adopts_it(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    """AC-27 (in part: briefing order and T-1 assignee): A handoff to an offline member waits for them."""
    org = organization
    ben = await second_member(baton, org)
    flow = flow_for(org, ben)
    start = SessionStartRequest(host_kind="claude-code", host_session_id="ana-1", remote=f"github.com/{org.slug}/repo")

    started = await flow.unit(
        org.member_id, lambda: flow.sessions.start(caller(org, org.member_id, org.device_id), start)
    )
    ana = caller(org, org.member_id, org.device_id, started.session.id)
    flow.executions.sessions[started.session.id] = SessionFacts(started.session.id, org.member_id, org.project_id)
    spec = ClaimSpec(kind=ResourceKind.PATH, source_id=org.source_id, patterns=("src/api/**",), reason="refund tests")
    held = (await flow.unit(org.member_id, lambda: flow.claims.request(ana, spec))).claim
    handoff_spec = HandoffSpec(
        receiver=ReceiverSpec(ReceiverKind.MEMBER, member_id=ben.member_id),
        context={"next_steps": "finish the refund tests", "gotchas": "the staging key rotates at noon"},
        claims=(HeldToken(held.id, held.fencing_token or 0),),
    )
    proposed = await flow.unit(org.member_id, lambda: flow.handoffs.propose(ana, handoff_spec))
    assert (proposed.state, proposed.project_id, proposed.claim_ids) == (
        HandoffState.PROPOSED,
        org.project_id,
        (held.id,),
    )

    await flow.unit(org.member_id, lambda: flow.sessions.end(ana, started.session.id, reason=EndReason.HOST_END))
    carried = await flow.unit(org.member_id, lambda: ClaimRepository().get(org.id, held.id))
    assert carried is not None
    assert (carried.state, carried.fencing_token, carried.carried_by_handoff_id) == (
        ClaimState.GRANTED,
        held.fencing_token,
        proposed.id,
    ), "R35.5: the carried claim survives the sender's session end with its token"

    console = caller(org, ben.member_id, None)
    accepted = await flow.unit(ben.member_id, lambda: flow.handoffs.accept(console, proposed.id, None))
    assert (accepted.state, accepted.accepting_session_id) == (HandoffState.ACCEPTED, None)
    assert accepted.claims_parked_until is not None
    old = await flow.unit(ben.member_id, lambda: ClaimRepository().get(org.id, held.id))
    assert old is not None
    assert old.state is ClaimState.TRANSFERRED
    assert old.successor_claim_id is not None
    parked = await flow.unit(ben.member_id, lambda: ClaimRepository().get(org.id, old.successor_claim_id))
    assert parked is not None
    assert (parked.lease_class, parked.holder.session_id, parked.holder.member_id) == (
        LeaseClass.PARKED,
        None,
        ben.member_id,
    )
    assert (parked.fencing_token or 0) > (held.fencing_token or 0)
    assert parked.lease_end == accepted.claims_parked_until
    stored = await flow.unit(ben.member_id, lambda: SqlHandoffs().get(org.id, proposed.id))
    assert stored is not None
    assert (stored.state, stored.version) == (HandoffState.ACCEPTED, 2)

    ben_start = SessionStartRequest(
        host_kind="claude-code", host_session_id="ben-1", remote=f"github.com/{org.slug}/repo"
    )
    bens = await flow.unit(
        ben.member_id, lambda: flow.sessions.start(caller(org, ben.member_id, ben.device_id), ben_start)
    )
    assert bens.adoption is not None
    (adopted,) = bens.adoption.claims
    reread = await flow.unit(ben.member_id, lambda: ClaimRepository().get(org.id, adopted.id))
    assert reread is not None
    assert (reread.state, reread.lease_class, reread.holder.session_id) == (
        ClaimState.GRANTED,
        LeaseClass.SESSION,
        bens.session.id,
    )
    assert (reread.fencing_token or 0) > (parked.fencing_token or 0)
    assert reread.hold_until == parked.lease_end, "D68: the maximum hold counts from the acceptance"
    assert reread.reason is not None
    assert reread.reason.text == "refund tests", "the reason's text travels along"

    types = await journal_types(baton, org)
    order = ["claim.granted", "handoff.proposed", "claim.transferred", "claim.parked", "handoff.accepted"]
    positions = [types.index(kind) for kind in order]
    assert positions == sorted(positions), types
    assert "handoff.claims_adopted" in types
    assert types.count("claim.transferred") == 2, "accepted, then adopted"


async def test_a_handoff_from_the_console_is_stored_and_journaled_as_the_persons_with_no_sending_session(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    """The console's principal names the session behind its sign-in (D654); the person, not that session, sends the
    handoff (D636), so the row says ``member`` and neither it nor the journal's verified state names a session."""
    org = organization
    ben = await second_member(baton, org)
    flow = flow_for(org, ben)
    direct = Agent(
        org_id=org.id,
        id=uuid.uuid4(),
        host_kind="direct",
        label="",
        created_at=dt.datetime.now(dt.UTC),
        member_id=org.member_id,
    )
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO agents (org_id, id, member_id, host_kind) VALUES ($1, $2, $3, 'direct')",
            org.id,
            direct.id,
            org.member_id,
        )
    flow.identity.known_agents[(org.member_id, "direct", "")] = direct
    signed_in = await flow.unit(org.member_id, lambda: flow.sessions.start_console_session(org.id, org.member_id))
    flow.executions.sessions[signed_in] = SessionFacts(signed_in, org.member_id, None)
    console = dataclasses.replace(caller(org, org.member_id, None, signed_in), console_session_id=uuid.uuid4())
    spec = HandoffSpec(
        receiver=ReceiverSpec(ReceiverKind.MEMBER, member_id=ben.member_id),
        context={"next_steps": "review the market sizing for Germany"},
    )
    proposed = await flow.unit(org.member_id, lambda: flow.handoffs.propose(console, spec))
    async with baton.transaction("baton_app", org.id) as connection:
        row = await connection.fetchrow(
            "SELECT sender_kind, sender_session_id, sender_member_id FROM handoffs WHERE org_id = $1 AND id = $2",
            org.id,
            proposed.id,
        )
        after = await connection.fetchval(
            "SELECT payload -> 'after' FROM journal_entries "
            "WHERE org_id = $1 AND type = 'handoff.proposed' AND subject_id = $2",
            org.id,
            str(proposed.id),
        )
    assert (row["sender_kind"], row["sender_session_id"], row["sender_member_id"]) == ("member", None, org.member_id)
    assert json.loads(after)["sender_session"] is None
