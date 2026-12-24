"""Portfolio use cases: projects, sources and bindings, grants, notes, policies, delivery policies, initiatives,
reported operations.

Each method runs in the unit of work the caller opened (the web layer's ``command`` or ``query``, a job), checks
the caller's rights first, changes the records, and appends one journal entry per domain event in the same
transaction (R9.1). Free texts are stored once with ``Journal.store_text``; the record and its entry share the row.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from pyfly.container import component, service

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.identity.application.api import require_recent_sign_in
from baton_server.journal.application.api import AsOf, ClientInfo, Journal
from baton_server.portfolio.application.access import ProjectAccess, require_person, require_scope
from baton_server.portfolio.application.ports import (
    BindingRepository,
    BoundSource,
    DeliveryPolicyRepository,
    Directory,
    GrantRepository,
    InitiativeProgress,
    InitiativeProgressSource,
    InitiativeQuery,
    InitiativeRepository,
    Mentions,
    NoteFacts,
    NoteFactsSource,
    NoteRepository,
    PolicyRepository,
    ProjectHistory,
    ProjectQuery,
    ProjectRepository,
    SourceRepository,
    WorkInFlight,
)
from baton_server.portfolio.domain.access import ProjectGrant, TeamRole, loses_right_to_work, project_role
from baton_server.portfolio.domain.delivery import DeliveryPolicy
from baton_server.portfolio.domain.events import (
    BindingChanged,
    PolicyChanged,
    ProjectAccessChanged,
    ProjectArchived,
    ProjectTeamChanged,
    ProjectWorkRightLost,
)
from baton_server.portfolio.domain.initiatives import (
    LONG_TEXT_LIMIT,
    NEXT_STEP_LIMIT,
    Initiative,
    InitiativeChanges,
    InitiativeContract,
    Risk,
    Workstream,
    WorkstreamState,
)
from baton_server.portfolio.domain.notes import (
    MAX_OTHER_SECTIONS,
    SECTION_LIMIT,
    InitiativeSection,
    NoteSection,
    OtherSection,
    SectionKey,
    SectionName,
    initiative_section_key,
    section_key,
)
from baton_server.portfolio.domain.policies import PolicyVersion, effective_policy
from baton_server.portfolio.domain.projects import Project, ProjectChanges, ProjectStatus, Visibility
from baton_server.portfolio.domain.sources import (
    Binding,
    BindingOverlap,
    Source,
    SourceKind,
    binding_for_path,
    dataset_address,
    normalize_path_prefix,
    normalize_source_url,
    overlapping,
    source_settings,
)
from baton_server.portfolio.domain.values import UNSET, Unset, bounded_text, parse_enum
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, DomainEvent, TextField
from baton_server.shared.kernel.facts import FactBus, FactPublisher
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope

REASON_LIMIT = 2_000
ProjectChangesInput = ProjectChanges


@dataclass(frozen=True, slots=True)
class ProjectRegistration:
    key: str
    name: str
    team_id: uuid.UUID | None = None
    visibility: str = Visibility.ORGANIZATION.value
    remote_url: str | None = None
    default_branch: str | None = None
    stack: list[str] | None = None
    commands: dict[str, Any] | None = None
    tags: list[str] | None = None
    imported: bool = False


@dataclass(frozen=True, slots=True)
class ProjectView:
    project: Project
    role: ProjectRole
    team_name: str | None


@dataclass(frozen=True, slots=True)
class Resolution:
    project: ProjectView | None
    source: Source | None
    binding: Binding | None

    @property
    def coordinated(self) -> bool:
        return self.project is not None


@dataclass(frozen=True, slots=True)
class NoteView:
    project_id: uuid.UUID
    sections: list[NoteSection]
    facts: NoteFacts


@dataclass(frozen=True, slots=True)
class PolicyView:
    project_id: uuid.UUID | None
    version: PolicyVersion
    effective: dict[str, Any]
    overrides: list[str]


@dataclass(frozen=True, slots=True)
class EffectivePolicy:
    """The policy coordination applies (R8.4: new grants at once, existing claims at their next renewal)."""

    values: dict[str, Any]
    defaults_version: int
    project_version: int | None


@dataclass(frozen=True, slots=True)
class InitiativeView:
    initiative: Initiative
    workstreams: list[Workstream]
    contracts: list[InitiativeContract]
    risks: list[Risk]
    member: bool
    progress: InitiativeProgress | None
    sections: list[InitiativeSection] = field(default_factory=list[InitiativeSection])
    """Its authored sections its fields do not hold, in the order ``Initiative.sections`` lists them (D130)."""


@dataclass(frozen=True, slots=True)
class InitiativeAccessRow:
    id: uuid.UUID
    slug: str
    member: bool
    project_ids: frozenset[uuid.UUID]


@component
@dataclass(slots=True)
class PortfolioDeps:
    projects: ProjectRepository
    sources: SourceRepository
    bindings: BindingRepository
    grants: GrantRepository
    notes: NoteRepository
    initiatives: InitiativeRepository
    policies: PolicyRepository
    delivery: DeliveryPolicyRepository
    directory: Directory
    journal: Journal
    clock: DatabaseClock
    note_facts: NoteFactsSource
    progress: InitiativeProgressSource | None = None
    mentions: Mentions | None = None
    bus: FactPublisher = field(default_factory=FactBus)
    in_flight: WorkInFlight | None = None
    project_history: ProjectHistory | None = None


RESTORED_GRANT_REASON = "the grant was lowered after the restored moment and is lowered again after the restore"
"""The fixed reason of a grant a restore lowered again: the maintainer's went with the replaced database."""


class GrantRestored(StrEnum):
    """What ``lower_grant_after_restore`` did."""

    APPLIED = "applied"
    NO_RECEIVER = "no receiver"
    """Applied; the member lost the right to work, and nobody in the restored database could take their work."""
    ALREADY = "already"
    ABSENT = "absent"


def _members_page(project: Project) -> str:
    """The console page where a maintainer changes the project's members and grants."""
    return f"/projects/{project.key}/settings/members"


def _with_texts(events: Sequence[DomainEvent], *texts: TextField | None) -> list[DomainEvent]:
    extra = tuple(text for text in texts if text is not None)
    return [dataclasses.replace(event, texts=event.texts + extra) for event in events]


