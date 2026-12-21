"""Project roles (OQ-18, ADR 0011): the owning team's leads maintain, its members contribute, explicit grants add
rights, everyone else in the organization views a project of visibility ``organization``.

Organization admins hold every right; auditors view every project and nothing more. ``None`` means the project is
invisible to the caller, which the API answers as 404 (R1.5, R2.9).
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from enum import StrEnum

from baton_server.portfolio.domain.projects import Visibility
from baton_server.portfolio.domain.values import require_reason
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.events import DomainEvent, TextField
from baton_server.shared.kernel.principal import OrgRole, ProjectRole


class TeamRole(StrEnum):
    LEAD = "lead"
    MEMBER = "member"


_RANK = {ProjectRole.VIEWER: 0, ProjectRole.CONTRIBUTOR: 1, ProjectRole.MAINTAINER: 2}


def _higher(a: ProjectRole | None, b: ProjectRole | None) -> ProjectRole | None:
    if a is None:
        return b
    if b is None:
        return a
    return a if _RANK[a] >= _RANK[b] else b


def project_role(
    *,
    org_role: OrgRole | None,
    team_role: TeamRole | None,
    grant: ProjectRole | None,
    visibility: Visibility,
) -> ProjectRole | None:
    """The caller's role on one project, from the organization role, the role in the owning team and a grant."""
    if org_role is OrgRole.ADMIN:
        return ProjectRole.MAINTAINER
    if org_role is OrgRole.AUDITOR:
        return ProjectRole.VIEWER
    from_team: ProjectRole | None = None
    if team_role is TeamRole.LEAD:
        from_team = ProjectRole.MAINTAINER
    elif team_role is TeamRole.MEMBER:
        from_team = ProjectRole.CONTRIBUTOR
    role = _higher(from_team, grant)
    if role is None and visibility is Visibility.ORGANIZATION:
        return ProjectRole.VIEWER
    return role


@dataclass(frozen=True, slots=True)
class ProjectGrant:
    """Explicit rights on one project for a member outside its owning team (R2.10)."""

    org_id: uuid.UUID
    project_id: uuid.UUID
    member_id: uuid.UUID
    role: ProjectRole
    granted_by: uuid.UUID
    granted_at: dt.datetime

    @classmethod
    def give(
        cls,
        *,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        member_id: uuid.UUID,
        role: ProjectRole | str,
        granted_by: uuid.UUID,
        reason: TextField,
        now: dt.datetime,
    ) -> tuple[ProjectGrant, list[DomainEvent]]:
        require_reason(reason)
        chosen = ProjectRole(role)
        if chosen is ProjectRole.VIEWER:
            raise ValidationFailed("A grant gives contributor or maintainer rights.", errors=[("/role", "viewer")])
        grant = cls(org_id, project_id, member_id, chosen, granted_by, now)
        payload = {"member": str(member_id), "role": chosen.value}
        return grant, [DomainEvent("project.grant_set", "project", project_id, payload, (reason,))]

    def removal(self, reason: TextField | None = None) -> list[DomainEvent]:
        """``deleteProjectGrant`` has no body: a revocation carries a reason only when the caller gave one."""
        payload = {"member": str(self.member_id), "role": None}
        texts = (reason,) if reason is not None else ()
        return [DomainEvent("project.grant_removed", "project", self.project_id, payload, texts)]
