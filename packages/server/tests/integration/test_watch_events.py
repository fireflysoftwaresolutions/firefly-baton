"""postWatchEvents on PostgreSQL 17 with row-level security (ADR 0039 decision 4, R47.2, R47.3, AC-219): the watch
service on coordination's claim repository, the journal's repositories and the watch's client sequences; the
portfolio, the device's sessions and the holder's notices as in-memory ports.

What the unit tests cannot show: another member's claim on the folder's file is found by coordination's real
candidate query; ``watch.observed`` and ``claim.conflict_observed`` are appended to the project's chain with trust
``device_watch`` and found by path through ``journal_paths``; a replay of the same batch writes nothing again; the
holder is told once while another member keeps saving inside the claim, whichever server instance answers each
call; and a device whose data folder was reset, numbering again from the clock in milliseconds, is recorded.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Mapping, Sequence
from typing import Any, cast

import pytest
from pyfly.container import Provider
from pyfly.context import ApplicationContext

from baton_protocol.ids import encode
from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.coordination.application.api import CoordinationApi
from baton_server.coordination.application.claims import ClaimService, ClaimSpec
from baton_server.coordination.application.ports import DocumentHome, PathProject, SourceInfo
from baton_server.coordination.application.views import ClaimViews
from baton_server.coordination.domain.claims import ResourceKind
from baton_server.coordination.domain.policy import CoordinationPolicy
from baton_server.execution.adapters.persistence.execution import SqlSessions
from baton_server.integration.watch.adapters.persistence.sequences import SqlWatchSequences
from baton_server.integration.watch.gateways import CoordinationEditConflicts
from baton_server.integration.watch.ports import WatchedFolder
from baton_server.integration.watch.service import WatchService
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
from packages.server.tests.unit.coordination.fakes import MemoryItems
from packages.server.tests.unit.watch.fakes import Notices, Sessions
from packages.server.tests.web.support import FakeReferences

POLICY = CoordinationPolicy()
REPOSITORIES = (ClaimRepository, SqlSessions, SqlWatchSequences, JournalRepository, ChainRepository, TextRepository)


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, pool_size=4) as started:
        yield started


@dataclasses.dataclass
class SharedFolder:
    """The portfolio as coordination and the watch see it: the organization's folder source in its one project."""

    project_id: uuid.UUID
    source_id: uuid.UUID

    async def project_of_path(self, org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> PathProject | None:
        return PathProject(self.project_id, POLICY, source_kind="folder")

    async def projects_of_paths(
        self, org_id: uuid.UUID, source_id: uuid.UUID, paths: Sequence[str]
    ) -> Mapping[str, PathProject]:
        found = {path: await self.project_of_path(org_id, source_id, path) for path in paths}
        return {path: project for path, project in found.items() if project is not None}

    async def project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> PathProject | None:
        return PathProject(project_id, POLICY, source_kind="folder")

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
        return SourceInfo(source_id, "folder", frozenset({self.project_id}), None)

    async def default_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        return self.source_id

    async def dataset_source(
        self, org_id: uuid.UUID, project_id: uuid.UUID, namespace: str, name: str
    ) -> uuid.UUID | None:
        return None  # a folder binds no dataset

    # The watch's WatchedSources
    async def folder_of(self, org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> WatchedFolder | None:
        return WatchedFolder(self.project_id, "folder", archived=False) if source_id == self.source_id else None

    async def roles(self, principal: Principal) -> Mapping[uuid.UUID, ProjectRole]:
        return {self.project_id: ProjectRole.CONTRIBUTOR}

    async def case_sensitive(self, org_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        return False


class Bean[T]:
    """``Provider[T]`` as the container hands it to a lazy dependency."""

    def __init__(self, bean: T) -> None:
        self._bean = bean

    def get(self) -> T:
        return self._bean


def principal_of(org: Any, member_id: uuid.UUID, *, session_id: uuid.UUID | None = None) -> Principal:
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK}),
        trust=TrustLevel.DEVICE_HOOK,
        surface=Surface.LOCAL,
        member_id=member_id,
        device_id=org.device_id if session_id is None else None,
        session_id=session_id,
        token_kind="session" if session_id else "device",
        org_role=OrgRole.MEMBER,
    )


