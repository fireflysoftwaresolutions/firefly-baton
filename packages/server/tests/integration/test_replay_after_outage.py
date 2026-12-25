"""A replay after an outage on PostgreSQL 17 with row-level security: the hook endpoints' service on execution's,
coordination's and the journal's repositories, identity and knowledge as in-memory gateways (contracts/hooks.md
"Replay", R8.12, ADR 0037).

What the unit tests cannot show: the outage starts at the arrival of the session's last event before the buffered
ones, as ``client_events.received_at`` holds it in database time, so the live call whose probe ended the outage
(itself a heartbeat) hides nothing granted meanwhile; and a ``conflict.after_outage`` entry is found by its path
through ``journal_paths``, as the holder's reader asks for it.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Mapping, Sequence
from typing import Any, cast

import pytest
from pyfly.context import ApplicationContext

from baton_protocol.ids import decode, encode
from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.coordination.application.api import CoordinationApi
from baton_server.coordination.application.claims import ClaimService, ClaimSpec
from baton_server.coordination.application.ports import DocumentHome, PathProject, SourceInfo
from baton_server.coordination.domain.claims import ResourceKind
from baton_server.coordination.domain.policy import CoordinationPolicy
from baton_server.execution.adapters.persistence.execution import (
    SqlActivities,
    SqlClientEvents,
    SqlLanes,
    SqlNotices,
    SqlRuns,
    SqlSessionLog,
    SqlSessions,
    SqlStatusBlocks,
)
from baton_server.execution.adapters.persistence.replay_counts import SqlReplayCounts
from baton_server.execution.application.ports import SessionProject
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.identity.domain.devices import Agent, Device, DeviceKind
from baton_server.identity.domain.organization import Organization as OrganizationRecord
from baton_server.identity.domain.tokens import TokenKind
from baton_server.integration.hooks.service import HolderLookup, HookService
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.journal.application.api import Journal
from baton_server.journal.application.ports import EntryQuery
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, ProjectRole, Scope, Surface
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.units import in_unit, slice_of
from packages.server.tests.unit.execution.fakes import Coordination, Identity, Knowledge, Ledger, Projects
from packages.server.tests.unit.integration.test_hook_service import (
    Authors,
    HolderNotes,
    HookRecords,
    born_offline_start,
    event,
    offline_batch,
    offline_edit,
    offline_session_edit,
    replay_batch,
)

INSTALL = "2a" * 32
POLICY = CoordinationPolicy()
REPOSITORIES = (
    ClaimRepository,
    SqlSessions,
    SqlLanes,
    SqlActivities,
    SqlRuns,
    SqlStatusBlocks,
    SqlSessionLog,
    SqlNotices,
    SqlClientEvents,
    SqlReplayCounts,
    JournalRepository,
    ChainRepository,
    TextRepository,
)


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, pool_size=4) as started:
        yield started


@dataclasses.dataclass
class OneProject:
    """The portfolio as coordination sees it here: every path of the organization's source is in its project."""

    project_id: uuid.UUID
    source_id: uuid.UUID

    async def project_of_path(self, org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> PathProject | None:
        return PathProject(self.project_id, POLICY)

    async def projects_of_paths(
        self, org_id: uuid.UUID, source_id: uuid.UUID, paths: Sequence[str]
    ) -> Mapping[str, PathProject]:
        found = {path: await self.project_of_path(org_id, source_id, path) for path in paths}
        return {path: project for path, project in found.items() if project is not None}

    async def project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> PathProject | None:
        return PathProject(project_id, POLICY)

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
        return frozenset({self.project_id})

    async def single_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        return self.source_id

    async def document_home(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, uri: str | None = None, provider_id: str | None = None
    ) -> DocumentHome | None:
        return None

    async def source(self, org_id: uuid.UUID, source_id: uuid.UUID) -> SourceInfo | None:
        return SourceInfo(source_id, "git", frozenset({self.project_id}), None)

    async def default_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        return self.source_id

    async def dataset_source(
        self, org_id: uuid.UUID, project_id: uuid.UUID, namespace: str, name: str
    ) -> uuid.UUID | None:
        return None


@dataclasses.dataclass
class Baton:
    org: Any
    ben: Principal
    sessions: SessionService
    claims: ClaimService
    hooks: HookService
    notes: HolderNotes

    async def unit[T](self, work: Callable[[], Awaitable[T]]) -> T:
        return await in_unit(TransactionSettings(self.org.id, self.org.member_id, "replay-after-outage"), work)

    async def claim(self, pattern: str) -> uuid.UUID:
        spec = ClaimSpec(kind=ResourceKind.PATH, source_id=self.org.source_id, patterns=(pattern,))
        return (await self.unit(lambda: self.claims.request(self.ben, spec))).claim.id

    async def found_by_path(self, path: str) -> list[str]:
        query = EntryQuery(project_id=self.org.project_id, path_key=path, type_prefixes=("conflict.after_outage",))
        page = await in_unit(
            TransactionSettings(self.org.id, self.org.member_id, "replay-after-outage"),
            lambda: ChainRepository().entries(self.org.id, query, PageRequest(limit=50)),
            read_only=True,
        )
        return [entry.payload["path"] for entry in page.items]


def principal_of(org: Any, member_id: uuid.UUID, *, session_id: uuid.UUID | None = None) -> Principal:
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK}),
        trust=TrustLevel.DEVICE_HOOK,
        surface=Surface.LOCAL,
        member_id=member_id,
        device_id=org.device_id if member_id == org.member_id else None,
        session_id=session_id,
        token_kind=(TokenKind.SESSION if session_id else TokenKind.DEVICE).value,
        org_role=OrgRole.MEMBER,
    )


