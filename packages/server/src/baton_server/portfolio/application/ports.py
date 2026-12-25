"""Ports of the portfolio context (layout.md, "Ports per aggregate").

The Database engineer implements the repositories in ``portfolio/adapters/persistence``; the identity context's
``IdentityApi`` satisfies ``Directory``. Every method runs in the unit of work the caller opened (the web layer or a
job), takes the organization explicitly and returns domain objects whose free texts are ``TextField`` values with
their ``text_id`` and body (an erased body reads as ``""``).

Conventions every repository follows:

- ``save(record, based_on=n)`` updates only when the stored version is ``n`` and raises ``StaleVersion`` with the
  stored version otherwise (``UPDATE … WHERE version = n``, zero rows).
- ``add`` raises ``DuplicateRecord`` when a unique key the caller chose (project key, initiative slug) is taken, and
  ``StaleVersion`` when the row it inserts is a version that already exists (note sections, policy versions).
- Lists return ``Page`` objects built with ``page_of`` from up to ``limit + 1`` rows in the stated order.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from baton_server.journal.application.api import AsOf
from baton_server.portfolio.domain.access import ProjectGrant
from baton_server.portfolio.domain.corpus import CorpusEntry, DocumentAlias
from baton_server.portfolio.domain.delivery import DeliveryPolicy
from baton_server.portfolio.domain.initiatives import Initiative, InitiativeContract, Risk, Workstream
from baton_server.portfolio.domain.milestones import Milestone, MilestoneState
from baton_server.portfolio.domain.notes import InitiativeSection, NoteSection, SectionName
from baton_server.portfolio.domain.policies import PolicyVersion
from baton_server.portfolio.domain.projects import Project, ProjectStatus, Visibility
from baton_server.portfolio.domain.sources import Binding, Source, SourceKind
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal


class DuplicateRecord(ValidationFailed):
    """A unique name the caller chose is taken (answered as 422 with the field's pointer)."""

    def __init__(self, pointer: str) -> None:
        super().__init__(f"{pointer.rsplit('/', 1)[-1]} is already in use.", errors=[(pointer, "already in use")])


@dataclass(frozen=True, slots=True)
class ProjectAccessRow:
    """What the visible-projects helper needs of every project (60 projects at the v1 scale)."""

    id: uuid.UUID
    team_id: uuid.UUID
    visibility: Visibility
    status: ProjectStatus


@dataclass(frozen=True, slots=True)
class ProjectQuery:
    """Filters of ``listProjects``; ``visible`` limits the rows to the projects the caller may see."""

    visible: frozenset[uuid.UUID]
    status: ProjectStatus | None = None
    team_id: uuid.UUID | None = None
    tag: str | None = None
    text: str | None = None


class ProjectRepository(Protocol):
    async def get(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Project | None: ...
    async def get_by_key(self, org_id: uuid.UUID, key: str, *, moment: AsOf | None = None) -> Project | None: ...
    async def add(self, project: Project) -> None: ...
    async def save(self, project: Project, *, based_on: int) -> None: ...
    async def list(
        self, org_id: uuid.UUID, query: ProjectQuery, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[Project]:
        """Ordered by ``(key, id)``; ``text`` matches key or name case-insensitively, ``tag`` one tag exactly."""
        ...

    async def access_rows(self, org_id: uuid.UUID) -> Sequence[ProjectAccessRow]: ...
    async def many(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, Project]:
        """The projects by id; as of ``moment``, those that existed then, as they stood then."""
        ...

    async def lock(self, org_id: uuid.UUID, project_id: uuid.UUID) -> None:
        """``SELECT … FOR UPDATE`` of the project row: what a count under the project's lock waits on (its
        milestones, at most 200)."""
        ...


@dataclass(frozen=True, slots=True)
class BoundSource:
    binding: Binding
    source: Source


@dataclass(frozen=True, slots=True)
class BoundProject:
    """A project a source's live binding names: who may see it (its access row) and its name."""

    access: ProjectAccessRow
    name: str


@dataclass(frozen=True, slots=True)
class SourceBindings:
    """A source with its live bindings by ``(path_prefix, id)`` and the projects they bind, as one statement reads
    them."""

    source: Source
    bindings: Sequence[Binding]
    projects: Mapping[uuid.UUID, BoundProject]


class SourceRepository(Protocol):
    async def get(self, org_id: uuid.UUID, source_id: uuid.UUID, *, moment: AsOf | None = None) -> Source | None: ...
    async def find(
        self, org_id: uuid.UUID, kind: SourceKind, normalized_url: str, *, moment: AsOf | None = None
    ) -> Source | None: ...
    async def ensure(self, source: Source) -> Source:
        """Insert the source or, when its ``(kind, normalized_url)`` exists, return the stored one."""
        ...


class CorpusRepository(Protocol):
    """``corpus_entries`` and the corpus version kept on ``sources.corpus_version`` (data-model.md, "Multipurpose
    work"); an entry is never deleted."""

    async def advance_version(self, org_id: uuid.UUID, source_id: uuid.UUID) -> int:
        """Move the corpus to its next version and answer it, in one statement that locks the source row
        (``UPDATE sources SET corpus_version = corpus_version + 1 ... RETURNING corpus_version``), so two writers
        never take the same version."""
        ...

    async def get(self, org_id: uuid.UUID, entry_id: uuid.UUID) -> CorpusEntry | None: ...
    async def add(self, entry: CorpusEntry) -> None: ...
    async def save(self, entry: CorpusEntry) -> None:
        """Stores ``removed_in_version`` (the only column that changes)."""
        ...

    async def entries(
        self, org_id: uuid.UUID, source_id: uuid.UUID, version: int, page: PageRequest
    ) -> Page[CorpusEntry]:
        """The entries of corpus ``version`` (``added_in_version <= v AND (removed_in_version IS NULL OR
        removed_in_version > v)``), ordered by ``added_at``, then ``id`` (listCorpusEntries' ``x-baton-sort``)."""
        ...


class DocumentAliasRepository(Protocol):
    """``document_aliases``: one provider id per URI key of a source (``document_aliases_uri_uq``)."""

    async def by_uri(self, org_id: uuid.UUID, source_id: uuid.UUID, uri_key: str) -> DocumentAlias | None: ...
    async def by_provider_id(
        self, org_id: uuid.UUID, source_ids: Collection[uuid.UUID], provider_id: str
    ) -> DocumentAlias | None:
        """The alias of one of these libraries that pairs this provider id, oldest first."""
        ...

    async def add(self, alias: DocumentAlias) -> None:
        """Insert; raises ``AliasConflict`` (portfolio.domain.corpus) when another request paired the URI first."""
        ...

    async def list(
        self, org_id: uuid.UUID, source_id: uuid.UUID, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[DocumentAlias]:
        """Ordered by ``created_at``, then ``id`` (listDocumentAliases' ``x-baton-sort``)."""
        ...


class BindingRepository(Protocol):
    async def get(self, org_id: uuid.UUID, binding_id: uuid.UUID) -> Binding | None: ...
    async def live_for_project(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[BoundSource]:
        """Live bindings of a project with their sources, ordered by ``(created_at, id)``."""
        ...

    async def live_for_source(
        self, org_id: uuid.UUID, source_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[Binding]: ...
    async def live_with_source(self, org_id: uuid.UUID, source_id: uuid.UUID) -> SourceBindings | None:
        """The source, its live bindings and the projects they bind, in one read; None for an unknown source."""
        ...

    async def add(self, binding: Binding) -> None:
        """Raises ``BindingOverlap`` (portfolio.domain.sources) when the exclusion constraint refuses the prefix."""
        ...

    async def save(self, binding: Binding) -> None:
        """Stores ``unbound_at``."""
        ...


class GrantRepository(Protocol):
    async def for_project(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[ProjectGrant]: ...
    async def for_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[ProjectGrant]: ...
    async def get(self, org_id: uuid.UUID, project_id: uuid.UUID, member_id: uuid.UUID) -> ProjectGrant | None: ...
    async def put(self, grant: ProjectGrant) -> None:
        """Insert or replace the grant of ``(project, member)``."""
        ...

    async def remove(self, org_id: uuid.UUID, project_id: uuid.UUID, member_id: uuid.UUID) -> bool: ...


class NoteRepository(Protocol):
    async def sections(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[NoteSection]:
        """The sections written so far, in the order purpose, current state, decisions and gotchas, links."""
        ...

    async def section(self, org_id: uuid.UUID, project_id: uuid.UUID, section: SectionName) -> NoteSection | None:
        """One of the four named sections; a section of kind other is found among ``sections``."""
        ...

    async def add(self, section: NoteSection) -> None:
        """Raises ``StaleVersion`` with the stored version when the section was written meanwhile."""
        ...

    async def save(self, section: NoteSection, *, based_on: int) -> None: ...


@dataclass(frozen=True, slots=True)
class InitiativeQuery:
    """Initiatives with at least one live member project in ``visible`` (R22.2: readers of one of its projects)."""

    visible: frozenset[uuid.UUID]
    status: str | None = None
    project_id: uuid.UUID | None = None


class InitiativeRepository(Protocol):
    async def get(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Initiative | None: ...
    async def get_by_slug(self, org_id: uuid.UUID, slug: str) -> Initiative | None:
        """The initiative of this slug (``initiatives_slug_uq``): the devkit importer's key."""
        ...

    async def add(self, initiative: Initiative) -> None:
        """Raises ``DuplicateRecord("/slug")`` when the slug is taken."""
        ...

    async def save(self, initiative: Initiative, *, based_on: int) -> None: ...
    async def list(
        self, org_id: uuid.UUID, query: InitiativeQuery, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[Initiative]:
        """Ordered by ``(slug, id)``."""
        ...

    async def workstreams(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[Workstream]:
        """Every workstream, members and those that left, ordered by ``joined_at``."""
        ...

    async def workstream(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, project_id: uuid.UUID
    ) -> Workstream | None: ...
    async def add_workstream(self, workstream: Workstream) -> None: ...
    async def save_workstream(self, workstream: Workstream, *, based_on: int) -> None: ...
    async def memberships(self, org_id: uuid.UUID) -> Sequence[tuple[uuid.UUID, uuid.UUID]]:
        """Every live ``(initiative_id, project_id)`` membership: initiative visibility follows its projects."""
        ...

    async def initiatives_of_project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[uuid.UUID]:
        """Initiatives the project is a live member of."""
        ...

    async def contracts(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[InitiativeContract]: ...
    async def contract(self, org_id: uuid.UUID, contract_id: uuid.UUID) -> InitiativeContract | None: ...
    async def add_contract(self, contract: InitiativeContract) -> None: ...
    async def save_contract(self, contract: InitiativeContract, *, based_on: int) -> None: ...
    async def risks(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[Risk]: ...
    async def risk(self, org_id: uuid.UUID, risk_id: uuid.UUID) -> Risk | None: ...
    async def add_risk(self, risk: Risk) -> None: ...
    async def save_risk(self, risk: Risk, *, based_on: int) -> None: ...
    async def lock(self, org_id: uuid.UUID, initiative_id: uuid.UUID) -> None:
        """The initiative row ``FOR UPDATE`` until the unit ends, so a count of its sections taken under it holds."""
        ...

    async def sections(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[InitiativeSection]:
        """The sections written so far: decisions and gotchas, links, then those of kind other by first write."""
        ...

    async def add_section(self, section: InitiativeSection) -> None:
        """Raises ``StaleVersion`` with the stored version when the section was written meanwhile."""
        ...

    async def save_section(self, section: InitiativeSection, *, based_on: int) -> None: ...


@dataclass(frozen=True, slots=True)
class PolicyDocument:
    """A stored policy version's number and document: what an effective policy is made of."""

    version: int
    document: Mapping[str, Any]


class PolicyRepository(Protocol):
    async def current(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, *, moment: AsOf | None = None
    ) -> PolicyVersion | None:
        """The highest stored version of the organization defaults (``None``) or of a project's overrides."""
        ...

    async def current_documents(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None
    ) -> tuple[PolicyDocument | None, PolicyDocument | None]:
        """The highest stored version of the organization defaults and of ``project_id``'s overrides (None for the
        organization alone), in one read; None for one never stored."""
        ...

    async def add(self, version: PolicyVersion) -> None:
        """Insert a version; ``StaleVersion`` when ``(project, version)`` was stored meanwhile."""
        ...

    async def versions(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, page: PageRequest, *, moment: AsOf | None = None
    ) -> Page[PolicyVersion]:
        """Stored versions, newest first."""
        ...


class DeliveryPolicyRepository(Protocol):
    async def current(
        self,
        org_id: uuid.UUID,
        *,
        project_id: uuid.UUID | None = None,
        initiative_id: uuid.UUID | None = None,
        moment: AsOf | None = None,
    ) -> DeliveryPolicy | None: ...
    async def add(self, policy: DeliveryPolicy) -> None:
        """Insert a version; ``StaleVersion`` when it was stored meanwhile."""
        ...


class MemberSummary(Protocol):
    """A member as the identity context describes it (``identity.application.api.MemberSummary``)."""

    @property
    def id(self) -> uuid.UUID: ...
    @property
    def display_name(self) -> str: ...
    @property
    def handle(self) -> str: ...
    @property
    def former(self) -> bool: ...


class Directory(Protocol):
    """The identity context's read side (``IdentityApi`` satisfies it)."""

    async def members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, MemberSummary]: ...
    async def teams_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Mapping[uuid.UUID, str]:
        """The member's teams and its role in each (``lead``, ``member`` or ``viewer``)."""
        ...

    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[uuid.UUID]: ...
    async def team_roles(
        self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Mapping[uuid.UUID, str]]:
        """Each team's members with their role there, in one read; unknown teams and teams without members are
        absent."""
        ...

    async def default_team(self, org_id: uuid.UUID) -> uuid.UUID: ...
    async def team_names(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        """Team names for the ``team`` objects of projects and assignees; unknown ids are left out."""
        ...


@dataclass(frozen=True, slots=True)
class NoteFacts:
    """The generated part of a note (R21.4), computed from records."""

    open_items: int
    now_items: int
    live_sessions: int
    active_claims: int
    branches: tuple[str, ...] = ()
    latest_commits: tuple[str, ...] = ()
    places: tuple[Mapping[str, Any], ...] = ()
    """Where the live sessions work, as ``WorkPlace`` bodies (a source and a part each), without repeats."""


def unique_places(places: Iterable[Mapping[str, Any]]) -> tuple[Mapping[str, Any], ...]:
    """The places in their first order, each once (ADR 0047): a place is its source's id and its part's kind and
    label; a session that names none adds nothing."""
    seen: set[tuple[object, object, object]] = set()
    kept: list[Mapping[str, Any]] = []
    for place in places:
        source = place.get("source") or {}
        part = place.get("part") or {}
        key = (source.get("id"), part.get("kind"), part.get("label"))
        if key == (None, None, None) or key in seen:
            continue
        seen.add(key)
        kept.append(place)
    return tuple(kept)


class NoteFactsSource(Protocol):
    """Counts other contexts own (work items, sessions, claims); wired by the composition root."""

    async def note_facts(self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None) -> NoteFacts:
        """The note's generated part; as of ``moment``, from the records as they stood then."""
        ...


@dataclass(frozen=True, slots=True)
class InitiativeProgress:
    items_open: int
    items_done: int


class InitiativeProgressSource(Protocol):
    """Work items linked to an initiative (R22.3), counted by the work context."""

    async def initiative_progress(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> InitiativeProgress:
        """Open and done items linked to the initiative; as of ``moment``, then."""
        ...


class Mentions(Protocol):
    """The inbox context's mention delivery (R37.4): parses ``@member-handle`` and ``@team-name`` in a text, records
    the mentions and notifies the people mentioned."""

    async def mention(
        self,
        principal: Principal,
        *,
        source_type: str,
        source_id: uuid.UUID,
        text: str,
        project_id: uuid.UUID | None,
        ref: str,
        written: str | None = None,
    ) -> None:
        """``text`` is the source's whole text, whose mentions are stored; ``written`` the part just saved, whose
        people are told (the whole text when ``None``)."""
        ...


class MilestoneRepository(Protocol):
    """``milestones``: versioned, never deleted; a name unique in its project after NFC (``milestones_name_uq``)."""

    async def get(self, org_id: uuid.UUID, milestone_id: uuid.UUID) -> Milestone | None: ...
    async def add(self, milestone: Milestone) -> None:
        """Raises ``MilestoneNameTaken`` when the project has a milestone of this name."""
        ...

    async def save(self, milestone: Milestone, *, based_on: int) -> None:
        """``WHERE version = based_on`` (``StaleVersion`` with the stored one); ``MilestoneNameTaken`` on a rename."""
        ...

    async def list(
        self, org_id: uuid.UUID, project_id: uuid.UUID, state: MilestoneState | None, page: PageRequest
    ) -> Page[Milestone]:
        """Ordered by due date (none last), then name, then id."""
        ...

    async def by_name(self, org_id: uuid.UUID, project_id: uuid.UUID, name: str) -> Milestone | None: ...
    async def count(self, org_id: uuid.UUID, project_id: uuid.UUID) -> int:
        """Every milestone of the project, counted under the project row's lock (at most 200)."""
        ...

    async def next_open(self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Milestone]:
        """Each project's next open milestone by due date (none last), then name (``milestones_next_ix``)."""
        ...

    async def many(self, org_id: uuid.UUID, milestone_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Milestone]: ...


class ProjectHistory(Protocol):
    """``projects`` as of a past moment (ADR 0036, R51), through the history tables: its settings, team and archive."""

    async def get(self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf) -> Project | None: ...


class MilestoneHistory(Protocol):
    """``milestones`` as of a past moment, in the orders of ``MilestoneRepository``."""

    async def get(self, org_id: uuid.UUID, milestone_id: uuid.UUID, *, moment: AsOf) -> Milestone | None: ...
    async def list(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        state: MilestoneState | None,
        page: PageRequest,
        *,
        moment: AsOf,
    ) -> Page[Milestone]: ...
    async def next_open(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID], *, moment: AsOf
    ) -> Mapping[uuid.UUID, Milestone]: ...


class MilestoneCounts(Protocol):
    """Work's counts of a milestone's items, over the projects the reader may see."""

    @property
    def total(self) -> int: ...
    @property
    def done(self) -> int: ...
    @property
    def open_by_state(self) -> Mapping[str, int]: ...
    @property
    def overdue(self) -> int: ...


class MilestoneProgress(Protocol):
    """The work context's items of milestones (bound when first used: work depends on the portfolio)."""

    async def milestone_counts(
        self, principal: Principal, milestone_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, MilestoneCounts]:
        """The milestones' items over the projects the reader may see, now or as of ``moment``."""
        ...

    async def open_milestone_items(
        self, org_id: uuid.UUID, project_id: uuid.UUID, milestone_id: uuid.UUID
    ) -> Sequence[str]:
        """The human ids of the milestone's open items, by human id."""
        ...


@dataclass(frozen=True, slots=True)
class Blocking:
    """What keeps a project from being archived (R58.4): held claims, item locks and running or blocked runs."""

    claims: tuple[uuid.UUID, ...] = ()
    locks: tuple[str, ...] = ()
    runs: tuple[uuid.UUID, ...] = ()

    @property
    def empty(self) -> bool:
        return not (self.claims or self.locks or self.runs)


class WorkInFlight(Protocol):
    """Coordination's held claims and locks and execution's running runs of a project (bound when first used)."""

    async def blocking(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Blocking: ...


@dataclass(frozen=True, slots=True)
class HeldClaims:
    """A member's live claims a handover carries (``CoordinationApi.member_claim_ids``), split as ``WorkToHandOver``
    names them: item locks (the items' human ids), parked claims, and the rest."""

    locks: tuple[str, ...] = ()
    claims: tuple[uuid.UUID, ...] = ()
    parked: tuple[uuid.UUID, ...] = ()


class HandOverSources(Protocol):
    """What a member's removal, a project's move or a revoked grant hands over, from the contexts that hold it
    (R58.3, R59.4, D190, D201): the work context's open items, coordination's claims, execution's runs and steps in
    other people's runs and the inbox's take requests; each in the projects given, by id."""

    async def open_items(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[str]:
        """The human ids of the open items whose responsible is the member or one of their agents."""
        ...

    async def held_claims(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> HeldClaims: ...
    async def steps_in_others_runs(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[uuid.UUID]:
        """The open steps the member holds (themselves or through an agent or lane) in runs they do not own."""
        ...

    async def take_requests(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[uuid.UUID]:
        """The open take requests the member or one of their agents sent."""
        ...

    async def runs_owned(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Sequence[uuid.UUID]:
        """The member's running and blocked runs, which move with the handoff."""
        ...
