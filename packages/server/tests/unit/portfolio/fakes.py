"""In-memory portfolio ports with the database's rules: version checks, unique keys, disjoint bindings."""

import copy
import dataclasses
import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from baton_server.journal.application.api import AsOf, Journal
from baton_server.portfolio.application.milestones import MilestoneNameTaken
from baton_server.portfolio.application.ports import (
    BoundProject,
    BoundSource,
    DuplicateRecord,
    InitiativeQuery,
    NoteFacts,
    PolicyDocument,
    ProjectAccessRow,
    ProjectQuery,
    SourceBindings,
)
from baton_server.portfolio.domain.access import ProjectGrant
from baton_server.portfolio.domain.corpus import AliasConflict, CorpusEntry, DocumentAlias
from baton_server.portfolio.domain.delivery import DeliveryPolicy
from baton_server.portfolio.domain.initiatives import Initiative, InitiativeContract, Risk, Workstream
from baton_server.portfolio.domain.milestones import Milestone, MilestoneState
from baton_server.portfolio.domain.notes import InitiativeSection, NoteSection, SectionName
from baton_server.portfolio.domain.policies import PolicyVersion
from baton_server.portfolio.domain.projects import Project
from baton_server.portfolio.domain.sources import Binding, BindingOverlap, Source, SourceKind, prefixes_overlap
from baton_server.shared.kernel.assignment import WorkLimits
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest, page_of
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import FixedClock


def _after[T](rows: list[T], page: PageRequest, key: object) -> list[T]:
    if page.after is None:
        return rows
    ids = [getattr(row, "id", None) for row in rows]
    if page.after.id is not None and page.after.id in ids:
        return rows[ids.index(page.after.id) + 1 :]
    return rows


class MemoryProjects:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Project] = {}
        self.locked: list[uuid.UUID] = []

    async def lock(self, org_id: uuid.UUID, project_id: uuid.UUID) -> None:
        self.locked.append(project_id)

    async def get(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Project | None:
        row = self.rows.get(project_id)
        return copy.deepcopy(row) if row and row.org_id == org_id else None

    async def get_by_key(self, org_id: uuid.UUID, key: str, *, moment: Any = None) -> Project | None:
        return next((copy.deepcopy(p) for p in self.rows.values() if p.org_id == org_id and p.key == key), None)

    async def add(self, project: Project) -> None:
        if any(p.org_id == project.org_id and p.key == project.key for p in self.rows.values()):
            raise DuplicateRecord("/key")
        self.rows[project.id] = copy.deepcopy(project)

    async def save(self, project: Project, *, based_on: int) -> None:
        stored = self.rows[project.id]
        if stored.version != based_on:
            raise StaleVersion(stored.version)
        self.rows[project.id] = copy.deepcopy(project)

    async def list(
        self, org_id: uuid.UUID, query: ProjectQuery, page: PageRequest, *, moment: Any = None
    ) -> Page[Project]:
        rows = sorted(
            (
                p
                for p in self.rows.values()
                if p.org_id == org_id
                and p.id in query.visible
                and (query.status is None or p.status is query.status)
                and (query.team_id is None or p.team_id == query.team_id)
                and (query.tag is None or query.tag in p.tags)
                and (query.text is None or query.text.lower() in (p.key + " " + p.name).lower())
            ),
            key=lambda p: (p.key, p.id),
        )
        rows = _after(rows, page, None)
        return page_of(rows[: page.limit + 1], page, lambda p: Cursor((p.key,), p.id))

    async def access_rows(self, org_id: uuid.UUID) -> Sequence[ProjectAccessRow]:
        return [
            ProjectAccessRow(p.id, p.team_id, p.visibility, p.status) for p in self.rows.values() if p.org_id == org_id
        ]

    async def many(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID], *, moment: Any = None
    ) -> Mapping[uuid.UUID, Project]:
        return {pid: copy.deepcopy(self.rows[pid]) for pid in project_ids if pid in self.rows}


class MemorySources:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Source] = {}

    async def get(self, org_id: uuid.UUID, source_id: uuid.UUID, *, moment: Any = None) -> Source | None:
        return self.rows.get(source_id)

    async def find(
        self, org_id: uuid.UUID, kind: SourceKind, normalized_url: str, *, moment: Any = None
    ) -> Source | None:
        return next(
            (s for s in self.rows.values() if (s.org_id, s.kind, s.normalized_url) == (org_id, kind, normalized_url)),
            None,
        )

    async def ensure(self, source: Source) -> Source:
        existing = await self.find(source.org_id, source.kind, source.normalized_url)
        if existing is not None:
            return existing
        self.rows[source.id] = source
        return source


