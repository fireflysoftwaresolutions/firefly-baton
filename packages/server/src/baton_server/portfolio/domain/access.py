"""Project roles (OQ-18, ADR 0011, ADR 0048): roles rank viewer, contributor, maintainer, and a member holds the
highest that three sources give: their role in the owning team (a lead maintains, a member contributes, a viewer
views), their grant, and the project's visibility (everyone in the organization views a project of visibility
``organization``). A grant never lowers a role. A viewer sees the project and never claims, writes or comments in it.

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
    VIEWER = "viewer"


_RANK = {ProjectRole.VIEWER: 0, ProjectRole.CONTRIBUTOR: 1, ProjectRole.MAINTAINER: 2}
_FROM_TEAM = {
    TeamRole.LEAD: ProjectRole.MAINTAINER,
    TeamRole.MEMBER: ProjectRole.CONTRIBUTOR,
    TeamRole.VIEWER: ProjectRole.VIEWER,
}


def _highest(*roles: ProjectRole | None) -> ProjectRole | None:
    held = [role for role in roles if role is not None]
    return max(held, key=_RANK.__getitem__) if held else None


def works(role: ProjectRole | None) -> bool:
    """Whether the role may work in the project: contributor or more (a viewer only reads)."""
    return role is not None and role.at_least(ProjectRole.CONTRIBUTOR)


def loses_right_to_work(before: ProjectRole | None, after: ProjectRole | None) -> bool:
    """A change from a working role to viewer or to none (D201): the member's open work there has to move."""
    return works(before) and not works(after)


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
    from_team = _FROM_TEAM[team_role] if team_role is not None else None
    from_visibility = ProjectRole.VIEWER if visibility is Visibility.ORGANIZATION else None
    return _highest(from_team, grant, from_visibility)


@dataclass(frozen=True, slots=True)
class ProjectGrant:
    """Viewer, contributor or maintainer rights on one project for a member outside its owning team (R2.10, D200),
    with the reason given with the latest change (``reason``, in ``texts``; None for a grant set before reasons were
    kept)."""

    org_id: uuid.UUID
    project_id: uuid.UUID
    member_id: uuid.UUID
    role: ProjectRole
    granted_by: uuid.UUID
    granted_at: dt.datetime
    reason: TextField | None = None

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
        previous_role: ProjectRole | None = None,
        handoff: uuid.UUID | None = None,
    ) -> tuple[ProjectGrant, list[DomainEvent]]:
        """A new or changed grant; ``previous_role`` is the grant's role before, ``handoff`` the one that moved the
        member's open work when the change took their right to work (D201)."""
        require_reason(reason)
        try:
            chosen = ProjectRole(role)
        except ValueError:
            raise ValidationFailed(
                "A grant gives viewer, contributor or maintainer rights.", errors=[("/role", "unknown role")]
            ) from None
        grant = cls(org_id, project_id, member_id, chosen, granted_by, now, reason)
        payload = {"member": str(member_id), "role": chosen.value, **_change(previous_role, handoff)}
        return grant, [DomainEvent("project.grant_set", "project", project_id, payload, (reason,))]

    def removal(self, reason: TextField | None = None, *, handoff: uuid.UUID | None = None) -> list[DomainEvent]:
        """The grant goes: ``deleteProjectGrant`` has no body, so its removal carries a reason only when one was
        given (``revokeProjectGrant``'s, with the handoff that moved the member's open work)."""
        payload = {"member": str(self.member_id), "role": None, **_change(self.role, handoff)}
        texts = (reason,) if reason is not None else ()
        return [DomainEvent("project.grant_removed", "project", self.project_id, payload, texts)]


def _change(previous_role: ProjectRole | None, handoff: uuid.UUID | None) -> dict[str, str]:
    found: dict[str, str] = {}
    if previous_role is not None:
        found["previous_role"] = previous_role.value
    if handoff is not None:
        found["handoff"] = str(handoff)
    return found