@service
class PortfolioService:
    def __init__(self, deps: PortfolioDeps) -> None:
        self._d = deps
        self.access = ProjectAccess(deps.projects, deps.grants, deps.directory)

    @property
    def deps(self) -> PortfolioDeps:
        """The ports the service works on, shared with the import use cases."""
        return self._d

    # -- shared steps --------------------------------------------------------------------------------------------

    async def _text(self, principal: Principal, field_name: str, text: str, limit: int) -> TextField:
        return await self._d.journal.store_text(
            principal.org_id, field_name, text, author_member_id=principal.member_id, limit=limit
        )

    async def _optional_text(
        self, principal: Principal, field_name: str, text: str | None, limit: int
    ) -> TextField | None:
        """An optional long text: absent or empty means no text."""
        if text is None or text == "":
            return None
        return await self._text(principal, field_name, text, limit)

    async def _record(
        self,
        principal: Principal,
        chain: ChainRef,
        events: Sequence[DomainEvent],
        *,
        project_id: uuid.UUID | None,
        client: ClientInfo | None = None,
    ) -> None:
        await self._d.journal.record(
            principal.org_id, chain, events, principal.attribution(), project_id=project_id, client=client
        )

    async def _view(self, principal: Principal, project: Project, role: ProjectRole) -> ProjectView:
        names = await self._d.directory.team_names(principal.org_id, [project.team_id])
        return ProjectView(project, role, names.get(project.team_id))

    async def _require_team(self, org_id: uuid.UUID, team_id: uuid.UUID) -> None:
        if team_id not in await self._d.directory.team_names(org_id, [team_id]):
            raise ValidationFailed("No such team.", errors=[("/team", "unknown team")])

    # -- projects ------------------------------------------------------------------------------------------------

    async def register_project(self, principal: Principal, registration: ProjectRegistration) -> ProjectView:
        require_scope(principal, Scope.WORK)
        team_id = registration.team_id or await self._d.directory.default_team(principal.org_id)
        await self._require_team(principal.org_id, team_id)
        lead = False
        if principal.member_id is not None:
            lead = (await self._d.directory.teams_of(principal.org_id, principal.member_id)).get(team_id) == "lead"
        if not (lead or principal.is_admin()):
            raise Forbidden("An admin or a lead of the owning team registers a project.")
        project, events = Project.register(
            id=uuid7(),
            org_id=principal.org_id,
            key=registration.key,
            name=registration.name,
            team_id=team_id,
            visibility=registration.visibility,
            now=await self._d.clock.now(),
            remote_url=registration.remote_url,
            default_branch=registration.default_branch,
            stack=registration.stack,
            commands=registration.commands,
            tags=registration.tags,
            imported=registration.imported,
        )
        await self._d.projects.add(project)
        await self._record(principal, ChainRef.project(project.id), events, project_id=project.id)
        return await self._view(principal, project, ProjectRole.MAINTAINER)

    async def project(self, principal: Principal, project_id: uuid.UUID, *, moment: AsOf | None = None) -> ProjectView:
        """The project now, or as of ``moment`` with the role the caller holds now: who may see a project is decided
        at the present (404 otherwise), and 404 ``did_not_exist_as_of`` answers only them (ADR 0036)."""
        project, role = await self.access.require(principal, project_id, ProjectRole.VIEWER, scope=Scope.READ)
        if moment is None:
            return await self._view(principal, project, role)
        history = self._d.project_history
        if history is None:
            raise ValidationFailed(
                "as_of is not answered for projects yet; read the present.", errors=[("/query/as_of", "not kept")]
            )
        past = await history.get(principal.org_id, project_id, moment=moment)
        if past is None:
            raise NotFound.did_not_exist("project", moment.committed_at)
        return await self._view(principal, past, role)

    async def _existed(self, org_id: uuid.UUID, project_id: uuid.UUID, moment: AsOf | None) -> None:
        """404 ``did_not_exist_as_of`` for a project created after ``moment`` (after today's rights let the reader
        see it, so the answer tells nothing of a project they may not see)."""
        if moment is not None and await self._project_then(org_id, project_id, moment) is None:
            raise NotFound.did_not_exist("project", moment.committed_at)

    async def _project_then(self, org_id: uuid.UUID, project_id: uuid.UUID, moment: AsOf) -> Project | None:
        """The project as it stood at ``moment``; 422 while the history read is not bound."""
        if self._d.project_history is None:
            raise ValidationFailed(
                "as_of is not answered for projects yet; read the present.", errors=[("/query/as_of", "not kept")]
            )
        return await self._d.project_history.get(org_id, project_id, moment=moment)

    async def list_projects(
        self,
        principal: Principal,
        *,
        limit: int | None,
        cursor: str | None,
        status: str | None = None,
        team_id: uuid.UUID | None = None,
        tag: str | None = None,
        text: str | None = None,
        moment: AsOf | None = None,
    ) -> Page[ProjectView]:
        """``listProjects``; as of ``moment``, the projects that matched then, as they stood, with today's roles."""
        require_scope(principal, Scope.READ)
        roles = await self.access.roles(principal)
        query = ProjectQuery(
            visible=frozenset(roles),
            status=parse_enum(ProjectStatus, status, "/status") if status else None,
            team_id=team_id,
            tag=tag,
            text=text,
        )
        page = await self._d.projects.list(principal.org_id, query, PageRequest.of(limit, cursor), moment=moment)
        names = await self._d.directory.team_names(principal.org_id, {p.team_id for p in page.items})
        views = [ProjectView(p, roles[p.id], names.get(p.team_id)) for p in page.items]
        return Page(views, page.next_cursor)

    async def update_project(
        self,
        principal: Principal,
        project_id: uuid.UUID,
        changes: ProjectChanges,
        based_on: int | None,
        reason: str | None = None,
        work_to: uuid.UUID | None = None,
    ) -> ProjectView:
        """``updateProject``. A change of team hands the open work of each person who holds no role in the project
        afterwards to ``work_to`` (the caller by default) as one handoff per person (R58.3, D146): the handoffs
        context builds them from ``ProjectTeamChanged``, published once the project is saved."""
        project, role = await self.access.require(principal, project_id, ProjectRole.MAINTAINER, scope=Scope.WORK)
        require_person(principal, console_path=f"/projects/{project.key}/settings", command="baton project set")
        from_team = project.team_id
        leaving: list[uuid.UUID] = []
        if not isinstance(changes.team_id, Unset):
            await self._require_team(principal.org_id, changes.team_id)
            if changes.team_id != from_team:
                leaving = await self.leaving_on_move(principal.org_id, project, changes.team_id)
        receiver = await self._move_receiver(principal, leaving, work_to) if leaving else None
        narrowed = not isinstance(changes.visibility, Unset) and changes.visibility == "team"
        if narrowed and project.visibility.value == "organization" and not (reason and len(reason.strip()) >= 10):
            raise ValidationFailed(
                "Narrowing a project to its team needs a reason of at least 10 characters.",
                errors=[("/reason", "at least 10 characters")],
                slug=ProblemType.REASON_REQUIRED,
            )
        stored = project.version
        events = project.change(changes, based_on=based_on)
        handoffs = tuple((member, uuid7()) for member in leaving)
        if handoffs:
            # Every handoff the move creates, in member id order; the deprecated ``handoff`` only when there is one.
            named: dict[str, object] = {"handoffs": [str(handoff) for _, handoff in handoffs]}
            if len(handoffs) == 1:
                named["handoff"] = str(handoffs[0][1])
            events[0] = dataclasses.replace(events[0], payload={**events[0].payload, **named})
        why = await self._optional_text(principal, "reason", reason, REASON_LIMIT)
        await self._d.projects.save(project, based_on=stored)
        await self._record(principal, ChainRef.project(project.id), _with_texts(events, why), project_id=project.id)
        if events[0].payload["changed"] and {"team", "visibility"} & set(events[0].payload["changed"]):
            await self._d.bus.publish(ProjectAccessChanged(principal.org_id, project.id))
        if handoffs and receiver is not None:
            await self._d.bus.publish(
                ProjectTeamChanged(principal.org_id, project.id, from_team, project.team_id, receiver, handoffs)
            )
        return await self._view(principal, project, role)

    async def leaving_on_move(self, org_id: uuid.UUID, project: Project, to_team_id: uuid.UUID) -> list[uuid.UUID]:
        """The active members who hold a role in the project through its team now and none once it belongs to
        ``to_team_id``: not on that team and without a grant of their own (R58.3), by member id."""
        holders = await self.access.members_with_role(org_id, project.id, ProjectRole.VIEWER, None)
        granted = {grant.member_id for grant in await self._d.grants.for_project(org_id, project.id)}
        staying = set(await self._d.directory.team_members(org_id, to_team_id)) | granted
        return sorted((member for member in holders if member not in staying), key=str)

    async def _move_receiver(
        self, principal: Principal, leaving: Sequence[uuid.UUID], work_to: uuid.UUID | None
    ) -> uuid.UUID:
        """Who takes the leaving people's work: an active person who stays, the caller by default."""
        chosen = work_to if work_to is not None else principal.member_id
        if chosen is None:
            raise ValidationFailed(
                "Name who takes the open work of the people who leave.", errors=[("/work_to", "required")]
            )
        if chosen in leaving:
            raise ValidationFailed(
                "Who takes the work stays in the project.", errors=[("/work_to", "leaves the project")]
            )
        found = (await self._d.directory.members(principal.org_id, [chosen])).get(chosen)
        if found is None or found.former:
            raise ValidationFailed(
                "The open work goes to an active person.", errors=[("/work_to", "not an active person")]
            )
        return chosen

    async def archive_project(
        self, principal: Principal, project_id: uuid.UUID, reason: str | None = None
    ) -> ProjectView:
        return await self._set_archived(principal, project_id, archived=True, reason=reason)

    async def unarchive_project(
        self, principal: Principal, project_id: uuid.UUID, reason: str | None = None
    ) -> ProjectView:
        return await self._set_archived(principal, project_id, archived=False, reason=reason)

    async def _set_archived(
        self, principal: Principal, project_id: uuid.UUID, *, archived: bool, reason: str | None
    ) -> ProjectView:
        """A reason of 10 to 500 characters; archiving refuses work in flight with 409 ``work-in-flight`` naming
        it (held claims, item locks, running or blocked runs) and changes nothing (R58.4, D145); never through a
        token an agent holds."""
        project, role = await self.access.require(principal, project_id, ProjectRole.MAINTAINER, scope=Scope.WORK)
        require_person(principal, console_path=f"/projects/{project.key}/settings", command="baton project archive")
        if reason is None or not 10 <= len(reason.strip()) <= 500:
            raise ValidationFailed(
                "Archiving or unarchiving a project needs a reason of 10 to 500 characters.",
                errors=[("/reason", "10 to 500 characters")],
                slug=ProblemType.REASON_REQUIRED,
            )
        if archived and not project.archived and self._d.in_flight is not None:
            blocking = await self._d.in_flight.blocking(principal.org_id, project_id)
            if not blocking.empty:
                raise Conflict(
                    ProblemType.WORK_IN_FLIGHT,
                    "The project has work in flight: release its claims and locks and finish or hand over its runs.",
                    extensions={
                        "blocking": {
                            "claims": [encode("clm", claim) for claim in blocking.claims],
                            "locks": list(blocking.locks),
                            "runs": [encode("run", run) for run in blocking.runs],
                        }
                    },
                )
        why = await self._text(principal, "reason", reason, 500)
        stored = project.version
        events = (
            project.archive(await self._d.clock.now(), reason=why, by=principal.attribution())
            if archived
            else project.unarchive(reason=why)
        )
        await self._d.projects.save(project, based_on=stored)
        await self._record(principal, ChainRef.project(project.id), events, project_id=project.id)
        await self._d.bus.publish(ProjectArchived(principal.org_id, project.id, archived))
        return await self._view(principal, project, role)

    async def resolve(
        self,
        principal: Principal,
        *,
        key: str | None = None,
        remote: str | None = None,
        path: str | None = None,
        moment: AsOf | None = None,
    ) -> Resolution:
        """The project of a key, or of a repository remote and a path in it (session start, R2.2, R2.4); as of
        ``moment``, the project, source and binding that answered it then."""
        require_scope(principal, Scope.READ)
        if (key is None) == (remote is None):
            raise ValidationFailed("Send key, or remote with an optional path.", errors=[("/key", "key or remote")])
        roles = await self.access.roles(principal)
        org_id = principal.org_id
        if key is not None:
            project = await self._d.projects.get_by_key(org_id, key, moment=moment)
            if project is None or project.id not in roles:
                return Resolution(None, None, None)
            return Resolution(await self._view(principal, project, roles[project.id]), None, None)
        normalized = normalize_source_url(SourceKind.GIT, remote or "")
        source = await self._d.sources.find(org_id, SourceKind.GIT, normalized, moment=moment)
        if source is None:
            return Resolution(None, None, None)
        binding = binding_for_path(await self._d.bindings.live_for_source(org_id, source.id, moment=moment), path)
        if binding is None or binding.project_id not in roles:
            return Resolution(None, source, None)
        if moment is None:
            project = await self._d.projects.get(org_id, binding.project_id)
        else:
            project = await self._project_then(org_id, binding.project_id, moment)
        if project is None:
            return Resolution(None, source, None)
        return Resolution(await self._view(principal, project, roles[project.id]), source, binding)

    # -- sources and bindings ------------------------------------------------------------------------------------

    async def bindings(
        self, principal: Principal, project_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[BoundSource]:
        """The project's live bindings; as of ``moment``, those live then."""
        await self.access.require(principal, project_id, ProjectRole.VIEWER, scope=Scope.READ)
        await self._existed(principal.org_id, project_id, moment)
        return await self._d.bindings.live_for_project(principal.org_id, project_id, moment=moment)

    async def binding_of_path(
        self, org_id: uuid.UUID, source_id: uuid.UUID, path: str
    ) -> tuple[Binding, Source] | None:
        """The live binding of the source whose prefix covers ``path`` (the longest one; ``""`` is the whole source)."""
        source = await self._d.sources.get(org_id, source_id)
        if source is None:
            return None
        binding = binding_for_path(await self._d.bindings.live_for_source(org_id, source_id), path or "/")
        return (binding, source) if binding is not None else None

    async def bindings_of_paths(
        self, org_id: uuid.UUID, source_id: uuid.UUID, paths: Sequence[str]
    ) -> dict[str, tuple[Binding, Source]]:
        """For each of ``paths``, the live binding of the source whose prefix covers it (the longest one), with the
        source and its bindings read once; a path no binding covers is absent (D949)."""
        source = await self._d.sources.get(org_id, source_id)
        if source is None:
            return {}
        bindings = await self._d.bindings.live_for_source(org_id, source_id)
        found: dict[str, tuple[Binding, Source]] = {}
        for path in dict.fromkeys(paths):
            binding = binding_for_path(bindings, path or "/")
            if binding is not None:
                found[path] = (binding, source)
        return found

    async def single_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        """The source of a project bound to exactly one, else None."""
        bound = await self._d.bindings.live_for_project(org_id, project_id)
        return bound[0].source.id if len(bound) == 1 else None

    async def git_sources(self, org_id: uuid.UUID, project_id: uuid.UUID) -> list[uuid.UUID]:
        """The project's git repositories, in the order they were bound (the first is where its merges land)."""
        bound = await self._d.bindings.live_for_project(org_id, project_id)
        return [b.source.id for b in bound if b.source.kind is SourceKind.GIT]

    async def dataset_source(
        self, org_id: uuid.UUID, project_id: uuid.UUID, namespace: str, name: str
    ) -> uuid.UUID | None:
        """The project's bound dataset source of a dataset claim (D271): the one at the dataset's address, else the
        longest bound object storage prefix (an address ending in ``/``) it lies under; None when it binds neither."""
        address = dataset_address(namespace, name)
        if address is None:
            return None
        bound = [b.source for b in await self._d.bindings.live_for_project(org_id, project_id)]
        datasets = [source for source in bound if source.kind is SourceKind.DATASET]
        exact = next((source.id for source in datasets if source.normalized_url == address), None)
        if exact is not None:
            return exact
        prefixes = [s for s in datasets if s.normalized_url.endswith("/") and address.startswith(s.normalized_url)]
        return max(prefixes, key=lambda source: len(source.normalized_url)).id if prefixes else None

    async def sources_with_bindings(
        self, org_id: uuid.UUID, source_ids: Collection[uuid.UUID]
    ) -> list[tuple[Source, frozenset[uuid.UUID]]]:
        """Each known source with the projects its live bindings name, in the order asked; unknown ids are left out."""
        found: list[tuple[Source, frozenset[uuid.UUID]]] = []
        for source_id in dict.fromkeys(source_ids):
            source = await self._d.sources.get(org_id, source_id)
            if source is not None:
                bindings = await self._d.bindings.live_for_source(org_id, source_id)
                found.append((source, frozenset(binding.project_id for binding in bindings)))
        return found

    async def bind_source(
        self,
        principal: Principal,
        project_id: uuid.UUID,
        *,
        url: str,
        kind: str,
        path_prefix: str = "",
        provider: str | None = None,
        name: str | None = None,
        base_uri: str | None = None,
    ) -> BoundSource:
        """Bind a source of any kind (ADR 0031): a new one takes the settings its address gives, an existing one
        (the same kind and normalized address) keeps its own."""
        project, _ = await self.access.require(principal, project_id, ProjectRole.MAINTAINER, scope=Scope.WORK)
        project.ensure_writable()
        source_kind = parse_enum(SourceKind, kind, "/kind")
        settings = source_settings(source_kind, url, provider=provider, name=name, base_uri=base_uri)
        prefix = normalize_path_prefix(path_prefix)
        now = await self._d.clock.now()
        synced = None
        if settings.base_uri is not None:
            synced = await self._d.sources.find(principal.org_id, SourceKind.DOCUMENTS, settings.base_uri)
        candidate = Source.of(
            uuid7(), principal.org_id, source_kind, settings, now, base_source_id=synced.id if synced else None
        )
        source = await self._d.sources.ensure(candidate)
        if overlapping(await self._d.bindings.live_for_source(principal.org_id, source.id), source.id, prefix):
            raise BindingOverlap
        binding, events = Binding.bind(
            id=uuid7(),
            org_id=principal.org_id,
            project_id=project_id,
            source_id=source.id,
            normalized_url=source.normalized_url,
            path_prefix=prefix,
            now=now,
        )
        await self._d.bindings.add(binding)
        await self._record(principal, ChainRef.project(project_id), events, project_id=project_id)
        await self._d.bus.publish(BindingChanged(principal.org_id, project_id, source.id))
        return BoundSource(binding, source)

    async def unbind_source(self, principal: Principal, project_id: uuid.UUID, binding_id: uuid.UUID) -> None:
        project, _ = await self.access.require(principal, project_id, ProjectRole.MAINTAINER, scope=Scope.WORK)
        project.ensure_writable()
        binding = await self._d.bindings.get(principal.org_id, binding_id)
        if binding is None or binding.project_id != project_id or not binding.live:
            raise NotFound("binding")
        events = binding.unbind(await self._d.clock.now())
        await self._d.bindings.save(binding)
        await self._record(principal, ChainRef.project(project_id), events, project_id=project_id)
        await self._d.bus.publish(BindingChanged(principal.org_id, project_id, binding.source_id))

    # -- grants --------------------------------------------------------------------------------------------------

    async def grants(
        self, principal: Principal, project_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[ProjectGrant]:
        """The project's grants; as of ``moment``, the grants then."""
        await self.access.require(principal, project_id, ProjectRole.VIEWER, scope=Scope.READ)
        await self._existed(principal.org_id, project_id, moment)
        return await self._d.grants.for_project(principal.org_id, project_id, moment=moment)

    async def put_grant(
        self,
        principal: Principal,
        project_id: uuid.UUID,
        member_id: uuid.UUID,
        *,
        role: str,
        reason: str,
        work_to: uuid.UUID | None = None,
    ) -> ProjectGrant:
        """``putProjectGrant``: viewer, contributor or maintainer rights for a member outside the owning team, with
        the reason kept on the grant. A change to viewer that takes the member's right to work in the project hands
        their open work there to ``work_to`` (the caller by default) as one handoff, which the handoffs context
        builds from ``ProjectWorkRightLost`` (D201). Every grant change, raised or lowered, is the person's (D306):
        a token an agent holds, and the device token without a used person confirmation, answer 403
        ``person-required``."""
        project, _ = await self.access.require(principal, project_id, ProjectRole.MAINTAINER, scope=Scope.WORK)
        require_person(principal, console_path=_members_page(project))
        if member_id not in await self._d.directory.members(principal.org_id, [member_id]):
            raise NotFound("member")
        if project.team_id in await self._d.directory.teams_of(principal.org_id, member_id):
            raise ValidationFailed(
                "The member is in the owning team, which gives its rights; grants are for members outside it.",
                errors=[("/member", "in the owning team")],
            )
        if principal.member_id is None:
            raise Forbidden("A person grants project rights.")
        chosen = parse_enum(ProjectRole, role, "/role")
        previous = await self._d.grants.get(principal.org_id, project_id, member_id)
        before = previous.role if previous is not None else None
        handover = await self._handover(principal, project, member_id, before, chosen, work_to)
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        grant, events = ProjectGrant.give(
            org_id=principal.org_id,
            project_id=project_id,
            member_id=member_id,
            role=chosen,
            granted_by=principal.member_id,
            reason=why,
            now=await self._d.clock.now(),
            previous_role=before,
            handoff=handover[1] if handover is not None else None,
        )
        await self._d.grants.put(grant)
        await self._record(principal, ChainRef.project(project_id), events, project_id=project_id)
        await self._grant_changed(principal, project_id, member_id, handover)
        return grant

    async def revoke_grant(
        self,
        principal: Principal,
        project_id: uuid.UUID,
        member_id: uuid.UUID,
        *,
        reason: str,
        work_to: uuid.UUID | None,
        keep_viewer: bool,
    ) -> None:
        """``revokeProjectGrant``: a maintainer in person, with a reason of 10 to 500 characters. When the member
        keeps no right to work in the project, their open work there moves to ``work_to`` (the caller by default)
        as one handoff, as a removal from a team does (D201); ``keep_viewer`` leaves them a viewer grant with this
        reason."""
        project, _ = await self.access.require(principal, project_id, ProjectRole.MAINTAINER, scope=Scope.WORK)
        require_person(principal, console_path=_members_page(project))
        if reason is None or not 10 <= len(reason.strip()) <= 500:
            raise ValidationFailed(
                "Revoking a grant needs a reason of 10 to 500 characters.",
                errors=[("/reason", "10 to 500 characters")],
                slug=ProblemType.REASON_REQUIRED,
            )
        grant = await self._d.grants.get(principal.org_id, project_id, member_id)
        if grant is None:
            raise NotFound("grant")
        if principal.member_id is None:
            raise Forbidden("A person revokes project rights.")
        after = ProjectRole.VIEWER if keep_viewer else None
        handover = await self._handover(principal, project, member_id, grant.role, after, work_to)
        handoff = handover[1] if handover is not None else None
        why = await self._text(principal, "reason", reason, 500)
        if keep_viewer:
            kept, events = ProjectGrant.give(
                org_id=principal.org_id,
                project_id=project_id,
                member_id=member_id,
                role=ProjectRole.VIEWER,
                granted_by=principal.member_id,
                reason=why,
                now=await self._d.clock.now(),
                previous_role=grant.role,
                handoff=handoff,
            )
            await self._d.grants.put(kept)
        else:
            events = grant.removal(why, handoff=handoff)
            await self._d.grants.remove(principal.org_id, project_id, member_id)
        await self._record(principal, ChainRef.project(project_id), events, project_id=project_id)
        await self._grant_changed(principal, project_id, member_id, handover)

    async def delete_grant(self, principal: Principal, project_id: uuid.UUID, member_id: uuid.UUID) -> None:
        """The grant goes, with no reason and no handover: ``deleteProjectGrant`` reaches it only once
        ``ProjectMoves.delete_grant`` found no open work it would leave behind. Like every grant change, it is the
        person's (D306): 403 ``person-required`` through a token an agent holds."""
        project, _ = await self.access.require(principal, project_id, ProjectRole.MAINTAINER, scope=Scope.WORK)
        require_person(principal, console_path=_members_page(project))
        grant = await self._d.grants.get(principal.org_id, project_id, member_id)
        if grant is None:
            raise NotFound("grant")
        await self._d.grants.remove(principal.org_id, project_id, member_id)
        await self._record(principal, ChainRef.project(project_id), grant.removal(), project_id=project_id)
        await self._d.bus.publish(ProjectAccessChanged(principal.org_id, project_id))

    async def lower_grant_after_restore(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        member_id: uuid.UUID,
        role: ProjectRole | None,
        receiver_id: uuid.UUID | None,
    ) -> GrantRestored:
        """A grant removed (``role`` None) or lowered after the moment a restore went back to, applied again by the
        system (ADR 0037; ``baton-server revocations reapply``), only when the restored database holds the grant
        with a higher role: a grant is never added or raised. When the change takes the member's right to work in
        the project, their open work there moves as one handoff to ``receiver_id``, who took it the first time, if
        the restored database holds them as another active member who may work in the project (D201); otherwise
        nothing moves (``NO_RECEIVER``) and the caller tells the admins. Attributed to ``system``; a lowered grant
        keeps its granter and takes ``RESTORED_GRANT_REASON``. ``ABSENT`` when the restored database holds neither
        the project nor the member."""
        project = await self._d.projects.get(org_id, project_id)
        if project is None or member_id not in await self._d.directory.members(org_id, [member_id]):
            return GrantRestored.ABSENT
        grant = await self._d.grants.get(org_id, project_id, member_id)
        if grant is None or (role is not None and role.at_least(grant.role)):
            return GrantRestored.ALREADY
        handover: tuple[uuid.UUID, uuid.UUID] | None = None
        loses = await self.grant_takes_right_to_work(org_id, project, member_id, grant.role, role)
        if loses and receiver_id is not None and receiver_id != member_id:
            found = (await self._d.directory.members(org_id, [receiver_id])).get(receiver_id)
            may_work = await self.access.members_with_role(org_id, project_id, ProjectRole.CONTRIBUTOR, [receiver_id])
            if found is not None and not found.former and receiver_id in may_work:
                handover = (receiver_id, uuid7())
        handoff = handover[1] if handover is not None else None
        if role is None:
            events = grant.removal(handoff=handoff)
            await self._d.grants.remove(org_id, project_id, member_id)
        else:
            lowered, events = ProjectGrant.give(
                org_id=org_id,
                project_id=project_id,
                member_id=member_id,
                role=role,
                granted_by=grant.granted_by,
                reason=await self._d.journal.store_text(
                    org_id, "reason", RESTORED_GRANT_REASON, author_member_id=None, limit=REASON_LIMIT
                ),
                now=await self._d.clock.now(),
                previous_role=grant.role,
                handoff=handoff,
            )
            await self._d.grants.put(lowered)
        await self._d.journal.record(
            org_id, ChainRef.project(project_id), events, Attribution.system(org_id), project_id=project_id
        )
        await self._d.bus.publish(ProjectAccessChanged(org_id, project_id))
        if handover is not None:
            await self._d.bus.publish(ProjectWorkRightLost(org_id, project_id, member_id, *handover))
        return GrantRestored.NO_RECEIVER if loses and handover is None else GrantRestored.APPLIED

    async def grant_takes_right_to_work(
        self,
        org_id: uuid.UUID,
        project: Project,
        member_id: uuid.UUID,
        before: ProjectRole | None,
        after: ProjectRole | None,
    ) -> bool:
        """Whether changing the member's grant from ``before`` to ``after`` (None: no grant) takes their right to work
        in the project: their role through the owning team, the grant and the visibility (never the admin role, as
        ``members_with_role`` counts it) goes from contributor or more to viewer or none."""
        team_role = (await self._d.directory.teams_of(org_id, member_id)).get(project.team_id)
        team = TeamRole(team_role) if team_role is not None else None

        def held(grant: ProjectRole | None) -> ProjectRole | None:
            return project_role(org_role=None, team_role=team, grant=grant, visibility=project.visibility)

        return loses_right_to_work(held(before), held(after))

    async def _handover(
        self,
        principal: Principal,
        project: Project,
        member_id: uuid.UUID,
        before: ProjectRole | None,
        after: ProjectRole | None,
        work_to: uuid.UUID | None,
    ) -> tuple[uuid.UUID, uuid.UUID] | None:
        """``(receiver, handoff id)`` when the grant change takes the member's right to work in the project, else
        None. Moving work is never done through a token an agent holds (403 ``person-required``); the receiver is
        an active person who may work in the project and is not the member (422 on ``/work_to``)."""
        if not await self.grant_takes_right_to_work(principal.org_id, project, member_id, before, after):
            return None
        require_person(principal, console_path=_members_page(project))
        chosen = work_to if work_to is not None else principal.member_id
        if chosen is None:
            raise ValidationFailed("Name who takes the member's open work.", errors=[("/work_to", "required")])
        if chosen == member_id:
            raise ValidationFailed(
                "The open work goes to someone other than the member.", errors=[("/work_to", "the member")]
            )
        found = (await self._d.directory.members(principal.org_id, [chosen])).get(chosen)
        if found is None or found.former:
            raise ValidationFailed(
                "The open work goes to an active person.", errors=[("/work_to", "not an active person")]
            )
        if chosen not in await self.access.members_with_role(
            principal.org_id, project.id, ProjectRole.CONTRIBUTOR, [chosen]
        ):
            raise ValidationFailed(
                "The open work goes to someone who may work in the project.",
                errors=[("/work_to", "may not work here")],
            )
        return chosen, uuid7()

    async def _grant_changed(
        self,
        principal: Principal,
        project_id: uuid.UUID,
        member_id: uuid.UUID,
        handover: tuple[uuid.UUID, uuid.UUID] | None,
    ) -> None:
        """Rights on the project changed: caches evict, and work the member may no longer do moves (D201)."""
        await self._d.bus.publish(ProjectAccessChanged(principal.org_id, project_id))
        if handover is not None:
            receiver, handoff = handover
            await self._d.bus.publish(ProjectWorkRightLost(principal.org_id, project_id, member_id, receiver, handoff))

    # -- notes ---------------------------------------------------------------------------------------------------

    async def note(self, principal: Principal, project_id: uuid.UUID, *, moment: AsOf | None = None) -> NoteView:
        """The project's note; as of ``moment``, its sections and generated part as they stood then, with the role
        the caller holds now (404 ``did_not_exist_as_of`` for a project created after it)."""
        await self.access.require(principal, project_id, ProjectRole.VIEWER, scope=Scope.READ)
        await self._existed(principal.org_id, project_id, moment)
        sections = list(await self._d.notes.sections(principal.org_id, project_id, moment=moment))
        facts = await self._d.note_facts.note_facts(principal.org_id, project_id, moment=moment)
        return NoteView(project_id, sections, facts)

    async def write_note_section(
        self,
        principal: Principal,
        project_id: uuid.UUID,
        section: SectionKey | str,
        text: str,
        *,
        reason: str,
        based_on: int | None,
        title: str | None = None,
    ) -> NoteSection:
        """Write one section of a project's note: one of the four named kinds, or ``other-<slug>`` with its title
        (required on its first write, a rename on a later one; at most 30 such sections per note)."""
        project, _ = await self.access.require(principal, project_id, ProjectRole.CONTRIBUTOR, scope=Scope.WORK)
        project.ensure_writable()
        name = section if isinstance(section, SectionName | OtherSection) else section_key(section)
        if len(text) > SECTION_LIMIT:
            raise ValidationFailed("A note section is at most 50,000 characters.", errors=[("/text", "too long")])
        current = await self.note_section(principal.org_id, project_id, name)
        if current is None:
            await self.require_room(principal.org_id, project_id, name)
        body = await self._text(principal, "text", text, SECTION_LIMIT)
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        now = await self._d.clock.now()
        if current is None:
            current, events = NoteSection.write(
                principal.org_id, project_id, name, body, based_on, now, why, by=principal.attribution(), title=title
            )
            await self._d.notes.add(current)
        else:
            stored = current.version
            events = current.revise(
                body, based_on=based_on, now=now, reason=why, by=principal.attribution(), title=title
            )
            await self._d.notes.save(current, based_on=stored)
        await self._record(principal, ChainRef.project(project_id), events, project_id=project_id)
        if self._d.mentions is not None:
            # The note's mentions are kept under the project, from every section's text, as the member's export
            # reads them; the people this section names are told.
            await self._d.mentions.mention(
                principal,
                source_type="note_section",
                source_id=project_id,
                text=await self._note_text(principal.org_id, project_id, name, text),
                project_id=project_id,
                ref=f"note:{project.key}#{name.value}",
                written=text,
            )
        return current

    async def _note_text(self, org_id: uuid.UUID, project_id: uuid.UUID, written: SectionKey, text: str) -> str:
        """Every section's text of the note in its order, with ``text`` as the section just written."""
        sections = await self._d.notes.sections(org_id, project_id)
        texts = [text if one.section.value == written.value else (one.text.text or "") for one in sections]
        if not any(one.section.value == written.value for one in sections):
            texts.append(text)
        return "\n".join(part for part in texts if part)

    async def require_room(self, org_id: uuid.UUID, project_id: uuid.UUID, section: SectionKey) -> None:
        """A new section of kind other needs room: a note holds at most 30 of them."""
        if isinstance(section, OtherSection):
            others = [
                s for s in await self._d.notes.sections(org_id, project_id) if isinstance(s.section, OtherSection)
            ]
            if len(others) >= MAX_OTHER_SECTIONS:
                raise ValidationFailed(
                    f"A note holds at most {MAX_OTHER_SECTIONS} sections of kind other.",
                    errors=[("/section", "too many sections of kind other")],
                )

    async def note_section(self, org_id: uuid.UUID, project_id: uuid.UUID, section: SectionKey) -> NoteSection | None:
        if isinstance(section, SectionName):
            return await self._d.notes.section(org_id, project_id, section)
        found = await self._d.notes.sections(org_id, project_id)
        return next((s for s in found if s.section.value == section.value), None)

    # -- policies ------------------------------------------------------------------------------------------------

    async def _defaults(self, org_id: uuid.UUID, *, moment: AsOf | None = None) -> PolicyVersion:
        stored = await self._d.policies.current(org_id, None, moment=moment)
        return stored or PolicyVersion.builtin_defaults(org_id, await self._d.clock.now())

    async def _overrides(self, project: Project, *, moment: AsOf | None = None) -> PolicyVersion:
        stored = await self._d.policies.current(project.org_id, project.id, moment=moment)
        return stored or PolicyVersion.no_overrides(project.org_id, project.id, project.created_at)

    async def effective_policy(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> EffectivePolicy:
        defaults = await self._defaults(org_id)
        if project_id is None:
            return EffectivePolicy(dict(defaults.document), defaults.version, None)
        overrides = await self._d.policies.current(org_id, project_id)
        if overrides is None:
            return EffectivePolicy(dict(defaults.document), defaults.version, 1)
        return EffectivePolicy(
            effective_policy(defaults.document, overrides.document), defaults.version, overrides.version
        )

    async def project_policy(
        self, principal: Principal, project_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> PolicyView:
        """The project's policy, its overrides over the organization defaults; as of ``moment``, both as stored by
        then (404 ``did_not_exist_as_of`` for a project created after it)."""
        project, _ = await self.access.require(principal, project_id, ProjectRole.VIEWER, scope=Scope.READ)
        if moment is not None:
            past = await self._project_then(principal.org_id, project_id, moment)
            if past is None:
                raise NotFound.did_not_exist("project", moment.committed_at)
            project = past
        return await self._policy_view(project, moment=moment)

    async def _policy_view(self, project: Project, *, moment: AsOf | None = None) -> PolicyView:
        defaults = await self._defaults(project.org_id, moment=moment)
        overrides = await self._overrides(project, moment=moment)
        return PolicyView(
            project.id, overrides, effective_policy(defaults.document, overrides.document), sorted(overrides.document)
        )

    async def put_project_policy(
        self,
        principal: Principal,
        project_id: uuid.UUID,
        document: Mapping[str, Any],
        *,
        reason: str,
        based_on: int | None,
    ) -> PolicyView:
        project, _ = await self.access.require(principal, project_id, ProjectRole.MAINTAINER, scope=Scope.READ)
        if principal.is_admin():
            require_scope(principal, Scope.ADMIN)
        require_recent_sign_in(principal, await self._d.clock.now())
        project.ensure_writable()
        current = await self._overrides(project)
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        revised, events = current.revise(
            document,
            based_on=based_on,
            reason=why,
            by=principal.attribution(),
            now=await self._d.clock.now(),
            version_id=uuid7(),
        )
        await self._d.policies.add(revised)
        await self._record(principal, ChainRef.project(project_id), events, project_id=project_id)
        await self._d.bus.publish(PolicyChanged(principal.org_id, project_id, revised.version))
        return await self._policy_view(project)

    async def policy_versions(
        self,
        principal: Principal,
        project_id: uuid.UUID,
        *,
        limit: int | None,
        cursor: str | None,
        moment: AsOf | None = None,
    ) -> Page[PolicyVersion]:
        """The project's stored policy versions, newest first; as of ``moment``, those stored by then."""
        await self.access.require(principal, project_id, ProjectRole.VIEWER, scope=Scope.READ)
        await self._existed(principal.org_id, project_id, moment)
        return await self._d.policies.versions(
            principal.org_id, project_id, PageRequest.of(limit, cursor), moment=moment
        )

    async def policy_defaults(self, principal: Principal, *, moment: AsOf | None = None) -> PolicyView:
        """The organization's policy defaults; as of ``moment``, the version stored by then."""
        require_scope(principal, Scope.READ)
        defaults = await self._defaults(principal.org_id, moment=moment)
        return PolicyView(None, defaults, dict(defaults.document), [])

    async def put_policy_defaults(
        self, principal: Principal, document: Mapping[str, Any], *, reason: str, based_on: int | None
    ) -> PolicyView:
        require_scope(principal, Scope.ADMIN)
        now = await self._d.clock.now()
        if not principal.is_admin():
            raise Forbidden("An organization admin changes the policy defaults.")
        if not principal.stepped_up(now):
            raise Forbidden(
                "Changing the policy defaults needs a fresh sign-in (under 15 minutes) or an admin token.",
                extensions={"step_up": True},
            )
        current = await self._defaults(principal.org_id)
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        revised, events = current.revise(
            document, based_on=based_on, reason=why, by=principal.attribution(), now=now, version_id=uuid7()
        )
        await self._d.policies.add(revised)
        await self._record(principal, ChainRef.organization(principal.org_id), events, project_id=None)
        await self._d.bus.publish(PolicyChanged(principal.org_id, None, revised.version))
        return PolicyView(None, revised, dict(revised.document), [])

    # -- delivery policies ---------------------------------------------------------------------------------------

    async def _delivery_scope(
        self, principal: Principal, *, project_id: uuid.UUID | None, initiative_id: uuid.UUID | None, write: bool
    ) -> ChainRef:
        if (project_id is None) == (initiative_id is None):
            raise ValueError("a delivery policy belongs to one project or one initiative")
        if project_id is not None:
            needed = ProjectRole.MAINTAINER if write else ProjectRole.VIEWER
            project, _ = await self.access.require(
                principal, project_id, needed, scope=Scope.WORK if write else Scope.READ
            )
            if write:
                project.ensure_writable()
            return ChainRef.project(project_id)
        if initiative_id is None:
            raise ValueError("a delivery policy belongs to one project or one initiative")
        await self._require_initiative(principal, initiative_id, write=write)
        return ChainRef.initiative(initiative_id)

    async def delivery_policy(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID | None = None,
        initiative_id: uuid.UUID | None = None,
        moment: AsOf | None = None,
    ) -> DeliveryPolicy:
        """The delivery policy of a project or an initiative; as of ``moment``, the version stored by then (404
        ``did_not_exist_as_of`` before its first)."""
        await self._delivery_scope(principal, project_id=project_id, initiative_id=initiative_id, write=False)
        org_id = principal.org_id
        if moment is not None:
            policy = await self._d.delivery.current(
                org_id, project_id=project_id, initiative_id=initiative_id, moment=moment
            )
            if policy is None:
                if await self._d.delivery.current(org_id, project_id=project_id, initiative_id=initiative_id) is None:
                    raise NotFound("delivery policy")
                raise NotFound.did_not_exist("delivery policy", moment.committed_at)
            return policy
        policy = await self._d.delivery.current(org_id, project_id=project_id, initiative_id=initiative_id)
        if policy is None:
            raise NotFound("delivery policy")
        return policy

    async def put_delivery_policy(
        self,
        principal: Principal,
        document: Mapping[str, Any],
        *,
        reason: str,
        based_on: int | None,
        project_id: uuid.UUID | None = None,
        initiative_id: uuid.UUID | None = None,
        imported: bool = False,
    ) -> DeliveryPolicy:
        chain = await self._delivery_scope(principal, project_id=project_id, initiative_id=initiative_id, write=True)
        current = await self._d.delivery.current(principal.org_id, project_id=project_id, initiative_id=initiative_id)
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        policy, events = DeliveryPolicy.revise(
            current,
            org_id=principal.org_id,
            project_id=project_id,
            initiative_id=initiative_id,
            document=document,
            based_on=based_on,
            reason=why,
            now=await self._d.clock.now(),
            version_id=uuid7(),
            imported=imported,
        )
        await self._d.delivery.add(policy)
        await self._record(principal, chain, events, project_id=project_id)
        return policy

    # -- initiatives ---------------------------------------------------------------------------------------------

    async def _members(
        self, org_id: uuid.UUID, initiative_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> list[Workstream]:
        return [w for w in await self._d.initiatives.workstreams(org_id, initiative_id, moment=moment) if w.member]

    async def _require_initiative(
        self, principal: Principal, initiative_id: uuid.UUID, *, write: bool
    ) -> tuple[Initiative, list[Workstream], dict[uuid.UUID, ProjectRole]]:
        """Readers of one member project read it; contributors of one change it (R22.2)."""
        initiative = await self._d.initiatives.get(principal.org_id, initiative_id)
        roles = await self.access.roles(principal)
        members = await self._members(principal.org_id, initiative_id) if initiative is not None else []
        if initiative is None or not any(w.project_id in roles for w in members):
            raise NotFound("initiative")
        require_scope(principal, Scope.WORK if write else Scope.READ)
        if write and not any(
            w.project_id in roles and roles[w.project_id].at_least(ProjectRole.CONTRIBUTOR) for w in members
        ):
            raise Forbidden("Contributors or maintainers of a member project change an initiative (R22.2).")
        return initiative, members, roles

    async def _initiative_view(
        self,
        principal: Principal,
        initiative: Initiative,
        members: list[Workstream],
        roles: Mapping[uuid.UUID, ProjectRole],
        *,
        moment: AsOf | None = None,
    ) -> InitiativeView:
        """The initiative with its contracts, risks, sections and progress; as of ``moment``, as they stood then."""
        org_id = principal.org_id
        contracts = list(await self._d.initiatives.contracts(org_id, initiative.id, moment=moment))
        risks = list(await self._d.initiatives.risks(org_id, initiative.id, moment=moment))
        sections = list(await self._d.initiatives.sections(org_id, initiative.id, moment=moment))
        member = any(w.project_id in roles and roles[w.project_id].at_least(ProjectRole.CONTRIBUTOR) for w in members)
        progress = None
        if self._d.progress is not None:
            progress = await self._d.progress.initiative_progress(org_id, initiative.id, moment=moment)
        return InitiativeView(initiative, members, contracts, risks, member, progress, sections)

    async def project_views(self, principal: Principal, project_ids: Collection[uuid.UUID]) -> list[ProjectView]:
        """The projects among ``project_ids`` the caller may see, with its role and their team names, in batch."""
        roles = await self.access.roles(principal)
        found = await self._d.projects.many(principal.org_id, [p for p in project_ids if p in roles])
        names = await self._d.directory.team_names(principal.org_id, {p.team_id for p in found.values()})
        return [ProjectView(p, roles[p.id], names.get(p.team_id)) for p in found.values()]

    async def team_leads(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, list[uuid.UUID]]:
        """The leads of each team, by member id: the maintainers of its projects through the team (R58.8), from one
        read of the teams' members."""
        wanted = set(team_ids)
        roles = await self._d.directory.team_roles(org_id, wanted) if wanted else {}
        return {
            team_id: sorted((m for m, role in roles.get(team_id, {}).items() if role == TeamRole.LEAD), key=str)
            for team_id in sorted(wanted, key=str)
        }

    async def projects_by_id(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, Project]:
        return await self._d.projects.many(org_id, project_ids, moment=moment)

    async def initiative_access(
        self, org_id: uuid.UUID, roles: Mapping[uuid.UUID, ProjectRole]
    ) -> dict[uuid.UUID, InitiativeAccessRow]:
        """Initiatives with a member project in ``roles``, and whether a contributor role on one makes the caller a
        member who may change them (R22.2)."""
        members: dict[uuid.UUID, set[uuid.UUID]] = {}
        for initiative_id, project_id in await self._d.initiatives.memberships(org_id):
            members.setdefault(initiative_id, set()).add(project_id)
        visible = {iid: pids for iid, pids in members.items() if pids & roles.keys()}
        slugs = await self.initiative_slugs(org_id, visible)
        return {
            iid: InitiativeAccessRow(
                iid,
                slugs.get(iid, ""),
                any(roles[p].at_least(ProjectRole.CONTRIBUTOR) for p in pids if p in roles),
                frozenset(pids),
            )
            for iid, pids in visible.items()
        }

    async def initiatives_by_id(
        self, org_id: uuid.UUID, initiative_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> list[Initiative]:
        """The initiatives by id; as of ``moment``, those that existed then, as they stood then."""
        found = [await self._d.initiatives.get(org_id, iid, moment=moment) for iid in initiative_ids]
        return [initiative for initiative in found if initiative is not None]

    async def initiative_slugs(self, org_id: uuid.UUID, initiative_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
        found = [await self._d.initiatives.get(org_id, iid) for iid in initiative_ids]
        return {initiative.id: initiative.slug for initiative in found if initiative is not None}

    async def initiative_project_ids(self, org_id: uuid.UUID, initiative_id: uuid.UUID) -> list[uuid.UUID]:
        return [w.project_id for w in await self._members(org_id, initiative_id)]

    async def initiative(
        self, principal: Principal, initiative_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> InitiativeView:
        """The initiative a reader of a member project may see now; as of ``moment``, as it stood then (404
        ``did_not_exist_as_of`` when it was created after it)."""
        initiative, members, roles = await self._require_initiative(principal, initiative_id, write=False)
        if moment is None:
            return await self._initiative_view(principal, initiative, members, roles)
        past = await self._d.initiatives.get(principal.org_id, initiative_id, moment=moment)
        if past is None:
            raise NotFound.did_not_exist("initiative", moment.committed_at)
        members = await self._members(principal.org_id, initiative_id, moment=moment)
        return await self._initiative_view(principal, past, members, roles, moment=moment)

    async def write_initiative_section(
        self,
        principal: Principal,
        initiative_id: uuid.UUID,
        section: SectionKey | str,
        text: str,
        *,
        reason: str,
        based_on: int | None,
        title: str | None = None,
    ) -> InitiativeSection:
        """``updateInitiativeSection``: one section an initiative's fields do not hold (decisions and gotchas,
        links, or ``other-<slug>`` with its title on its first write), by a contributor of a member project, against
        the version read, as a note's section is written (D130, D131)."""
        await self._require_initiative(principal, initiative_id, write=True)
        key = section if isinstance(section, SectionName | OtherSection) else initiative_section_key(section)
        if len(text) > SECTION_LIMIT:
            raise ValidationFailed("A section is at most 50,000 characters.", errors=[("/text", "too long")])
        body = await self._text(principal, "text", text, SECTION_LIMIT)
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        stored, events = await self.store_initiative_section(
            principal, initiative_id, key, body, based_on=based_on, reason=why, title=title
        )
        await self._record(principal, ChainRef.initiative(initiative_id), events, project_id=None)
        return stored

    async def store_initiative_section(
        self,
        principal: Principal,
        initiative_id: uuid.UUID,
        key: SectionKey,
        body: TextField,
        *,
        based_on: int | None,
        reason: TextField | None,
        title: str | None,
        current: InitiativeSection | Unset | None = UNSET,
    ) -> tuple[InitiativeSection, list[DomainEvent]]:
        """Write or revise one initiative section, written by the principal's attribution, and answer its events for
        the caller to record. ``current`` is the section as the caller already read it, else it is read here. A new
        section of kind other needs room: at most 30, counted while the initiative's row is locked."""
        org_id = principal.org_id
        if isinstance(current, Unset):
            found = await self._d.initiatives.sections(org_id, initiative_id)
            current = next((s for s in found if s.section.value == key.value), None)
        now = await self._d.clock.now()
        if current is None:
            if isinstance(key, OtherSection):
                await self._d.initiatives.lock(org_id, initiative_id)
                others = [
                    s
                    for s in await self._d.initiatives.sections(org_id, initiative_id)
                    if isinstance(s.section, OtherSection)
                ]
                if len(others) >= MAX_OTHER_SECTIONS:
                    raise ValidationFailed(
                        f"An initiative holds at most {MAX_OTHER_SECTIONS} sections of kind other.",
                        errors=[("/section", "too many sections of kind other")],
                    )
            written, events = InitiativeSection.write(
                org_id, initiative_id, key, body, based_on, now, reason, by=principal.attribution(), title=title
            )
            await self._d.initiatives.add_section(written)
            return written, events
        stored = current.version
        events = current.revise(
            body, based_on=based_on, now=now, reason=reason, by=principal.attribution(), title=title
        )
        await self._d.initiatives.save_section(current, based_on=stored)
        return current, events

    async def list_initiatives(
        self,
        principal: Principal,
        *,
        limit: int | None,
        cursor: str | None,
        status: str | None = None,
        project_id: uuid.UUID | None = None,
        moment: AsOf | None = None,
    ) -> Page[InitiativeView]:
        """``listInitiatives``; as of ``moment``, the initiatives with a member project then, each as it stood."""
        require_scope(principal, Scope.READ)
        roles = await self.access.roles(principal)
        query = InitiativeQuery(visible=frozenset(roles), status=status, project_id=project_id)
        page = await self._d.initiatives.list(principal.org_id, query, PageRequest.of(limit, cursor), moment=moment)
        views = [
            await self._initiative_view(
                principal, item, await self._members(principal.org_id, item.id, moment=moment), roles, moment=moment
            )
            for item in page.items
        ]
        return Page(views, page.next_cursor)

    async def create_initiative(
        self,
        principal: Principal,
        *,
        slug: str,
        name: str,
        project_ids: Sequence[uuid.UUID],
        goal: str | None = None,
        scope_in: str | None = None,
        scope_out: str | None = None,
        imported: bool = False,
    ) -> InitiativeView:
        require_scope(principal, Scope.WORK)
        roles = await self.access.roles(principal)
        for project_id in project_ids:
            if project_id not in roles:
                raise NotFound("project")
            if not roles[project_id].at_least(ProjectRole.CONTRIBUTOR):
                raise Forbidden("Creating an initiative needs contributor rights on every listed project.")
        initiative, workstreams, events = Initiative.create(
            id=uuid7(),
            org_id=principal.org_id,
            slug=slug,
            name=name,
            goal=await self._optional_text(principal, "goal", goal, LONG_TEXT_LIMIT),
            scope_in=await self._optional_text(principal, "scope_in", scope_in, LONG_TEXT_LIMIT),
            scope_out=await self._optional_text(principal, "scope_out", scope_out, LONG_TEXT_LIMIT),
            project_ids=list(project_ids),
            now=await self._d.clock.now(),
            imported=imported,
        )
        await self._d.initiatives.add(initiative)
        for workstream in workstreams:
            await self._d.initiatives.add_workstream(workstream)
        await self._record(principal, ChainRef.initiative(initiative.id), events, project_id=None)
        return await self._initiative_view(principal, initiative, workstreams, roles)

    async def update_initiative(
        self,
        principal: Principal,
        initiative_id: uuid.UUID,
        *,
        reason: str,
        based_on: int | None,
        name: str | Unset = UNSET,
        status: str | Unset = UNSET,
        goal: str | Unset = UNSET,
        scope_in: str | Unset = UNSET,
        scope_out: str | Unset = UNSET,
        current_state: str | Unset = UNSET,
    ) -> InitiativeView:
        initiative, members, roles = await self._require_initiative(principal, initiative_id, write=True)

        async def text(field_name: str, value: str | Unset) -> TextField | Unset | None:
            if isinstance(value, Unset):
                return UNSET
            return await self._optional_text(principal, field_name, value, LONG_TEXT_LIMIT)

        changes = InitiativeChanges(
            name=name,
            status=status,
            goal=await text("goal", goal),
            scope_in=await text("scope_in", scope_in),
            scope_out=await text("scope_out", scope_out),
            current_state=await text("current_state", current_state),
        )
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        stored = initiative.version
        events = initiative.change(changes, based_on=based_on, reason=why)
        await self._d.initiatives.save(initiative, based_on=stored)
        await self._record(principal, ChainRef.initiative(initiative.id), events, project_id=None)
        return await self._initiative_view(principal, initiative, members, roles)

    async def join_initiative(
        self, principal: Principal, initiative_id: uuid.UUID, project_id: uuid.UUID, *, reason: str
    ) -> Workstream:
        initiative, _, roles = await self._require_initiative(principal, initiative_id, write=True)
        if project_id not in roles:
            raise NotFound("project")
        if not roles[project_id].at_least(ProjectRole.CONTRIBUTOR):
            raise Forbidden("Joining needs contributor rights on the joining project.")
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        now = await self._d.clock.now()
        existing = await self._d.initiatives.workstream(principal.org_id, initiative_id, project_id)
        if existing is None:
            workstream = Workstream.join(principal.org_id, initiative_id, project_id, now)
            await self._d.initiatives.add_workstream(workstream)
        else:
            stored = existing.version
            existing.rejoin(now)
            await self._d.initiatives.save_workstream(existing, based_on=stored)
            workstream = existing
        events = _with_texts([initiative.joined(project_id)], why)
        await self._record(principal, ChainRef.initiative(initiative_id), events, project_id=project_id)
        return workstream

    async def leave_initiative(self, principal: Principal, initiative_id: uuid.UUID, project_id: uuid.UUID) -> None:
        initiative, members, _ = await self._require_initiative(principal, initiative_id, write=False)
        await self.access.require(principal, project_id, ProjectRole.MAINTAINER, scope=Scope.WORK)
        workstream = next((w for w in members if w.project_id == project_id), None)
        if workstream is None:
            raise NotFound("workstream")
        if len(members) == 1:
            raise ValidationFailed(
                "The last member project cannot leave; archive the initiative instead.",
                errors=[("/project", "last member")],
            )
        stored = workstream.version
        workstream.leave(await self._d.clock.now())
        await self._d.initiatives.save_workstream(workstream, based_on=stored)
        await self._record(
            principal, ChainRef.initiative(initiative_id), [initiative.left(project_id)], project_id=project_id
        )

    async def put_workstream(
        self,
        principal: Principal,
        initiative_id: uuid.UUID,
        project_id: uuid.UUID,
        *,
        state: str,
        owner_member_id: uuid.UUID | None,
        next_step: str | None,
        based_on: int | None,
        reason: str | None = None,
    ) -> Workstream:
        await self._require_initiative(principal, initiative_id, write=True)
        workstream = await self._d.initiatives.workstream(principal.org_id, initiative_id, project_id)
        if workstream is None or not workstream.member:
            raise NotFound("workstream")
        if owner_member_id is not None and owner_member_id not in await self._d.directory.members(
            principal.org_id, [owner_member_id]
        ):
            raise ValidationFailed("No such member.", errors=[("/owner", "unknown member")])
        parse_enum(WorkstreamState, state, "/state")
        step = await self._optional_text(principal, "next_step", next_step, NEXT_STEP_LIMIT)
        why = await self._optional_text(principal, "reason", reason, REASON_LIMIT)
        stored = workstream.version
        events = workstream.put(
            owner_member_id=owner_member_id, state=state, next_step=step, based_on=based_on, reason=why
        )
        await self._d.initiatives.save_workstream(workstream, based_on=stored)
        await self._record(principal, ChainRef.initiative(initiative_id), events, project_id=project_id)
        return workstream

    async def _owner_is_member(self, org_id: uuid.UUID, initiative_id: uuid.UUID, owner_project_id: uuid.UUID) -> None:
        if owner_project_id not in await self.initiative_project_ids(org_id, initiative_id):
            raise ValidationFailed(
                "The owner project is a member project of the initiative.", errors=[("/owner_project", "not a member")]
            )

    async def record_contract(
        self,
        principal: Principal,
        initiative_id: uuid.UUID,
        *,
        kind: str,
        name: str,
        version_label: str,
        owner_project_id: uuid.UUID,
        description: str | None = None,
    ) -> InitiativeContract:
        await self._require_initiative(principal, initiative_id, write=True)
        await self._owner_is_member(principal.org_id, initiative_id, owner_project_id)
        contract, events = InitiativeContract.record(
            id=uuid7(),
            org_id=principal.org_id,
            initiative_id=initiative_id,
            kind=kind,
            name=name,
            version_label=version_label,
            owner_project_id=owner_project_id,
            description=await self._optional_text(principal, "description", description, LONG_TEXT_LIMIT),
            now=await self._d.clock.now(),
        )
        await self._d.initiatives.add_contract(contract)
        await self._record(principal, ChainRef.initiative(initiative_id), events, project_id=None)
        return contract

    async def update_contract(
        self,
        principal: Principal,
        initiative_id: uuid.UUID,
        contract_id: uuid.UUID,
        *,
        kind: str,
        name: str,
        version_label: str,
        owner_project_id: uuid.UUID,
        description: str | None,
        based_on: int | None,
        reason: str | None = None,
    ) -> InitiativeContract:
        await self._require_initiative(principal, initiative_id, write=True)
        contract = await self._d.initiatives.contract(principal.org_id, contract_id)
        if contract is None or contract.initiative_id != initiative_id:
            raise NotFound("contract")
        await self._owner_is_member(principal.org_id, initiative_id, owner_project_id)
        stored = contract.version
        events = contract.update(
            kind=kind,
            name=name,
            version_label=version_label,
            owner_project_id=owner_project_id,
            description=await self._optional_text(principal, "description", description, LONG_TEXT_LIMIT),
            based_on=based_on,
            reason=await self._optional_text(principal, "reason", reason, REASON_LIMIT),
        )
        await self._d.initiatives.save_contract(contract, based_on=stored)
        await self._record(principal, ChainRef.initiative(initiative_id), events, project_id=None)
        return contract

    async def record_risk(
        self,
        principal: Principal,
        initiative_id: uuid.UUID,
        *,
        title: str,
        likelihood: str,
        impact: str,
        status: str | None = None,
        mitigation: str | None = None,
    ) -> Risk:
        await self._require_initiative(principal, initiative_id, write=True)
        risk, events = Risk.record(
            id=uuid7(),
            org_id=principal.org_id,
            initiative_id=initiative_id,
            title=title,
            likelihood=likelihood,
            impact=impact,
            status=status,
            mitigation=await self._optional_text(principal, "mitigation", mitigation, LONG_TEXT_LIMIT),
            now=await self._d.clock.now(),
        )
        await self._d.initiatives.add_risk(risk)
        await self._record(principal, ChainRef.initiative(initiative_id), events, project_id=None)
        return risk

    async def update_risk(
        self,
        principal: Principal,
        initiative_id: uuid.UUID,
        risk_id: uuid.UUID,
        *,
        title: str,
        likelihood: str,
        impact: str,
        status: str | None,
        mitigation: str | None,
        based_on: int | None,
        reason: str | None = None,
    ) -> Risk:
        await self._require_initiative(principal, initiative_id, write=True)
        risk = await self._d.initiatives.risk(principal.org_id, risk_id)
        if risk is None or risk.initiative_id != initiative_id:
            raise NotFound("risk")
        stored = risk.version
        events = risk.update(
            title=title,
            likelihood=likelihood,
            impact=impact,
            status=status,
            mitigation=await self._optional_text(principal, "mitigation", mitigation, LONG_TEXT_LIMIT),
            based_on=based_on,
            reason=await self._optional_text(principal, "reason", reason, REASON_LIMIT),
        )
        await self._d.initiatives.save_risk(risk, based_on=stored)
        await self._record(principal, ChainRef.initiative(initiative_id), events, project_id=None)
        return risk

    # -- reported operations -------------------------------------------------------------------------------------

    async def report_operation(
        self,
        principal: Principal,
        *,
        kind: str,
        target: str | None,
        project_id: uuid.UUID | None,
        at: dt.datetime | None = None,
        original_member: uuid.UUID | None = None,
        scope: Scope = Scope.WORK,
    ) -> uuid.UUID:
        """A devkit operation (worktree removal, cleanup, adoption) on the organization chain; answers the entry's
        id. The importer reports a log line with its original member and the import scope."""
        require_scope(principal, scope)
        if project_id is not None:
            if scope is Scope.IMPORT:
                if await self._d.projects.get(principal.org_id, project_id) is None:
                    raise NotFound("project")
            else:
                await self.access.require(principal, project_id, ProjectRole.CONTRIBUTOR)
        payload = {
            "kind": bounded_text(kind, pointer="/kind", minimum=1, maximum=60),
            "target": bounded_text(target, pointer="/target", minimum=1, maximum=300) if target else None,
            "original_member": str(original_member) if original_member is not None else None,
        }
        event = DomainEvent("operation.reported", "org", principal.org_id, payload)
        client = ClientInfo(time=at) if at is not None else None
        entries = await self._d.journal.record(
            principal.org_id,
            ChainRef.organization(principal.org_id),
            [event],
            principal.attribution(),
            project_id=project_id,
            client=client,
        )
        return entries[0].id
