"""Who may see and change which project: the one helper behind lists, search, reports and the trace walk (C-SN-03).

Rights are computed per call from current team roles and grants (C-BE-02), never stored. An invisible project
answers 404 like an unknown one (R1.5); a visible project the caller may not change answers 403.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Collection, Iterable, Iterator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field

from pyfly.container import service

from baton_protocol.problems import ProblemType
from baton_server.portfolio.application.ports import Directory, GrantRepository, ProjectAccessRow, ProjectRepository
from baton_server.portfolio.domain.access import TeamRole, project_role
from baton_server.portfolio.domain.projects import Project, ProjectStatus, Visibility
from baton_server.shared.kernel.assignment import Channel, channel_of
from baton_server.shared.kernel.errors import Forbidden, NotFound, PersonRequired
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, ProjectRole, Scope


def require_scope(principal: Principal, scope: Scope) -> None:
    if not principal.has_scope(scope):
        raise Forbidden(
            f"The token lacks the {scope.value} scope this operation needs.",
            slug=ProblemType.INSUFFICIENT_SCOPE,
            extensions={"scope": scope.value},
        )


def at_least(role: ProjectRole | None, needed: ProjectRole) -> bool:
    return role is not None and role.at_least(needed)


@dataclass(slots=True)
class _Remembered:
    """The roles of one caller, read at most once while a :func:`remembering_roles` block runs."""

    principal: Principal
    roles: dict[uuid.UUID, ProjectRole] | None = field(default=None)


_remembered: ContextVar[_Remembered | None] = ContextVar("baton_remembered_roles", default=None)


@contextlib.contextmanager
def remembering_roles(principal: Principal) -> Iterator[None]:
    """For the block, ``ProjectAccess.roles`` of ``principal`` reads the roles once and answers a copy of them every
    time after: for a read made of many lists that each check the caller's projects (the briefing), and that changes
    no team, grant or project while it runs. Any other caller's roles are read as always."""
    token = _remembered.set(_Remembered(principal))
    try:
        yield
    finally:
        _remembered.reset(token)


