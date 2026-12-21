"""Teams and their members, and invitations to the organization (R1.4, C-BE-04).

A team has a unique name among the organization's unarchived teams (the database's ``teams_name_uq``); an admin or a
lead of the team changes its members, and only an admin makes or removes a lead. An invitation names an email, a
role and optionally a team; it is single use and expires after 14 days (the bootstrap binding of the first admin
names an issuer and subject instead, C-BE-09).
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from dataclasses import dataclass
from enum import StrEnum

from pyfly.domain import AggregateRoot, ValueObject

from baton_server.shared.kernel.errors import Forbidden, ValidationFailed
from baton_server.shared.kernel.events import EntryDraft
from baton_server.shared.kernel.principal import OrgRole

INVITATION_LIFETIME = dt.timedelta(days=14)
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}$")


class TeamRole(StrEnum):
    LEAD = "lead"
    MEMBER = "member"


def _team_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not 1 <= len(cleaned) <= 100:
        raise ValidationFailed("A team name is 1 to 100 characters.", errors=[("/name", "length")])
    return cleaned


@dataclass(slots=True, eq=False)
class Team(AggregateRoot[uuid.UUID]):
    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored team has its id
    name: str
    created_at: dt.datetime
    archived_at: dt.datetime | None = None
    version: int = 1

    @classmethod
    def create(cls, *, org_id: uuid.UUID, team_id: uuid.UUID, name: str, now: dt.datetime) -> tuple[Team, EntryDraft]:
        team = cls(org_id=org_id, id=team_id, name=_team_name(name), created_at=now)
        return team, EntryDraft("team.created", "team", team_id, {"name": team.name})

    @property
    def archived(self) -> bool:
        return self.archived_at is not None

    def change(
        self, *, now: dt.datetime, name: str | None = None, archived: bool | None = None, default_team: bool = False
    ) -> list[EntryDraft]:
        """Rename or archive; the organization's default team is never archived."""
        events: list[EntryDraft] = []
        if name is not None:
            new_name = _team_name(name)
            if new_name != self.name:
                self.name = new_name
                events.append(EntryDraft("team.renamed", "team", self.id, {"name": new_name}))
        if archived is not None and archived != self.archived:
            if archived and default_team:
                raise ValidationFailed(
                    "The organization's default team cannot be archived.", errors=[("/archived", "default team")]
                )
            self.archived_at = now if archived else None
            if archived:
                events.append(EntryDraft("team.archived", "team", self.id, {}))
        if events or archived is not None:
            self.version += 1
        return events


@dataclass(frozen=True, slots=True)
class TeamMembership(ValueObject):
    team_id: uuid.UUID
    member_id: uuid.UUID
    role: TeamRole
    added_at: dt.datetime | None = None


def require_team_manager(
    *, org_role: OrgRole | None, caller_team_role: TeamRole | None, changes_lead: bool, archived: bool
) -> None:
    """Admins manage every team; a lead manages the members of their own team but never makes or removes a lead."""
    if archived:
        raise ValidationFailed("An archived team's members do not change.", errors=[("/team", "archived")])
    if org_role is OrgRole.ADMIN:
        return
    if caller_team_role is not TeamRole.LEAD:
        raise Forbidden("Only an admin or a lead of this team changes its members.")
    if changes_lead:
        raise Forbidden("Only an admin makes or removes a team lead.")


def membership_events(
    team_id: uuid.UUID, member_id: uuid.UUID, before: TeamMembership | None, role: TeamRole | None
) -> list[EntryDraft]:
    """``team.member_added``, ``team.role_changed`` or ``team.member_removed`` for one change (none when equal)."""
    if role is None:
        if before is None:
            return []
        return [EntryDraft("team.member_removed", "team", team_id, {"member": str(member_id)})]
    if before is None:
        return [EntryDraft("team.member_added", "team", team_id, {"member": str(member_id), "role": role.value})]
    if before.role is role:
        return []
    return [EntryDraft("team.role_changed", "team", team_id, {"member": str(member_id), "role": role.value})]


def normalize_email(value: str) -> str:
    email = value.strip()
    if len(email) > 320 or not _EMAIL.match(email):
        raise ValidationFailed("An email address is required.", errors=[("/email", "format")])
    return email


@dataclass(slots=True, eq=False)
class Invitation(AggregateRoot[uuid.UUID]):
    """An open invitation; a bootstrap invitation names the admin's OIDC issuer and subject instead of an email."""

    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored invitation has its id
    org_role: OrgRole
    invited_by: uuid.UUID | None
    expires_at: dt.datetime
    created_at: dt.datetime
    email: str | None = None
    oidc_issuer: str | None = None
    oidc_subject: str | None = None
    team_id: uuid.UUID | None = None
    team_role: TeamRole | None = None
    accepted_at: dt.datetime | None = None
    member_id: uuid.UUID | None = None

    @classmethod
    def invite(
        cls,
        *,
        org_id: uuid.UUID,
        invitation_id: uuid.UUID,
        email: str,
        org_role: OrgRole,
        invited_by: uuid.UUID,
        now: dt.datetime,
        team_id: uuid.UUID | None = None,
        team_role: TeamRole | None = None,
    ) -> tuple[Invitation, EntryDraft]:
        """The journal entry names the role and team, never the email (personal data stays out of hashed content)."""
        if team_role is not None and team_id is None:
            raise ValidationFailed("team_role needs a team.", errors=[("/team_role", "no team")])
        invitation = cls(
            org_id=org_id,
            id=invitation_id,
            org_role=org_role,
            invited_by=invited_by,
            expires_at=now + INVITATION_LIFETIME,
            created_at=now,
            email=normalize_email(email),
            team_id=team_id,
            team_role=(team_role or TeamRole.MEMBER) if team_id is not None else None,
        )
        payload: dict[str, object] = {"org_role": org_role.value}
        if team_id is not None:
            payload["team"] = str(team_id)
        return invitation, EntryDraft("member.invited", "invitation", invitation_id, payload)

    def open(self, now: dt.datetime) -> bool:
        return self.accepted_at is None and now < self.expires_at