async def another_members_session(baton: Any, org: Any) -> Principal:
    """Ben, with a live session in the project, written as the contention suite writes its contenders."""
    member, agent, session = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, display_name) VALUES ($1, $2, 'person', 'active', "
            "'Ben')",
            org.id,
            member,
        )
        await connection.execute(
            "INSERT INTO baton.agents (org_id, id, member_id, host_kind) VALUES ($1, $2, $3, 'codex')",
            org.id,
            agent,
            member,
        )
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, project_id, source_id, host_kind, liveness, "
            "trust, lease_end) VALUES ($1, $2, $3, $4, $5, $6, 'codex', 'heartbeat', 'device_hook', "
            "now() + interval '1 hour')",
            org.id,
            session,
            member,
            agent,
            org.project_id,
            org.source_id,
        )
    return principal_of(org, member, session_id=session)


async def baton_for(baton: Any, org: Any) -> Baton:
    clock = PostgresDatabaseClock()
    texts = TextRepository()
    journal = Journal(JournalRepository(), clock, reader=ChainRepository(), texts=texts, text_writer=texts)
    now = dt.datetime.now(dt.UTC)
    organization, _ = OrganizationRecord.found(
        org_id=org.id, slug=org.slug, name="Test organization", default_team_id=org.team_id, now=now
    )
    identity = Identity(organization, lambda: dt.datetime.now(dt.UTC))
    identity.known_agents[(org.member_id, "claude-code", "")] = Agent(
        org_id=org.id, id=org.agent_id, host_kind="claude-code", label="", created_at=now, member_id=org.member_id
    )
    identity.known_devices[org.device_id] = Device(
        org_id=org.id,
        id=org.device_id,
        kind=DeviceKind.LOCAL,
        name="ana-mbp",
        created_at=now,
        member_id=org.member_id,
        install_id_hash=bytes.fromhex(INSTALL),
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
    )
    repository = ClaimRepository()
    claims = ClaimService(
        repository, repository, SqlSessions(), OneProject(org.project_id, org.source_id), journal, FactBus(), clock
    )
    notes = HolderNotes()
    hooks = HookService(
        sessions,
        CoordinationApi(claims, repository, clock),
        journal,
        HolderLookup(identity, SqlSessions()),
        identity,
        SqlClientEvents(),
        Knowledge(),
        HookRecords(),
        Authors(),
        notes,
        clock,
        SqlReplayCounts(),
    )
    return Baton(org, await another_members_session(baton, org), sessions, claims, hooks, notes)