class MemoryBindings:
    def __init__(self, sources: MemorySources, projects: MemoryProjects | None = None) -> None:
        self.rows: dict[uuid.UUID, Binding] = {}
        self._sources = sources
        self._projects = projects

    async def get(self, org_id: uuid.UUID, binding_id: uuid.UUID) -> Binding | None:
        return copy.deepcopy(self.rows.get(binding_id))

    async def live_for_project(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: Any = None
    ) -> Sequence[BoundSource]:
        return [
            BoundSource(copy.deepcopy(b), self._sources.rows[b.source_id])
            for b in sorted(self.rows.values(), key=lambda b: (b.created_at, b.id))
            if b.project_id == project_id and b.live
        ]

    async def live_for_source(
        self, org_id: uuid.UUID, source_id: uuid.UUID, *, moment: Any = None
    ) -> Sequence[Binding]:
        return [copy.deepcopy(b) for b in self.rows.values() if b.source_id == source_id and b.live]

    async def live_with_source(self, org_id: uuid.UUID, source_id: uuid.UUID) -> SourceBindings | None:
        source = self._sources.rows.get(source_id)
        if source is None:
            return None
        bindings = sorted(await self.live_for_source(org_id, source_id), key=lambda b: (b.path_prefix, b.id))
        stored = self._projects.rows if self._projects is not None else {}
        projects = {
            project.id: BoundProject(
                ProjectAccessRow(project.id, project.team_id, project.visibility, project.status), project.name
            )
            for binding in bindings
            if (project := stored.get(binding.project_id)) is not None
        }
        return SourceBindings(source, bindings, projects)

    async def add(self, binding: Binding) -> None:
        for other in self.rows.values():
            if (
                other.live
                and other.source_id == binding.source_id
                and prefixes_overlap(other.path_prefix, binding.path_prefix)
            ):
                raise BindingOverlap
        self.rows[binding.id] = copy.deepcopy(binding)

    async def save(self, binding: Binding) -> None:
        self.rows[binding.id] = copy.deepcopy(binding)


