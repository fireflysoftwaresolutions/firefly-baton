"""The portfolio's published interface (layout.md rule 3): projects, roles, visibility, policy and initiatives as
other contexts need them, and the devkit importer's entry points (``imports.py``). Everything runs in the caller's
unit of work.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pyfly.container import service

from baton_server.portfolio.application.access import require_scope
from baton_server.portfolio.application.bodies import project_body, risk_authors, risk_body
from baton_server.portfolio.application.imports import ImportHistory, PortfolioImports
from baton_server.portfolio.application.ports import NoteFacts
from baton_server.portfolio.application.services import EffectivePolicy, PortfolioService, Resolution
from baton_server.portfolio.application.services import InitiativeAccessRow as InitiativeAccess
from baton_server.portfolio.domain.events import BindingChanged, PolicyChanged, ProjectAccessChanged, ProjectArchived
from baton_server.portfolio.domain.initiatives import Risk
from baton_server.portfolio.domain.notes import NoteSection, section_key
from baton_server.portfolio.domain.projects import Project, ProjectStatus, Visibility
from baton_server.shared.kernel.errors import Forbidden, NotFound
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope

__all__ = [
    "BindingChanged",
    "EffectivePolicy",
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
    "risk_authors",
    "risk_body",
]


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


@service
class PortfolioApi:
    def __init__(self, service: PortfolioService) -> None:
        self._service = service
        self._imports = PortfolioImports(service)

    async def roles(self, principal: Principal) -> dict[uuid.UUID, ProjectRole]:
        """Every project the caller may see and the caller's role on it (C-SN-03)."""
        return await self._service.access.roles(principal)

    async def visible_projects(self, principal: Principal) -> frozenset[uuid.UUID]:
        return await self._service.access.visible(principal)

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

    async def projects(self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, ProjectInfo]:
        """Projects by id with no role (for rendering references the caller was already allowed to read)."""
        found = await self._service.projects_by_id(org_id, project_ids)
        return {project.id: ProjectInfo.of(project, None) for project in found.values()}

    async def project_of_path(self, org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> SourceBinding | None:
        """The project whose binding of the source covers ``path`` (longest prefix wins), None when no binding of
        the source covers it."""
        found = await self._service.binding_of_path(org_id, source_id, path)
        if found is None:
            return None
        binding, source = found
        projects = await self._service.projects_by_id(org_id, [binding.project_id])
        project = projects.get(binding.project_id)
        if project is None:
            return None
        return SourceBinding(binding.project_id, source.kind.value, archived=project.status is ProjectStatus.ARCHIVED)

    async def single_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        """The source of a project with exactly one binding (a resource named by its project), else None."""
        return await self._service.single_source(org_id, project_id)

    async def project_bodies(
        self, principal: Principal, project_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """The contract's ``Project`` bodies of the projects among ``project_ids`` the caller may see."""
        return {
            view.project.id: project_body(view) for view in await self._service.project_views(principal, project_ids)
        }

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
        self, principal: Principal, initiative_id: uuid.UUID, *, write: bool
    ) -> InitiativeAccess:
        require_scope(principal, Scope.WORK if write else Scope.READ)
        access = (await self.initiatives(principal)).get(initiative_id)
        if access is None:
            raise NotFound("initiative")
        if write and not access.member:
            raise Forbidden("Contributors or maintainers of a member project change its records (R22.2).")
        return access

    async def initiative_risks(self, principal: Principal, initiative_id: uuid.UUID) -> Sequence[Risk]:
        view = await self._service.initiative(principal, initiative_id)
        return view.risks

    async def initiative_summaries(
        self, org_id: uuid.UUID, initiative_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, InitiativeSummary]:
        found = await self._service.initiatives_by_id(org_id, initiative_ids)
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
    ) -> tuple[uuid.UUID, bool]:
        return await self._imports.import_delivery_policy(
            principal,
            document,
            project_id=project_id,
            initiative_id=initiative_id,
            original_time=original_time,
            original_member=original_member,
            history=history,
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