async def folder_and_ben(baton: Any, org: Any) -> tuple[uuid.UUID, Principal]:
    """A synced folder source of the project, and Ben with a live Claude Code session in it."""
    folder, member, agent, session = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.sources (org_id, id, kind, normalized_url, display_url) "
            "VALUES ($1, $2, 'folder', $3, $3)",
            org.id,
            folder,
            f"folder:marketing-share-{org.slug}",
        )
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, display_name) VALUES ($1, $2, 'person', 'active', "
            "'Ben')",
            org.id,
            member,
        )
        await connection.execute(
            "INSERT INTO baton.agents (org_id, id, member_id, host_kind) VALUES ($1, $2, $3, 'claude-code')",
            org.id,
            agent,
            member,
        )
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, project_id, source_id, host_kind, liveness, "
            "trust, lease_end) VALUES ($1, $2, $3, $4, $5, $6, 'claude-code', 'heartbeat', 'device_hook', "
            "now() + interval '1 hour')",
            org.id,
            session,
            member,
            agent,
            org.project_id,
            folder,
        )
    return folder, principal_of(org, member, session_id=session)


@dataclasses.dataclass
class Baton:
    org: Any
    folder: uuid.UUID
    ben: Principal
    claims: ClaimService
    watch: WatchService
    notices: Notices
    replica: Callable[[], WatchService]
    """A new watch service on the same database and notices: another server instance, or this one restarted."""

    async def unit[T](self, work: Callable[[], Awaitable[T]]) -> T:
        return await in_unit(TransactionSettings(self.org.id, self.org.member_id, "watch"), work)

    async def claim(self, pattern: str) -> uuid.UUID:
        spec = ClaimSpec(kind=ResourceKind.PATH, source_id=self.folder, patterns=(pattern,))
        return (await self.unit(lambda: self.claims.request(self.ben, spec))).claim.id

    async def observe(
        self, device: Principal, *observations: dict[str, Any], watch: WatchService | None = None
    ) -> dict[str, Any]:
        batch = {"observations": list(observations)}
        serving = watch or self.watch
        return (await self.unit(lambda: serving.observe(device, batch))).wire()

    async def entries(self, path: str, prefix: str) -> list[Any]:
        query = EntryQuery(project_id=self.org.project_id, path_key=path, type_prefixes=(prefix,))
        page = await in_unit(
            TransactionSettings(self.org.id, self.org.member_id, "watch"),
            lambda: ChainRepository().entries(self.org.id, query, PageRequest(limit=50)),
            read_only=True,
        )
        return list(page.items)


async def baton_for(baton: Any, org: Any) -> Baton:
    clock = PostgresDatabaseClock()
    texts = TextRepository()
    journal = Journal(JournalRepository(), clock, reader=ChainRepository(), texts=texts, text_writer=texts)
    folder, ben = await folder_and_ben(baton, org)
    portfolio = SharedFolder(org.project_id, folder)
    repository = ClaimRepository()
    claims = ClaimService(repository, repository, SqlSessions(), portfolio, journal, FactBus(), clock)
    views = ClaimViews(FakeReferences(), repository, MemoryItems(), clock, projects=portfolio)
    api = CoordinationApi(claims, repository, clock, views=cast("Provider[ClaimViews]", Bean(views)))
    notices = Notices()

    def replica() -> WatchService:
        conflicts = CoordinationEditConflicts(cast("Provider[CoordinationApi]", Bean(api)))
        return WatchService(SqlWatchSequences(), portfolio, conflicts, Sessions(), notices, journal, clock)

    return Baton(org, folder, ben, claims, replica(), notices, replica)


def saved(folder: uuid.UUID, seq: int, path: str) -> dict[str, Any]:
    return {
        "client_seq": seq,
        "source": encode("src", folder),
        "event": "saved",
        "path": path,
        "content_hash": "3b18e512dba79e4c8300dd08aeb37f8e728b8dad",
        "size": 48_213,
        "signal": "unattributed",
    }