class MemoryGrants:
    def __init__(self) -> None:
        self.rows: dict[tuple[uuid.UUID, uuid.UUID], ProjectGrant] = {}

    async def for_project(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: Any = None
    ) -> Sequence[ProjectGrant]:
        return [g for (pid, _), g in self.rows.items() if pid == project_id]

    async def for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[ProjectGrant]:
        return [g for (_, mid), g in self.rows.items() if mid == member_id]

    async def get(self, org_id: uuid.UUID, project_id: uuid.UUID, member_id: uuid.UUID) -> ProjectGrant | None:
        return self.rows.get((project_id, member_id))

    async def put(self, grant: ProjectGrant) -> None:
        self.rows[(grant.project_id, grant.member_id)] = grant

    async def remove(self, org_id: uuid.UUID, project_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        return self.rows.pop((project_id, member_id), None) is not None


class MemoryNotes:
    """Sections by project and key; the four named kinds in their order, then those of kind other by first write."""

    def __init__(self) -> None:
        self.rows: dict[tuple[uuid.UUID, str], NoteSection] = {}

    async def sections(self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: Any = None) -> Sequence[NoteSection]:
        order = [name.value for name in SectionName]
        found = [copy.deepcopy(s) for (pid, _), s in self.rows.items() if pid == project_id]
        named = sorted((s for s in found if s.section.value in order), key=lambda s: order.index(s.section.value))
        return [*named, *(s for s in found if s.section.value not in order)]

    async def section(self, org_id: uuid.UUID, project_id: uuid.UUID, section: SectionName) -> NoteSection | None:
        return copy.deepcopy(self.rows.get((project_id, section.value)))

    async def add(self, section: NoteSection) -> None:
        key = (section.project_id, section.section.value)
        if key in self.rows:
            raise StaleVersion(self.rows[key].version)
        self.rows[key] = copy.deepcopy(section)

    async def save(self, section: NoteSection, *, based_on: int) -> None:
        key = (section.project_id, section.section.value)
        if self.rows[key].version != based_on:
            raise StaleVersion(self.rows[key].version)
        self.rows[key] = copy.deepcopy(section)


class MemoryInitiatives:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Initiative] = {}
        self.streams: dict[tuple[uuid.UUID, uuid.UUID], Workstream] = {}
        self.contract_rows: dict[uuid.UUID, InitiativeContract] = {}
        self.risk_rows: dict[uuid.UUID, Risk] = {}
        self.section_rows: dict[tuple[uuid.UUID, str], InitiativeSection] = {}
        self.locked: list[uuid.UUID] = []

    async def get(self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: Any = None) -> Initiative | None:
        return copy.deepcopy(self.rows.get(initiative_id))

    async def get_by_slug(self, org_id: uuid.UUID, slug: str) -> Initiative | None:
        return next((copy.deepcopy(i) for i in self.rows.values() if i.org_id == org_id and i.slug == slug), None)

    async def add(self, initiative: Initiative) -> None:
        if any(i.slug == initiative.slug for i in self.rows.values()):
            raise DuplicateRecord("/slug")
        self.rows[initiative.id] = copy.deepcopy(initiative)

    async def save(self, initiative: Initiative, *, based_on: int) -> None:
        if self.rows[initiative.id].version != based_on:
            raise StaleVersion(self.rows[initiative.id].version)
        self.rows[initiative.id] = copy.deepcopy(initiative)

    async def list(
        self, org_id: uuid.UUID, query: InitiativeQuery, page: PageRequest, *, moment: Any = None
    ) -> Page[Initiative]:
        def visible(initiative: Initiative) -> bool:
            members = [w.project_id for (iid, _), w in self.streams.items() if iid == initiative.id and w.member]
            return any(pid in query.visible for pid in members) and (
                query.project_id is None or query.project_id in members
            )

        rows = sorted(
            (
                copy.deepcopy(i)
                for i in self.rows.values()
                if visible(i) and (query.status is None or i.status.value == query.status)
            ),
            key=lambda i: (i.slug, i.id),
        )
        return page_of(_after(rows, page, None)[: page.limit + 1], page, lambda i: Cursor((i.slug,), i.id))

    async def workstreams(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: Any = None
    ) -> Sequence[Workstream]:
        rows = [copy.deepcopy(w) for (iid, _), w in self.streams.items() if iid == initiative_id]
        return sorted(rows, key=lambda w: w.joined_at)

    async def workstream(self, org_id: uuid.UUID, initiative_id: uuid.UUID, project_id: uuid.UUID) -> Workstream | None:
        return copy.deepcopy(self.streams.get((initiative_id, project_id)))

    async def add_workstream(self, workstream: Workstream) -> None:
        self.streams[(workstream.initiative_id, workstream.project_id)] = copy.deepcopy(workstream)

    async def save_workstream(self, workstream: Workstream, *, based_on: int) -> None:
        key = (workstream.initiative_id, workstream.project_id)
        if self.streams[key].version != based_on:
            raise StaleVersion(self.streams[key].version)
        self.streams[key] = copy.deepcopy(workstream)

    async def memberships(self, org_id: uuid.UUID) -> Sequence[tuple[uuid.UUID, uuid.UUID]]:
        return [(iid, pid) for (iid, pid), w in self.streams.items() if w.member]

    async def lock(self, org_id: uuid.UUID, initiative_id: uuid.UUID) -> None:
        self.locked.append(initiative_id)

    async def sections(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: Any = None
    ) -> Sequence[InitiativeSection]:
        """Decisions and gotchas, links, then those of kind other in the order they were first written."""
        order = [SectionName.DECISIONS_GOTCHAS.value, SectionName.LINKS.value]
        found = [copy.deepcopy(s) for (iid, _), s in self.section_rows.items() if iid == initiative_id]
        named = sorted((s for s in found if s.section.value in order), key=lambda s: order.index(s.section.value))
        return [*named, *(s for s in found if s.section.value not in order)]

    async def add_section(self, section: InitiativeSection) -> None:
        key = (section.initiative_id, section.section.value)
        if key in self.section_rows:
            raise StaleVersion(self.section_rows[key].version)
        self.section_rows[key] = copy.deepcopy(section)

    async def save_section(self, section: InitiativeSection, *, based_on: int) -> None:
        key = (section.initiative_id, section.section.value)
        if self.section_rows[key].version != based_on:
            raise StaleVersion(self.section_rows[key].version)
        self.section_rows[key] = copy.deepcopy(section)

    async def initiatives_of_project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[uuid.UUID]:
        return [iid for (iid, pid), w in self.streams.items() if pid == project_id and w.member]

    async def contracts(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: Any = None
    ) -> Sequence[InitiativeContract]:
        return [copy.deepcopy(c) for c in self.contract_rows.values() if c.initiative_id == initiative_id]

    async def contract(self, org_id: uuid.UUID, contract_id: uuid.UUID) -> InitiativeContract | None:
        return copy.deepcopy(self.contract_rows.get(contract_id))

    async def add_contract(self, contract: InitiativeContract) -> None:
        self.contract_rows[contract.id] = copy.deepcopy(contract)

    async def save_contract(self, contract: InitiativeContract, *, based_on: int) -> None:
        if self.contract_rows[contract.id].version != based_on:
            raise StaleVersion(self.contract_rows[contract.id].version)
        self.contract_rows[contract.id] = copy.deepcopy(contract)

    async def risks(self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: Any = None) -> Sequence[Risk]:
        return [copy.deepcopy(r) for r in self.risk_rows.values() if r.initiative_id == initiative_id]

    async def risk(self, org_id: uuid.UUID, risk_id: uuid.UUID) -> Risk | None:
        return copy.deepcopy(self.risk_rows.get(risk_id))

    async def add_risk(self, risk: Risk) -> None:
        self.risk_rows[risk.id] = copy.deepcopy(risk)

    async def save_risk(self, risk: Risk, *, based_on: int) -> None:
        if self.risk_rows[risk.id].version != based_on:
            raise StaleVersion(self.risk_rows[risk.id].version)
        self.risk_rows[risk.id] = copy.deepcopy(risk)