async def test_the_call_that_ended_the_outage_hides_no_claim_granted_meanwhile_and_its_conflict_is_found_by_path(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    """AC-390: A replay reports every claim granted during the outage, and one granted just before it."""
    world = await baton_for(baton, organization)
    device = principal_of(organization, organization.member_id)
    start = SessionStartRequest(
        host_kind="claude-code", host_session_id="ana", remote=f"github.com/{organization.slug}/repo", branch="main"
    )
    started = await world.unit(lambda: world.sessions.start(device, start))
    ana_session = started.session.id
    ana = principal_of(organization, organization.member_id, session_id=ana_session)

    async def live(seq: int) -> None:
        await world.unit(lambda: world.hooks.handle(ana, ana_session, event("turn.start", seq=seq)))

    await live(3)
    await world.claim("docs/**")  # granted while Ana was in contact
    await live(7)  # Ana's last contact before the outage
    meanwhile = await world.claim("src/**")  # granted during the outage
    await live(12)  # the call whose probe ended the outage reaches baton before the replay
    batch = replay_batch(ana_session, *offline_edit("docs/guide.md", 8), *offline_edit("src/a.py", 10), install=INSTALL)

    result = (await world.unit(lambda: world.hooks.replay(device, batch))).wire()

    assert result["conflicts_after_outage"] == [{"path": "src/a.py", "claims": [encode("clm", meanwhile)]}]
    assert await world.found_by_path("src/a.py") == ["src/a.py"]
    assert await world.found_by_path("docs/guide.md") == []


async def test_a_replay_split_over_three_calls_finds_in_its_last_call_the_claim_granted_during_the_outage(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    """The CLI sends at most 500 events per call (D367): each call marks the events it brings as replayed, so the
    next call of the same replay still counts the outage from the session's last live event."""
    world = await baton_for(baton, organization)
    device = principal_of(organization, organization.member_id)
    start = SessionStartRequest(
        host_kind="claude-code", host_session_id="ana", remote=f"github.com/{organization.slug}/repo", branch="main"
    )
    ana_session = (await world.unit(lambda: world.sessions.start(device, start))).session.id
    ana = principal_of(organization, organization.member_id, session_id=ana_session)
    await world.unit(lambda: world.hooks.handle(ana, ana_session, event("turn.start", seq=7)))  # the last contact
    meanwhile = await world.claim("src/**")  # granted during the outage

    async def replay(buffered: list[dict[str, object]]) -> list[dict[str, object]]:
        batch = replay_batch(ana_session, *buffered, install=INSTALL)
        return (await world.unit(lambda: world.hooks.replay(device, batch))).wire()["conflicts_after_outage"]

    found = [await replay(offline_edit(path, seq)) for path, seq in (("docs/a.md", 8), ("docs/b.md", 10))]
    found.append(await replay(offline_edit("src/a.py", 12)))

    assert found == [[], [], [{"path": "src/a.py", "claims": [encode("clm", meanwhile)]}]]
    assert await world.found_by_path("src/a.py") == ["src/a.py"]
    async with baton.transaction("baton_app", organization.id) as connection:
        rows = await connection.fetch(
            "SELECT client_seq, replayed FROM baton.client_events WHERE org_id = $1 AND session_id = $2 "
            "ORDER BY client_seq",
            organization.id,
            ana_session,
        )
    marks = [(row["client_seq"], row["replayed"]) for row in rows]
    assert marks == [(7, False)] + [(seq, True) for seq in range(8, 14)], "only the replayed events are marked"


async def test_a_split_replay_of_a_session_born_offline_finds_in_its_second_call_the_claim_granted_during_the_outage(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    """A session that started on Ana's laptop while baton was unreachable reaches baton only in its replay, and the CLI
    sends the second call as it buffered it, with no server session and no start: that call counts the outage from
    the start the first call kept in ``sessions.outage_from`` (D456, AC-426)."""
    world = await baton_for(baton, organization)
    device = principal_of(organization, organization.member_id)
    spec = ClaimSpec(kind=ResourceKind.PATH, source_id=organization.source_id, patterns=("src/**",))
    meanwhile = (await world.unit(lambda: world.claims.request(world.ben, spec))).claim
    assert meanwhile.granted_at is not None
    born = meanwhile.granted_at - dt.timedelta(minutes=10)  # on the laptop, before the grant
    edited = meanwhile.granted_at + dt.timedelta(seconds=1)
    start = born_offline_start(born, remote=f"github.com/{organization.slug}/repo")
    first = offline_batch(offline_session_edit("docs/a.md", 2, edited), start=start, install=INSTALL)
    created = (await world.unit(lambda: world.hooks.replay(device, first))).wire()["sessions"]
    second = offline_batch(offline_session_edit("src/a.py", 4, edited), install=INSTALL)

    result = (await world.unit(lambda: world.hooks.replay(device, second))).wire()

    assert result["sessions"] == created
    assert result["conflicts_after_outage"] == [{"path": "src/a.py", "claims": [encode("clm", meanwhile.id)]}]
    assert await world.found_by_path("src/a.py") == ["src/a.py"]
    async with baton.transaction("baton_app", organization.id) as connection:
        kept = await connection.fetchval(
            "SELECT outage_from FROM baton.sessions WHERE org_id = $1 AND id = $2",
            organization.id,
            decode(created[0]["session"], "ses"),
        )
    assert kept == born


async def test_the_second_call_of_a_split_replay_leaves_the_sessions_lease_as_the_first_call_set_it(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    """A replay never extends a session's lease (P15): the CLI's second call, with no start and no server session,
    acts in the session its first call created as it is, journaling no ``session.resumed``."""
    world = await baton_for(baton, organization)
    device = principal_of(organization, organization.member_id)
    async with baton.transaction("baton_app", organization.id) as connection:
        now = await connection.fetchval("SELECT now()")
    born = now - dt.timedelta(minutes=10)
    start = born_offline_start(born, remote=f"github.com/{organization.slug}/repo")
    first = offline_batch(offline_session_edit("docs/a.md", 2, born), start=start, install=INSTALL)
    created = (await world.unit(lambda: world.hooks.replay(device, first))).wire()["sessions"]
    session_id = decode(created[0]["session"], "ses")

    async def lease_and_resumes() -> tuple[dt.datetime, int]:
        async with baton.transaction("baton_app", organization.id) as connection:
            lease = await connection.fetchval(
                "SELECT lease_end FROM baton.sessions WHERE org_id = $1 AND id = $2", organization.id, session_id
            )
            resumes = await connection.fetchval(
                "SELECT count(*) FROM journal_entries WHERE org_id = $1 AND type = 'session.resumed'", organization.id
            )
        return lease, resumes

    before = await lease_and_resumes()
    second = offline_batch(offline_session_edit("src/a.py", 4, born), install=INSTALL)

    result = (await world.unit(lambda: world.hooks.replay(device, second))).wire()

    assert result["sessions"] == created
    assert await lease_and_resumes() == before
    assert before[1] == 0


async def test_a_session_born_offline_whose_start_time_is_in_whole_seconds_finds_the_claim_granted_meanwhile(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    """``client.time`` is an RFC 3339 date-time, so a buffered start written in whole seconds, as RFC 3339 allows, is
    the session's outage start on PostgreSQL too: the one call finds Ben's claim, and ``sessions.outage_from`` keeps
    that start (R8.12, D643)."""
    world = await baton_for(baton, organization)
    device = principal_of(organization, organization.member_id)
    spec = ClaimSpec(kind=ResourceKind.PATH, source_id=organization.source_id, patterns=("src/**",))
    meanwhile = (await world.unit(lambda: world.claims.request(world.ben, spec))).claim
    assert meanwhile.granted_at is not None
    born = (meanwhile.granted_at - dt.timedelta(minutes=10)).replace(microsecond=0)  # on the laptop, before the grant
    start = born_offline_start(born, remote=f"github.com/{organization.slug}/repo")
    start["client"] = {**cast(dict[str, object], start["client"]), "time": born.strftime("%Y-%m-%dT%H:%M:%SZ")}
    batch = offline_batch(offline_session_edit("src/a.py", 2, born), start=start, install=INSTALL)

    result = (await world.unit(lambda: world.hooks.replay(device, batch))).wire()

    assert result["conflicts_after_outage"] == [{"path": "src/a.py", "claims": [encode("clm", meanwhile.id)]}]
    async with baton.transaction("baton_app", organization.id) as connection:
        kept = await connection.fetchval(
            "SELECT outage_from FROM baton.sessions WHERE org_id = $1 AND id = $2",
            organization.id,
            decode(result["sessions"][0]["session"], "ses"),
        )
    assert kept == born


async def test_a_start_buffered_thirteen_days_ago_counts_the_outage_from_seven_days_before_the_replay(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    """AC-462 (in part: which edits are reported and who is told, after the replay outage fix; R8.12, D643, EC-179): a
    replay creates the session whose buffered start says 13 days ago, with an edit
    inside Cara's claim, granted 5 days ago, and one inside Ben's, granted 9 days ago; both are still held, as their
    sessions keep beating. The outage counts from 7 days before the replay: Cara's claim is met after the outage and
    she is told once, and Ben's is not reported. The grants are moved back by hand, since the database's clock runs
    on; the unit fakes cannot keep a claim live for days."""
    world = await baton_for(baton, organization)
    cara = await another_members_session(baton, organization)
    device = principal_of(organization, organization.member_id)

    async def claim(holder: Principal, pattern: str) -> uuid.UUID:
        spec = ClaimSpec(kind=ResourceKind.PATH, source_id=organization.source_id, patterns=(pattern,))
        return (await world.unit(lambda: world.claims.request(holder, spec))).claim.id

    french, german = await claim(cara, "interviews/fr-01.md"), await claim(world.ben, "interviews/de-01.md")
    async with baton.transaction("baton_app", organization.id) as connection:
        now = await connection.fetchval("SELECT now()")
        for claim_id, days in ((french, 5), (german, 9)):
            await connection.execute(
                "UPDATE baton.claims SET requested_at = now() - make_interval(days => $3), "
                "granted_at = now() - make_interval(days => $3) WHERE org_id = $1 AND id = $2",
                organization.id,
                claim_id,
                days,
            )
    start = born_offline_start(now - dt.timedelta(days=13), remote=f"github.com/{organization.slug}/repo")
    edits = [*offline_session_edit("interviews/fr-01.md", 2, now), *offline_session_edit("interviews/de-01.md", 4, now)]

    result = (
        await world.unit(lambda: world.hooks.replay(device, offline_batch(edits, start=start, install=INSTALL)))
    ).wire()

    assert result["conflicts_after_outage"] == [{"path": "interviews/fr-01.md", "claims": [encode("clm", french)]}]
    assert [(member, claim_id) for member, claim_id, _, _ in world.notes.told] == [(cara.member_id, french)]
    assert await world.found_by_path("interviews/de-01.md") == []
