"""The portfolio's published interface (layout.md rule 3): projects, roles, visibility, policy and initiatives as
other contexts need them, and the devkit importer's entry points (``imports.py``). Everything runs in the caller's
unit of work.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Any

from pyfly.container import service

from baton_server.journal.application.api import AsOf
from baton_server.portfolio.application.access import remembering_roles, require_scope
from baton_server.portfolio.application.bodies import (
    PortfolioBodies,
    milestone_ref,
    project_body,
    risk_authors,
    risk_body,
)
from baton_server.portfolio.application.imports import ImportHistory, PortfolioImports
from baton_server.portfolio.application.milestones import MilestoneService, MilestoneView
from baton_server.portfolio.application.moves import ProjectMoves
from baton_server.portfolio.application.ports import NoteFacts, SourceBindings, unique_places
from baton_server.portfolio.application.services import EffectivePolicy, GrantRestored, PortfolioService, Resolution
from baton_server.portfolio.application.services import InitiativeAccessRow as InitiativeAccess
from baton_server.portfolio.application.sources import DocumentIdentity, SourceService
from baton_server.portfolio.domain.events import BindingChanged, PolicyChanged, ProjectAccessChanged, ProjectArchived
from baton_server.portfolio.domain.initiatives import Risk
from baton_server.portfolio.domain.notes import NoteSection, section_key
from baton_server.portfolio.domain.projects import Project, ProjectStatus, Visibility, due_cutoff, is_overdue
from baton_server.portfolio.domain.sources import Binding
from baton_server.shared.kernel.errors import Forbidden, NotFound
from baton_server.shared.kernel.principal import OrgRole, Principal, ProjectRole, Scope

type Body = dict[str, Any]

__all__ = [
    "BindingChanged",
    "DocumentIdentity",
    "EffectivePolicy",
    "GrantRestored",
    "ImportHistory",
    "InitiativeAccess",
    "InitiativeSummary",
    "NoteFacts",
    "NoteSection",
    "PolicyChanged",
    "PortfolioApi",
    "ProjectAccessChanged",
    "ProjectArchived",
    "ProjectInfo",
    "Resolution",
    "SourceBinding",
    "SourceRef",
    "due_cutoff",
    "is_overdue",
    "risk_authors",
    "risk_body",
    "unique_places",
]


@dataclass(frozen=True, slots=True)
class SourceRef:
    """A source as other contexts name it: its kind, the name the portfolio shows (its display URL), and the projects
    its live bindings name (a session's place, ADR 0044 decision 11)."""

    id: uuid.UUID
    kind: str
    name: str
    project_ids: frozenset[uuid.UUID]


@dataclass(frozen=True, slots=True)
class InitiativeSummary:
    id: uuid.UUID
    slug: str
    name: str
    status: str


@dataclass(frozen=True, slots=True)
class ProjectInfo:
    id: uuid.UUID
    key: str
    name: str
    team_id: uuid.UUID
    visibility: Visibility
    status: ProjectStatus
    role: ProjectRole | None
    stack: tuple[str, ...] = ()
    priority: str = "normal"
    open_to_take_default: bool = False
    """Whether the project's new plans start open to take (R56.2, R58.2)."""

    @classmethod
    def of(cls, project: Project, role: ProjectRole | None) -> ProjectInfo:
        return cls(
            project.id,
            project.key,
            project.name,
            project.team_id,
            project.visibility,
            project.status,
            role,
            tuple(project.stack),
            project.priority.value,
            project.open_to_take_default,
        )

    @property
    def archived(self) -> bool:
        return self.status is ProjectStatus.ARCHIVED


@dataclass(frozen=True, slots=True)
class SourceBinding:
    """The project a path of a source belongs to, for coordination's claims."""

    project_id: uuid.UUID
    source_kind: str
    archived: bool
    base_uri: str | None = None
    """A folder's synced library (``Source.base_uri``): its claims share the library's scope (ADR 0031, D75)."""
    project_name: str | None = field(default=None, compare=False)
    """The project's name, for a refusal that names it; two answers for one binding are equal whatever it is."""
    source: SourceRef | None = field(default=None, compare=False)
    """The path's source as ``source_refs`` names it, from the same read: a check names its claims' source by it."""


def _path_bindings(bound: SourceBindings, found: Mapping[str, Binding]) -> dict[str, SourceBinding]:
    """Each path's binding with its project and its source, as one read of the source found them."""
    source = bound.source
    ref = SourceRef(source.id, source.kind.value, source.display_url, frozenset(b.project_id for b in bound.bindings))
    answers: dict[str, SourceBinding] = {}
    for path, binding in found.items():
        project = bound.projects.get(binding.project_id)
        if project is not None:
            answers[path] = SourceBinding(
                binding.project_id,
                source.kind.value,
                archived=project.access.status is ProjectStatus.ARCHIVED,
                base_uri=source.base_uri,
                project_name=project.name,
                source=ref,
            )
    return answers


@service
class PortfolioApi:
    def __init__(
        self,
        service: PortfolioService,
        milestones: MilestoneService | None = None,
        sources: SourceService | None = None,
        bodies: PortfolioBodies | None = None,
        moves: ProjectMoves | None = None,
    ) -> None:
        self._service = service
        self._imports = PortfolioImports(service, milestones)
        self._milestones = milestones
        self._sources = sources
        self._bodies = bodies
        self._moves = moves

    async def work_to_hand_over(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], project_ids: Collection[uuid.UUID]
    ) -> Body:
        """The contract's ``WorkToHandOver`` of these members in these projects (R59.4, D190): each person in name
        order with their open items, locks, claims, parked claims, steps in other people's runs and take requests.
        A team removal's preview passes the team's projects where the member keeps no other role."""
        if self._moves is None or self._bodies is None:
            raise LookupError("PortfolioApi was built without the work to hand over")
        people = await self._moves.work_to_hand_over(org_id, member_ids, project_ids)
        return await self._bodies.work_to_hand_over(org_id, people)

    async def projects_kept_by_grant(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> frozenset[uuid.UUID]:
        """Those of ``project_ids`` where the member's own grant lets them work (contributor or maintainer): a team
        removal's preview leaves their work there, as the handover does."""
        wanted = set(project_ids)
        grants = await self._service.deps.grants.for_member(org_id, member_id)
        return frozenset(
            grant.project_id
            for grant in grants
            if grant.project_id in wanted and grant.role.at_least(ProjectRole.CONTRIBUTOR)
        )

    async def lower_grant_after_restore(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        member_id: uuid.UUID,
        role: ProjectRole | None,
        receiver_id: uuid.UUID | None,
    ) -> GrantRestored:
        """A grant removed or lowered after a restore's moment, applied again by the system in the caller's unit
        (``baton-server revocations reapply``): never added or raised; the member's open work moves to
        ``receiver_id`` when they may still take it (``PortfolioService.lower_grant_after_restore``)."""
        return await self._service.lower_grant_after_restore(org_id, project_id, member_id, role, receiver_id)

    async def works_in(self, org_id: uuid.UUID, member_id: uuid.UUID) -> frozenset[uuid.UUID]:
        """The projects where the member's team role or grant lets them work (contributor or more): where a handover
        may give them work."""
        held = (await self._service.access.projects_of_members(org_id, [member_id])).get(member_id, frozenset())
        working: set[uuid.UUID] = set()
        for project_id in sorted(held, key=str):
            if member_id in await self._service.access.members_with_role(
                org_id, project_id, ProjectRole.CONTRIBUTOR, [member_id]
            ):
                working.add(project_id)
        return frozenset(working)

    # -- milestones (R58.5) ------------------------------------------------------------------------------------------

    def _milestone_service(self) -> MilestoneService:
        if self._milestones is None:
            raise LookupError("PortfolioApi was built without its milestones")
        return self._milestones

    async def require_milestone(self, principal: Principal, milestone_id: uuid.UUID, *, project_id: uuid.UUID) -> None:
        """422 unless the milestone is one of the project's (an item or a plan names at most one)."""
        await self._milestone_service().require_milestone(principal, milestone_id, project_id=project_id)

    async def milestone_refs(self, org_id: uuid.UUID, milestone_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Body]:
        """The contract's ``MilestoneRef`` bodies of these milestones; unknown ids are absent."""
        if self._milestones is None or not milestone_ids:
            return {}
        found = await self._milestones.many(org_id, milestone_ids)
        return {milestone.id: milestone_ref(milestone) for milestone in found.values()}

    async def milestone_names(self, principal: Principal, milestone_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
        """The names of the milestones of projects the caller may see (``getMilestone``); the others are absent."""
        if self._milestones is None or not milestone_ids:
            return {}
        found = await self._milestones.many(principal.org_id, milestone_ids)
        visible = await self.visible_projects(principal)
        return {milestone.id: milestone.name for milestone in found.values() if milestone.project_id in visible}

    async def open_milestones(self, principal: Principal, project_id: uuid.UUID) -> list[Body]:
        """The project's open milestones as ``Milestone`` bodies, by due date then name, their counts over the
        projects the reader may see (the project overview, R58.9)."""
        if self._milestones is None or self._bodies is None:
            return []
        views: list[MilestoneView] = []
        cursor: str | None = None
        while True:
            page = await self._milestones.list(principal, project_id, state="open", limit=200, cursor=cursor)
            views.extend(page.items)
            if page.next_cursor is None:
                break
            cursor = page.next_cursor
        return await self._bodies.milestones(principal.org_id, views)

    async def project_time_zones(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, str | None]:
        """Each project's own time zone (None: the organization's) for its due dates (D148)."""
        found = await self._service.projects_by_id(org_id, project_ids)
        return {project.id: project.time_zone for project in found.values()}

    # -- documents (ADR 0031) ----------------------------------------------------------------------------------------

    async def document_identity(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, uri: str | None = None, provider_id: str | None = None
    ) -> DocumentIdentity | None:
        """The registered documents library of the project that holds a document named by its URI or its
        provider id, how the library compares paths, and the alias that pairs them; None when no library of the
        project holds it (claim alias resolution, one claim scope per library)."""
        if self._sources is None:
            raise LookupError("PortfolioApi was built without its sources")
        return await self._sources.document_identity(org_id, project_id, uri=uri, provider_id=provider_id)

    async def roles(self, principal: Principal) -> dict[uuid.UUID, ProjectRole]:
        """Every project the caller may see and the caller's role on it (C-SN-03)."""
        return await self._service.access.roles(principal)

    def remembering_roles(self, principal: Principal) -> AbstractContextManager[None]:
        """For the block, the caller's roles are read once and every check of its projects shares them (a read made
        of many lists, such as the briefing, that changes no team, grant or project)."""
        return remembering_roles(principal)

    async def visible_projects(self, principal: Principal) -> frozenset[uuid.UUID]:
        return await self._service.access.visible(principal)

    async def active_project_ids(self, org_id: uuid.UUID) -> list[uuid.UUID]:
        """Every project of the organization that is not archived, by id, in any unit (the organization's timers)."""
        return await self._service.access.active_projects(org_id)

    async def team_projects(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[ProjectInfo]:
        """The projects the team owns, archived ones included, by key then id (a team is archived only once none of
        them is active, R59.1)."""
        return [ProjectInfo.of(project, None) for project in await self._service.access.team_projects(org_id, team_id)]

    async def projects_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, frozenset[uuid.UUID]]:
        """For each member, the projects that are not archived where they hold a role through the project's team or a
        grant (never organization-wide visibility or the admin role): who shares a project with whom (D152)."""
        return await self._service.access.projects_of_members(org_id, member_ids)

    async def members_with_role(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        role: ProjectRole,
        *,
        among: Collection[uuid.UUID] | None = None,
    ) -> frozenset[uuid.UUID]:
        """The active members who hold at least ``role`` on the project through its team or a grant (step approvers,
        R37.9; who may work in it, R54.1), restricted to ``among`` when given. Organization admins are not listed
        unless the project's team or a grant names them."""
        return await self._service.access.members_with_role(org_id, project_id, role, among)

    async def leads_of(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, among: Collection[uuid.UUID] | None = None
    ) -> frozenset[uuid.UUID]:
        """The active members who lead the project's owning team, restricted to ``among`` when given: who gives an
        approval by lead (D881). A grant, even of maintainer, never makes a lead."""
        return await self._service.access.project_leads(org_id, project_id, among)

    async def audience(
        self,
        org_id: uuid.UUID,
        project_ids: Collection[uuid.UUID],
        people: Mapping[uuid.UUID, OrgRole],
        *,
        organization: bool = False,
    ) -> frozenset[uuid.UUID]:
        """Of ``people`` (``IdentityApi.people_roles``), those who may see at least one of the projects, auditors left
        out: whom confirmed imported lessons reach (D98). Every admin, the owning teams' people and the members
        granted a role; everyone when a project has organization visibility, or with ``organization`` (the
        organization's own lessons)."""
        return await self._service.access.audience(org_id, project_ids, people, organization)

    async def require_project(
        self,
        principal: Principal,
        project_id: uuid.UUID,
        role: ProjectRole,
        *,
        scope: Scope | None = None,
        writable: bool = False,
    ) -> ProjectInfo:
        """404 when invisible, 403 below ``role`` or without ``scope``, 409 archived-project when ``writable``."""
        project, held = await self._service.access.require(principal, project_id, role, scope=scope)
        if writable:
            project.ensure_writable()
        return ProjectInfo.of(project, held)

    async def projects(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, ProjectInfo]:
        """Projects by id with no role (for rendering references the caller was already allowed to read); as of
        ``moment``, those that existed then, as they stood then."""
        found = await self._service.projects_by_id(org_id, project_ids, moment=moment)
        return {project.id: ProjectInfo.of(project, None) for project in found.values()}

    async def project_of_path(self, org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> SourceBinding | None:
        """The project whose binding of the source covers ``path`` (longest prefix wins), None when no binding of
        the source covers it."""
        return (await self.projects_of_paths(org_id, source_id, [path])).get(path)

    async def projects_of_paths(
        self, org_id: uuid.UUID, source_id: uuid.UUID, paths: Sequence[str]
    ) -> dict[str, SourceBinding]:
        """``project_of_path`` for many paths of one source, from one read of the source, its bindings and their
        projects (D949): each path's covering binding (longest prefix wins); a path no binding covers is absent."""
        bound, found = await self._service.bindings_of_paths(org_id, source_id, paths)
        return _path_bindings(bound, found) if bound is not None else {}

    async def projects_of_paths_with_roles(
        self, principal: Principal, source_id: uuid.UUID, paths: Sequence[str]
    ) -> tuple[dict[str, SourceBinding], dict[uuid.UUID, ProjectRole]]:
        """``projects_of_paths`` in the caller's organization, and the caller's role on each project of those paths
        that it may see (as ``roles`` answers it), from the same read of their projects (a check's paths)."""
        bound, found = await self._service.bindings_of_paths(principal.org_id, source_id, paths)
        if bound is None:
            return {}, {}
        answers = _path_bindings(bound, found)
        rows = {answer.project_id: bound.projects[answer.project_id].access for answer in answers.values()}
        return answers, await self._service.access.roles_on(principal, list(rows.values()))

    async def single_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        """The source of a project with exactly one binding (a resource named by its project), else None."""
        return await self._service.single_source(org_id, project_id)

    async def first_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        """The project's first bound source, as ``listBindings`` lists them (bound first): where a session that names
        only its project works; None for a project with no source yet."""
        return await self._service.first_source(org_id, project_id)

    async def project_bodies(
        self, principal: Principal, project_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """The contract's ``Project`` bodies of the projects among ``project_ids`` the caller may see."""
        views = await self._service.project_views(principal, project_ids)
        if self._bodies is None:
            return {view.project.id: project_body(view) for view in views}
        bodies = await self._bodies.projects(principal.org_id, views)
        return {view.project.id: body for view, body in zip(views, bodies, strict=True)}

    async def source_refs(self, org_id: uuid.UUID, source_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, SourceRef]:
        """Each known source of the batch with its kind, name and bound projects; unknown ids are absent."""
        found = await self._service.sources_with_bindings(org_id, source_ids)
        return {
            source.id: SourceRef(source.id, source.kind.value, source.display_url, projects)
            for source, projects in found
        }

    async def dataset_source(
        self, org_id: uuid.UUID, project_id: uuid.UUID, namespace: str, name: str
    ) -> uuid.UUID | None:
        """The project's bound dataset source a dataset claim names by its namespace and name (D271): the one at that
        address, else the longest bound object storage prefix over it; None when the project binds neither."""
        return await self._service.dataset_source(org_id, project_id, namespace, name)

    async def git_sources(self, org_id: uuid.UUID, project_id: uuid.UUID) -> list[uuid.UUID]:
        """The project's git repositories in binding order, for records that need one (a reported merge)."""
        return await self._service.git_sources(org_id, project_id)

    async def note_section(self, principal: Principal, project_id: uuid.UUID, section: str) -> NoteSection | None:
        """One section of a project's note the caller may read (the briefing's current-state digest)."""
        await self._service.access.require(principal, project_id, ProjectRole.VIEWER)
        return await self._service.note_section(principal.org_id, project_id, section_key(section))

    async def effective_policy(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> EffectivePolicy:
        return await self._service.effective_policy(org_id, project_id)

    async def resolve(self, principal: Principal, *, remote: str, path: str | None) -> Resolution:
        return await self._service.resolve(principal, remote=remote, path=path)

    async def initiatives(self, principal: Principal) -> dict[uuid.UUID, InitiativeAccess]:
        """Initiatives the caller may read (a member project it may see), and whether it may change each."""
        roles = await self._service.access.roles(principal)
        return await self._service.initiative_access(principal.org_id, roles)

    async def require_initiative(
        self, principal: Principal, initiative_id: uuid.UUID, *, write: bool, scope: Scope | None = None
    ) -> InitiativeAccess:
        """404 when invisible, 403 without ``scope`` (``work`` for a write, ``read`` otherwise, unless named, as the
        importer names ``import`` and a plan ``plans``) or, for a write, without a member project's contributor role.
        A write never names ``read``, which a read-only token holds. Whether the initiative exists for the caller is
        decided before the scope, as ``require_project`` does, so a token without the scope learns nothing of an
        initiative, or of a record of one, it may not see (R1.5)."""
        needed = scope or (Scope.WORK if write else Scope.READ)
        if write and needed is Scope.READ:
            raise ValueError("a write of an initiative's records names a writing scope, never read")
        access = (await self.initiatives(principal)).get(initiative_id)
        if access is None:
            raise NotFound("initiative")
        require_scope(principal, needed)
        if write and not access.member:
            raise Forbidden("Contributors or maintainers of a member project change its records (R22.2).")
        return access

    async def initiative_scope(
        self, principal: Principal, initiative_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> tuple[frozenset[uuid.UUID], Sequence[Risk]]:
        """The initiative's member projects and its risks, for a reader of one member project (404 otherwise); as of
        ``moment``, as they stood then (404 ``did_not_exist_as_of`` for an initiative created after it)."""
        view = await self._service.initiative(principal, initiative_id, moment=moment)
        return frozenset(workstream.project_id for workstream in view.workstreams), view.risks

    async def initiative_summaries(
        self, org_id: uuid.UUID, initiative_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, InitiativeSummary]:
        """The initiatives by id; as of ``moment``, those that existed then, as they stood then."""
        found = await self._service.initiatives_by_id(org_id, initiative_ids, moment=moment)
        return {i.id: InitiativeSummary(i.id, i.slug, i.name, i.status.value) for i in found}

    async def initiative_slugs(
        self, org_id: uuid.UUID, initiative_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, str]:
        return await self._service.initiative_slugs(org_id, initiative_ids)

    # -- the devkit importer (ADR 0015, D67): upserts by devkit key in the importer's batch unit --------------------

    async def project_ids_by_key(self, principal: Principal, keys: Sequence[str]) -> dict[str, uuid.UUID]:
        return await self._imports.project_ids_by_key(principal, keys)

    async def initiative_ids_by_slug(self, principal: Principal, slugs: Sequence[str]) -> dict[str, uuid.UUID]:
        return await self._imports.initiative_ids_by_slug(principal, slugs)

    async def import_project(
        self,
        principal: Principal,
        *,
        key: str,
        name: str,
        remote_url: str | None,
        default_branch: str | None,
        stack: Sequence[str],
        commands: Mapping[str, str],
        tags: Sequence[str],
        original_time: dt.datetime | None,
        original_member: uuid.UUID | None,
    ) -> uuid.UUID:
        return await self._imports.import_project(
            principal,
            key=key,
            name=name,
            remote_url=remote_url,
            default_branch=default_branch,
            stack=stack,
            commands=commands,
            tags=tags,
            original_time=original_time,
            original_member=original_member,
        )

    async def import_note(
        self,
        principal: Principal,
        project_id: uuid.UUID,
        *,
        front: Mapping[str, str | None],
        sections: Sequence[tuple[str, str, str]],
        original_time: dt.datetime | None,
        original_member: uuid.UUID | None,
    ) -> uuid.UUID:
        return await self._imports.import_note(
            principal,
            project_id,
            front=front,
            sections=sections,
            original_time=original_time,
            original_member=original_member,
        )

    async def import_initiative(
        self,
        principal: Principal,
        *,
        slug: str,
        name: str,
        status: str | None,
        project_ids: Sequence[uuid.UUID],
        goal: str | None,
        scope_in: str | None,
        scope_out: str | None,
        sections: Sequence[tuple[str, str, str]],
        original_time: dt.datetime | None,
        original_member: uuid.UUID | None,
    ) -> uuid.UUID:
        return await self._imports.import_initiative(
            principal,
            slug=slug,
            name=name,
            status=status,
            project_ids=project_ids,
            goal=goal,
            scope_in=scope_in,
            scope_out=scope_out,
            sections=sections,
            original_time=original_time,
            original_member=original_member,
        )

    async def import_delivery_policy(
        self,
        principal: Principal,
        document: Mapping[str, Any],
        *,
        project_id: uuid.UUID | None = None,
        initiative_id: uuid.UUID | None = None,
        original_time: dt.datetime | None,
        original_member: uuid.UUID | None,
        history: Sequence[ImportHistory] = (),
        source_version: int | None = None,
    ) -> tuple[uuid.UUID, bool]:
        return await self._imports.import_delivery_policy(
            principal,
            document,
            project_id=project_id,
            initiative_id=initiative_id,
            original_time=original_time,
            original_member=original_member,
            history=history,
            source_version=source_version,
        )

    async def report_operation(
        self,
        principal: Principal,
        *,
        kind: str,
        target: str | None,
        project_id: uuid.UUID | None,
        at: dt.datetime | None = None,
        original_member: uuid.UUID | None = None,
    ) -> uuid.UUID:
        """A devkit operations log line (``operation.reported``) with its original time and member; the entry's id."""
        return await self._service.report_operation(
            principal,
            kind=kind,
            target=target,
            project_id=project_id,
            at=at,
            original_member=original_member,
            scope=Scope.IMPORT,
        )