class MemoryPolicies:
    def __init__(self) -> None:
        self.rows: list[PolicyVersion] = []

    async def current(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, *, moment: Any = None
    ) -> PolicyVersion | None:
        mine = [v for v in self.rows if v.project_id == project_id]
        return max(mine, key=lambda v: v.version, default=None)

    async def current_documents(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None
    ) -> tuple[PolicyDocument | None, PolicyDocument | None]:
        defaults = await self.current(org_id, None)
        overrides = await self.current(org_id, project_id) if project_id is not None else None
        return (
            PolicyDocument(defaults.version, defaults.document) if defaults is not None else None,
            PolicyDocument(overrides.version, overrides.document) if overrides is not None else None,
        )

    async def add(self, version: PolicyVersion) -> None:
        if any(v.project_id == version.project_id and v.version == version.version for v in self.rows):
            current = await self.current(version.org_id, version.project_id)
            raise StaleVersion(current.version if current else 1)
        self.rows.append(version)

    async def versions(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, page: PageRequest, *, moment: Any = None
    ) -> Page[PolicyVersion]:
        mine = sorted((v for v in self.rows if v.project_id == project_id), key=lambda v: -v.version)
        if page.after is not None:
            mine = [v for v in mine if v.version < int(page.after.sort_key or 0)]
        return page_of(mine[: page.limit + 1], page, lambda v: Cursor((v.version,), v.id or uuid.UUID(int=0)))


class MemoryDeliveryPolicies:
    def __init__(self) -> None:
        self.rows: list[DeliveryPolicy] = []

    async def current(
        self,
        org_id: uuid.UUID,
        *,
        project_id: uuid.UUID | None = None,
        initiative_id: uuid.UUID | None = None,
        moment: Any = None,
    ) -> DeliveryPolicy | None:
        mine = [p for p in self.rows if p.project_id == project_id and p.initiative_id == initiative_id]
        return max(mine, key=lambda p: p.version, default=None)

    async def add(self, policy: DeliveryPolicy) -> None:
        current = await self.current(policy.org_id, project_id=policy.project_id, initiative_id=policy.initiative_id)
        if current is not None and current.version >= policy.version:
            raise StaleVersion(current.version)
        self.rows.append(policy)


@dataclasses.dataclass(frozen=True)
class Person:
    id: uuid.UUID
    display_name: str
    handle: str
    former: bool = False


@dataclasses.dataclass(frozen=True)
class AgentRow:
    id: uuid.UUID
    member_id: uuid.UUID | None
    capabilities: tuple[str, ...] = ()
    capacity: int = 3
    host_kind: str = "claude-cowork"
    label: str = ""


@dataclasses.dataclass(frozen=True)
class AwayRow:
    away: bool
    until: dt.date | None
    next: tuple[dt.date, dt.date] | None = None