async def test_a_save_inside_another_members_claim_is_answered_recorded_and_found_by_path(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    world = await baton_for(baton, organization)
    held = await world.claim("pricing/**")
    ana = principal_of(organization, organization.member_id)

    answer = await world.observe(ana, saved(world.folder, 1, "pricing/eu.xlsx"))

    (conflict,) = answer["conflicts"]
    assert (answer["accepted"], conflict["conflict"]["claim"], conflict["conflict"]["patterns"]) == (
        1,
        encode("clm", held),
        ["pricing/**"],
    )
    (observed,) = await world.entries("pricing/eu.xlsx", "watch.observed")
    assert (observed.attribution.trust, observed.attribution.member_id, observed.attribution.device_id) == (
        TrustLevel.DEVICE_WATCH,
        organization.member_id,
        organization.device_id,
    )
    assert observed.payload["content_hash"] == "3b18e512dba79e4c8300dd08aeb37f8e728b8dad"
    async with baton.transaction("baton_app", organization.id) as connection:
        recorded = await connection.fetch(
            "SELECT type, trust, subject_id FROM baton.journal_entries "
            "WHERE org_id = $1 AND type LIKE 'claim.conflict%'",
            organization.id,
        )
    assert [(row["type"], row["trust"], row["subject_id"]) for row in recorded] == [
        ("claim.conflict_observed", "device_watch", str(held))
    ]
    assert [(member, claim) for member, claim, *_ in world.notices.members] == [(world.ben.member_id, held)]


async def test_a_replayed_batch_writes_nothing_again(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    world = await baton_for(baton, organization)
    ana = principal_of(organization, organization.member_id)
    batch = [saved(world.folder, seq, f"notes/n{seq}.md") for seq in (1, 2, 3)]
    first = await world.observe(ana, *batch)
    again = await world.observe(ana, *batch)
    assert (first["accepted"], again["accepted"], again["duplicates"]) == (3, 0, 3)
    async with baton.transaction("baton_app", organization.id) as connection:
        count = await connection.fetchval(
            "SELECT count(*) FROM baton.journal_entries WHERE org_id = $1 AND type = 'watch.observed'", organization.id
        )
    assert count == 3


async def test_the_members_own_session_claim_is_not_a_conflict_of_their_device(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    world = await baton_for(baton, organization)
    await world.claim("drafts/**")
    bens_device = principal_of(organization, cast("uuid.UUID", world.ben.member_id))
    answer = await world.observe(bens_device, saved(world.folder, 1, "drafts/a.md"))
    assert (answer["accepted"], answer["conflicts"]) == (1, [])


async def test_thirty_autosaves_inside_a_claim_tell_its_holder_once_across_server_instances(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    world = await baton_for(baton, organization)
    held = await world.claim("pricing/**")
    ana = principal_of(organization, organization.member_id)
    answers = [
        await world.observe(ana, saved(world.folder, seq, "pricing/eu.xlsx"), watch=world.replica())
        for seq in range(1, 31)
    ]
    assert [len(answer["conflicts"]) for answer in answers] == [1] * 30
    async with baton.transaction("baton_app", organization.id) as connection:
        recorded = await connection.fetchval(
            "SELECT count(*) FROM baton.journal_entries WHERE org_id = $1 AND type = 'claim.conflict_observed' "
            "AND subject_id = $2 AND member_id = $3",
            organization.id,
            str(held),
            organization.member_id,
        )
    assert recorded == 30
    assert [(member, claim) for member, claim, *_ in world.notices.members] == [(world.ben.member_id, held)]
    assert [(session, claim) for session, claim, *_ in world.notices.sessions] == [(world.ben.session_id, held)]


async def test_a_device_whose_data_folder_was_reset_is_recorded_from_its_clock_seeded_sequence(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    world = await baton_for(baton, organization)
    ana = principal_of(organization, organization.member_id)
    before = [saved(world.folder, seq, f"notes/n{seq}.md") for seq in (1, 2, 3)]
    assert (await world.observe(ana, *before))["accepted"] == 3
    restarted = [saved(world.folder, seq, f"notes/n{seq}.md") for seq in (1, 2)]
    assert (await world.observe(ana, *restarted))["duplicates"] == 2  # why a reset counter must not start at 1
    seeded = 1_766_456_789_123  # the clock in milliseconds on 2026-12-23, as the client seeds a new counter
    batch = [saved(world.folder, seeded + offset, f"notes/n{offset + 1}.md") for offset in range(3)]
    answer = await world.observe(ana, *batch)
    assert (answer["accepted"], answer["duplicates"]) == (3, 0)
    async with baton.transaction("baton_app", organization.id) as connection:
        rows = await connection.fetch(
            "SELECT client_seq FROM baton.journal_entries WHERE org_id = $1 AND type = 'watch.observed' "
            "ORDER BY client_seq",
            organization.id,
        )
    assert [row["client_seq"] for row in rows] == [1, 2, 3, seeded, seeded + 1, seeded + 2]