@service
class ProjectAccess:
    def __init__(self, projects: ProjectRepository, grants: GrantRepository, directory: Directory) -> None:
        self._projects = projects
        self._grants = grants
        self._directory = directory

    async def roles(self, principal: Principal) -> dict[uuid.UUID, ProjectRole]:
        """Every project the caller may see, with the caller's role on it (read once in a
        :func:`remembering_roles` block of the same caller)."""
        remembered = _remembered.get()
        if remembered is None or remembered.principal != principal:
            return await self._read_roles(principal)
        if remembered.roles is None:
            remembered.roles = await self._read_roles(principal)
        return dict(remembered.roles)

    async def roles_on(self, principal: Principal, rows: Collection[ProjectAccessRow]) -> dict[uuid.UUID, ProjectRole]:
        """``roles`` restricted to the projects of ``rows``, computed from those rows: a caller that read some
        projects' rows already (a check, with its paths' bindings) reads no row of every project."""
        remembered = _remembered.get()
        if remembered is not None and remembered.principal == principal:
            every = await self.roles(principal)
            return {row.id: every[row.id] for row in rows if row.id in every}
        return await self._roles_of(principal, rows)

    async def _read_roles(self, principal: Principal) -> dict[uuid.UUID, ProjectRole]:
        return await self._roles_of(principal, await self._projects.access_rows(principal.org_id))

    async def _roles_of(self, principal: Principal, rows: Iterable[ProjectAccessRow]) -> dict[uuid.UUID, ProjectRole]:
        teams: Mapping[uuid.UUID, str] = {}
        grants: dict[uuid.UUID, ProjectRole] = {}
        if principal.member_id is not None:
            teams = await self._directory.teams_of(principal.org_id, principal.member_id)
            grants = {
                grant.project_id: grant.role
                for grant in await self._grants.for_member(principal.org_id, principal.member_id)
            }
        roles: dict[uuid.UUID, ProjectRole] = {}
        for row in rows:
            role = self._role(principal, row, teams, grants)
            if role is not None and principal.can_see_project(row.id):
                roles[row.id] = role
        return roles

    async def members_with_role(
        self, org_id: uuid.UUID, project_id: uuid.UUID, role: ProjectRole, among: Collection[uuid.UUID] | None
    ) -> frozenset[uuid.UUID]:
        """The active members whose role on the project is at least ``role``: the owning team's lead and members and
        the members it grants a role, by the same rule as a member's own role (``project_role``). Organization admins
        are maintainers of every project but are listed only when the project's team or a grant names them."""
        project = await self._projects.get(org_id, project_id)
        if project is None:
            return frozenset()
        grants = {grant.member_id: grant.role for grant in await self._grants.for_project(org_id, project_id)}
        in_team = (await self._directory.team_roles(org_id, [project.team_id])).get(project.team_id, {})
        candidates = set(in_team) | set(grants)
        if among is not None:
            candidates &= set(among)
        people = await self._directory.members(org_id, candidates)
        held: set[uuid.UUID] = set()
        for member_id in candidates:
            person = people.get(member_id)
            if person is None or person.former:
                continue
            team_role = in_team.get(member_id)
            found = project_role(
                org_role=None,
                team_role=TeamRole(team_role) if team_role is not None else None,
                grant=grants.get(member_id),
                visibility=project.visibility,
            )
            if found is not None and found.at_least(role):
                held.add(member_id)
        return frozenset(held)

    async def project_leads(
        self, org_id: uuid.UUID, project_id: uuid.UUID, among: Collection[uuid.UUID] | None
    ) -> frozenset[uuid.UUID]:
        """The active members who lead the project's owning team (R2.11, R2.12), restricted to ``among`` when given:
        a grant never makes a lead."""
        project = await self._projects.get(org_id, project_id)
        if project is None:
            return frozenset()
        in_team = (await self._directory.team_roles(org_id, [project.team_id])).get(project.team_id, {})
        leads = {member_id for member_id, role in in_team.items() if role == TeamRole.LEAD.value}
        if among is not None:
            leads &= set(among)
        people = await self._directory.members(org_id, leads)
        return frozenset(member_id for member_id in leads if (person := people.get(member_id)) and not person.former)

    async def audience(
        self,
        org_id: uuid.UUID,
        project_ids: Collection[uuid.UUID],
        people: Mapping[uuid.UUID, OrgRole],
        organization: bool,
    ) -> frozenset[uuid.UUID]:
        """Of ``people`` (each active person with their organization role), those who may see at least one of the
        projects, auditors left out (D98): every admin, the owning teams' people and the members granted a role,
        and everyone when a project has organization visibility or ``organization`` is set."""
        seeing = frozenset(member for member, role in people.items() if role is not OrgRole.AUDITOR)
        found = await self._projects.many(org_id, list(project_ids)) if project_ids else {}
        if organization or any(project.visibility is Visibility.ORGANIZATION for project in found.values()):
            return seeing
        held = {member for member, role in people.items() if role is OrgRole.ADMIN}
        for project in found.values():
            held |= await self.members_with_role(org_id, project.id, ProjectRole.VIEWER, seeing)
        return frozenset(held)

    async def active_projects(self, org_id: uuid.UUID) -> list[uuid.UUID]:
        """Every project of the organization that is not archived, by id (the organization's timers)."""
        rows = await self._projects.access_rows(org_id)
        return sorted((row.id for row in rows if row.status is not ProjectStatus.ARCHIVED), key=str)

    async def team_projects(self, org_id: uuid.UUID, team_id: uuid.UUID) -> list[Project]:
        """The projects the team owns, archived ones included, by key then id."""
        owned = [row.id for row in await self._projects.access_rows(org_id) if row.team_id == team_id]
        found = await self._projects.many(org_id, owned) if owned else {}
        return sorted(found.values(), key=lambda project: (project.key, str(project.id)))

    async def projects_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, frozenset[uuid.UUID]]:
        """For each member, the projects that are not archived where they hold a role through the project's team or
        a grant: the rule of ``members_with_role``, without organization-wide visibility or the admin role (D152:
        who shares a project with a person)."""
        rows = [row for row in await self._projects.access_rows(org_id) if row.status is not ProjectStatus.ARCHIVED]
        held: dict[uuid.UUID, frozenset[uuid.UUID]] = {}
        for member_id in dict.fromkeys(member_ids):
            teams = await self._directory.teams_of(org_id, member_id)
            granted = {grant.project_id for grant in await self._grants.for_member(org_id, member_id)}
            held[member_id] = frozenset(row.id for row in rows if row.team_id in teams or row.id in granted)
        return held

    async def visible(self, principal: Principal) -> frozenset[uuid.UUID]:
        return frozenset(await self.roles(principal))

    async def role(self, principal: Principal, project_id: uuid.UUID) -> ProjectRole | None:
        return (await self.roles(principal)).get(project_id)

    async def require(
        self, principal: Principal, project_id: uuid.UUID, needed: ProjectRole, *, scope: Scope | None = None
    ) -> tuple[Project, ProjectRole]:
        """The project and the caller's role on it; 404 when invisible, 403 below ``needed`` or without ``scope``,
        and 403 to a viewer in an operation that refuses viewers (``Principal.viewer_refused``, ADR 0048) whatever
        ``needed`` is."""
        project = await self._projects.get(principal.org_id, project_id)
        role = await self.role(principal, project_id) if project is not None else None
        if project is None or role is None:
            raise NotFound("project")
        if scope is not None:
            require_scope(principal, scope)
        if principal.viewer_refused and role is ProjectRole.VIEWER:
            raise Forbidden("You view this project, so you cannot change it.", extensions={"role": role.value})
        if not role.at_least(needed):
            detail = (
                "You view this project, so you cannot change it."
                if role is ProjectRole.VIEWER
                else f"This needs the {needed.value} role on the project."
            )
            raise Forbidden(detail, extensions={"role": role.value})
        return project, role

    @staticmethod
    def _role(
        principal: Principal,
        row: ProjectAccessRow,
        teams: Mapping[uuid.UUID, str],
        grants: Mapping[uuid.UUID, ProjectRole],
    ) -> ProjectRole | None:
        if principal.kind is PrincipalKind.SERVICE_ACCOUNT and principal.member_id is None:
            # A service account acting for itself works like a contributor where its token reaches (R17.5).
            listed = principal.project_ids is not None and row.id in principal.project_ids
            return ProjectRole.CONTRIBUTOR if listed or row.visibility is Visibility.ORGANIZATION else None
        team_role = teams.get(row.team_id)
        return project_role(
            org_role=principal.org_role,
            team_role=TeamRole(team_role) if team_role is not None else None,
            grant=grants.get(row.id),
            visibility=row.visibility,
        )


def require_person(principal: Principal, *, console_path: str, command: str | None = None) -> None:
    """Project, milestone and settings writes have no agent path (ADR 0045): a token an agent holds answers 403
    ``person-required`` naming how the person makes the change."""
    if channel_of(principal) is Channel.AGENT:
        raise PersonRequired(
            "Only a person changes projects and milestones; your person makes this change.",
            console_path=console_path,
            command=command,
        )