@dataclasses.dataclass(frozen=True)
class WorkFactsRow:
    capacity: int
    capabilities: tuple[str, ...]
    availability: AwayRow


@dataclasses.dataclass(frozen=True)
class OrganizationRow:
    time_zone: str | None


class FakeDirectory:
    """Members and teams as the identity context answers them."""

    def __init__(self) -> None:
        self.people: dict[uuid.UUID, Person] = {}
        self.memberships: dict[uuid.UUID, dict[uuid.UUID, str]] = {}
        self.teams: dict[uuid.UUID, str] = {}
        self.reads: list[str] = []
        """The name of each read of members' teams (``teams_of``, ``team_roles``), in order."""
        self.default: uuid.UUID | None = None
        self.agent_rows: dict[uuid.UUID, AgentRow] = {}
        self.capacities: dict[uuid.UUID, int] = {}
        self.kept: dict[int, dict[uuid.UUID, int]] = {}
        """Capacities of people and agents by member or agent id, kept at a journal position (``keep``)."""
        self.capabilities: dict[uuid.UUID, tuple[str, ...]] = {}
        self.away_until: dict[uuid.UUID, dt.date] = {}
        self.limits = WorkLimits()
        self.time_zone: str | None = None

    def person(self, member_id: uuid.UUID, name: str) -> None:
        self.people[member_id] = Person(member_id, name, name.lower())

    def join(self, member_id: uuid.UUID, team_id: uuid.UUID, role: str) -> None:
        self.memberships.setdefault(member_id, {})[team_id] = role

    async def members(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Person]:
        return {mid: self.people[mid] for mid in member_ids if mid in self.people}

    async def teams_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Mapping[uuid.UUID, str]:
        self.reads.append("teams_of")
        return dict(self.memberships.get(member_id, {}))

    async def team_members(
        self, org_id: uuid.UUID, team_id: uuid.UUID, *, working: bool = False
    ) -> Sequence[uuid.UUID]:
        """With ``working``, only the leads and members: a team viewer does none of the team's work."""
        return [
            mid
            for mid, teams in self.memberships.items()
            if team_id in teams and not (working and teams[team_id] == "viewer")
        ]

    async def team_roles(
        self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Mapping[uuid.UUID, str]]:
        self.reads.append("team_roles")
        found: dict[uuid.UUID, dict[uuid.UUID, str]] = {}
        for member_id, teams in self.memberships.items():
            for team_id, role in teams.items():
                if team_id in team_ids:
                    found.setdefault(team_id, {})[member_id] = role
        return found

    async def default_team(self, org_id: uuid.UUID) -> uuid.UUID:
        assert self.default is not None
        return self.default

    async def team_names(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return {tid: self.teams[tid] for tid in team_ids if tid in self.teams}

    def agent(
        self,
        agent_id: uuid.UUID,
        member_id: uuid.UUID,
        *,
        capabilities: tuple[str, ...] = (),
        capacity: int = 3,
        host_kind: str = "claude-cowork",
        label: str = "",
    ) -> None:
        self.agent_rows[agent_id] = AgentRow(agent_id, member_id, capabilities, capacity, host_kind, label)

    def keep(self, position: int) -> None:
        """Keep each person's and agent's capacity as they stand at journal ``position``, as the history tables do."""
        kept = {mid: self.capacities.get(mid, 5) for mid, person in self.people.items() if not person.former}
        kept.update({aid: row.capacity for aid, row in self.agent_rows.items()})
        self.kept[position] = kept

    async def capacities_as_of(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, moment: AsOf
    ) -> Mapping[uuid.UUID, int]:
        """The capacities kept at the latest position at or before ``moment``'s; nothing before the first."""
        kept = [position for position in self.kept if position <= moment.position]
        then = self.kept[max(kept)] if kept else {}
        wanted = set(member_ids) | {a.id for a in self.agent_rows.values() if a.member_id in member_ids}
        return {key: capacity for key, capacity in then.items() if key in wanted}

    def away(self, member_id: uuid.UUID, until: dt.date) -> None:
        self.away_until[member_id] = until

    async def agents(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, AgentRow]:
        return {aid: self.agent_rows[aid] for aid in agent_ids if aid in self.agent_rows}

    async def agents_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[uuid.UUID]:
        return [a.id for a in self.agent_rows.values() if a.member_id == member_id]

    async def agent_members(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, uuid.UUID]:
        found: dict[uuid.UUID, uuid.UUID] = {}
        for aid in agent_ids:
            row = self.agent_rows.get(aid)
            if row is not None and row.member_id is not None:
                found[aid] = row.member_id
        return found

    async def work_facts(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, WorkFactsRow]:
        return {
            mid: WorkFactsRow(
                self.capacities.get(mid, 5),
                self.capabilities.get(mid, ()),
                AwayRow(mid in self.away_until, self.away_until.get(mid)),
            )
            for mid in member_ids
            if mid in self.people and not self.people[mid].former
        }

    async def work_limits(self, org_id: uuid.UUID) -> WorkLimits:
        return self.limits

    async def organization(self, org_id: uuid.UUID) -> OrganizationRow:
        return OrganizationRow(self.time_zone)


class FixedNoteFacts:
    def __init__(self) -> None:
        self.facts = NoteFacts(open_items=0, now_items=0, live_sessions=0, active_claims=0)

    async def note_facts(self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: Any = None) -> NoteFacts:
        return self.facts


def journal() -> tuple[Journal, MemoryJournal, FixedClock]:
    memory = MemoryJournal()
    clock = FixedClock()
    return Journal(memory, clock, reader=memory, texts=memory, text_writer=memory), memory, clock


class MemoryCorpus:
    """``corpus_entries`` and the source's ``corpus_version``: never deleted, versions taken one at a time."""

    def __init__(self, sources: MemorySources) -> None:
        self.rows: dict[uuid.UUID, CorpusEntry] = {}
        self._sources = sources

    async def advance_version(self, org_id: uuid.UUID, source_id: uuid.UUID) -> int:
        source = self._sources.rows[source_id]
        assert source.corpus_version is not None, "only a corpus has a version"
        self._sources.rows[source_id] = dataclasses.replace(source, corpus_version=source.corpus_version + 1)
        return source.corpus_version + 1

    async def get(self, org_id: uuid.UUID, entry_id: uuid.UUID) -> CorpusEntry | None:
        return copy.deepcopy(self.rows.get(entry_id))

    async def add(self, entry: CorpusEntry) -> None:
        self.rows[entry.id] = copy.deepcopy(entry)

    async def save(self, entry: CorpusEntry) -> None:
        self.rows[entry.id] = copy.deepcopy(entry)

    async def entries(
        self, org_id: uuid.UUID, source_id: uuid.UUID, version: int, page: PageRequest
    ) -> Page[CorpusEntry]:
        rows = sorted(
            (
                e
                for e in self.rows.values()
                if e.source_id == source_id
                and e.added_in_version <= version
                and (e.removed_in_version is None or e.removed_in_version > version)
            ),
            key=lambda e: (e.added_at, e.id),
        )
        rows = _after(rows, page, None)
        return page_of([copy.deepcopy(e) for e in rows[: page.limit + 1]], page, lambda e: Cursor(None, e.id))


class MemoryAliases:
    """``document_aliases``: one provider id per URI key of a source."""

    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, DocumentAlias] = {}

    async def by_uri(self, org_id: uuid.UUID, source_id: uuid.UUID, uri_key: str) -> DocumentAlias | None:
        return next((a for a in self.rows.values() if (a.source_id, a.uri_key) == (source_id, uri_key)), None)

    async def by_provider_id(
        self, org_id: uuid.UUID, source_ids: Collection[uuid.UUID], provider_id: str
    ) -> DocumentAlias | None:
        found = sorted(
            (a for a in self.rows.values() if a.source_id in source_ids and a.provider_id == provider_id),
            key=lambda a: (a.created_at, a.id),
        )
        return found[0] if found else None

    async def add(self, alias: DocumentAlias) -> None:
        if await self.by_uri(alias.org_id, alias.source_id, alias.uri_key) is not None:
            raise AliasConflict
        self.rows[alias.id] = alias

    async def list(
        self, org_id: uuid.UUID, source_id: uuid.UUID, page: PageRequest, *, moment: Any = None
    ) -> Page[DocumentAlias]:
        rows = sorted((a for a in self.rows.values() if a.source_id == source_id), key=lambda a: (a.created_at, a.id))
        rows = _after(rows, page, None)
        return page_of(rows[: page.limit + 1], page, lambda a: Cursor(None, a.id))


class MemoryMilestones:
    """``milestones`` with its rules: one name per project after NFC, versioned saves, the next open by due date."""

    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Milestone] = {}

    async def get(self, org_id: uuid.UUID, milestone_id: uuid.UUID) -> Milestone | None:
        return copy.deepcopy(self.rows.get(milestone_id))

    async def many(self, org_id: uuid.UUID, milestone_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Milestone]:
        return {mid: copy.deepcopy(self.rows[mid]) for mid in milestone_ids if mid in self.rows}

    def _taken(self, milestone: Milestone) -> bool:
        return any(
            m.id != milestone.id and (m.project_id, m.name) == (milestone.project_id, milestone.name)
            for m in self.rows.values()
        )

    async def add(self, milestone: Milestone) -> None:
        if self._taken(milestone):
            raise MilestoneNameTaken
        self.rows[milestone.id] = copy.deepcopy(milestone)

    async def save(self, milestone: Milestone, *, based_on: int) -> None:
        if self.rows[milestone.id].version != based_on:
            raise StaleVersion(self.rows[milestone.id].version)
        if self._taken(milestone):
            raise MilestoneNameTaken
        self.rows[milestone.id] = copy.deepcopy(milestone)

    def _ordered(self, project_id: uuid.UUID) -> list[Milestone]:
        found = [m for m in self.rows.values() if m.project_id == project_id]
        return sorted(found, key=lambda m: (m.due_date is None, m.due_date or dt.date.min, m.name, m.id))

    async def list(
        self, org_id: uuid.UUID, project_id: uuid.UUID, state: MilestoneState | None, page: PageRequest
    ) -> Page[Milestone]:
        rows = [copy.deepcopy(m) for m in self._ordered(project_id) if state is None or m.state is state]
        rows = _after(rows, page, None)
        return page_of(rows[: page.limit + 1], page, lambda m: Cursor(None, m.id))

    async def by_name(self, org_id: uuid.UUID, project_id: uuid.UUID, name: str) -> Milestone | None:
        return next(
            (copy.deepcopy(m) for m in self.rows.values() if (m.project_id, m.name) == (project_id, name)), None
        )

    async def count(self, org_id: uuid.UUID, project_id: uuid.UUID) -> int:
        return sum(1 for m in self.rows.values() if m.project_id == project_id)

    async def next_open(self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Milestone]:
        found: dict[uuid.UUID, Milestone] = {}
        for project_id in project_ids:
            first = next((m for m in self._ordered(project_id) if m.state is MilestoneState.OPEN), None)
            if first is not None:
                found[project_id] = copy.deepcopy(first)
        return found


class MemoryProjectHistory:
    """The history table of projects: ``take(position)`` keeps their state at that journal position; a read as of a
    moment answers the latest state kept at or before it (nothing before the first)."""

    def __init__(self, projects: MemoryProjects) -> None:
        self._projects = projects
        self._kept: dict[int, dict[uuid.UUID, Project]] = {}

    def take(self, position: int) -> None:
        self._kept[position] = copy.deepcopy(self._projects.rows)

    async def get(self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf) -> Project | None:
        kept = [position for position in self._kept if position <= moment.position]
        return copy.deepcopy(self._kept[max(kept)].get(project_id)) if kept else None


class MemoryMilestoneHistory:
    """The history table of milestones, kept as ``MemoryProjectHistory`` keeps projects."""

    def __init__(self, milestones: MemoryMilestones) -> None:
        self._milestones = milestones
        self._kept: dict[int, MemoryMilestones] = {}

    def take(self, position: int) -> None:
        kept = MemoryMilestones()
        kept.rows = copy.deepcopy(self._milestones.rows)
        self._kept[position] = kept

    def _at(self, moment: AsOf) -> MemoryMilestones:
        kept = [position for position in self._kept if position <= moment.position]
        return self._kept[max(kept)] if kept else MemoryMilestones()

    async def get(self, org_id: uuid.UUID, milestone_id: uuid.UUID, *, moment: AsOf) -> Milestone | None:
        return await self._at(moment).get(org_id, milestone_id)

    async def list(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        state: MilestoneState | None,
        page: PageRequest,
        *,
        moment: AsOf,
    ) -> Page[Milestone]:
        return await self._at(moment).list(org_id, project_id, state, page)

    async def next_open(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID], *, moment: AsOf
    ) -> Mapping[uuid.UUID, Milestone]:
        return await self._at(moment).next_open(org_id, project_ids)
