"""Teams and their members, and invitations to the organization (R1.4, R59.1, R59.2, C-BE-04, D143, D146).

A team has a unique name among the organization's unarchived teams (the database's ``teams_name_uq``) and keeps at
least one lead: creating it names its leads, and removing or demoting the last one is refused (409 ``last-lead``).
An admin or a lead of the team changes its members; a removal names a reason of 10 to 500 characters and the member
who takes the removed member's open work as one handoff. An invitation names an email, a role and optionally a team;
it is single use and expires after 14 days (the bootstrap binding of the first admin names an issuer and subject
instead, C-BE-09).
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from pyfly.domain import AggregateRoot, ValueObject

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import LastLead, ValidationFailed
from baton_server.shared.kernel.events import EntryDraft, TextField
from baton_server.shared.kernel.principal import OrgRole

INVITATION_LIFETIME = dt.timedelta(days=14)
LEADS_MAX = 20
REMOVAL_REASON = (10, 500)
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}$")


class TeamRole(StrEnum):
    """A lead maintains the team's projects, a member contributes, a viewer only reads them (ADR 0048): a viewer is
    never a lead, never takes team work, never receives the team's handoffs and is never a distribution candidate."""

    LEAD = "lead"
    MEMBER = "member"
    VIEWER = "viewer"

    @property
    def works(self) -> bool:
        """Whether the role does the team's work (lead or member)."""
        return self is not TeamRole.VIEWER


def lowers_to_viewer(before: TeamMembership | None, role: TeamRole | None) -> bool:
    """A change that takes a lead's or member's right to work in the team's projects: to viewer (D200)."""
    return before is not None and before.role.works and role is TeamRole.VIEWER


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
    def create(
        cls, *, org_id: uuid.UUID, team_id: uuid.UUID, name: str, now: dt.datetime, leads: Sequence[uuid.UUID]
    ) -> tuple[Team, EntryDraft]:
        """A new team with 1 to 20 leads (R59.1); ``team.created`` names them."""
        chosen = list(dict.fromkeys(leads))
        if not 1 <= len(chosen) <= LEADS_MAX:
            raise ValidationFailed(f"A team has 1 to {LEADS_MAX} leads.", errors=[("/leads", "count")])
        team = cls(org_id=org_id, id=team_id, name=_team_name(name), created_at=now)
        payload: dict[str, object] = {"name": team.name, "leads": sorted(str(lead) for lead in chosen)}
        return team, EntryDraft("team.created", "team", team_id, payload)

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


def require_a_lead_remains(
    team: Team, members: Sequence[TeamMembership], member_id: uuid.UUID, role: TeamRole | None
) -> None:
    """A team keeps at least one lead (D143, EC-106): demoting or removing ``member_id`` must leave another."""
    current = next((m for m in members if m.member_id == member_id), None)
    if current is None or current.role is not TeamRole.LEAD or role is TeamRole.LEAD:
        return
    if not any(m.role is TeamRole.LEAD and m.member_id != member_id for m in members):
        raise LastLead(team.name)


def lowering_reason(reason: str | None) -> str | None:
    """A change to viewer says why when it moves open work (D200): None when no reason was given, else 10 to 500
    characters (422 ``reason-required`` otherwise)."""
    if reason is None or not reason.strip():
        return None
    text = " ".join(reason.split())
    low, high = REMOVAL_REASON
    if not low <= len(text) <= high:
        raise ValidationFailed(
            f"Say why the member becomes a viewer ({low} to {high} characters).",
            errors=[("/reason", "out of range")],
            slug=ProblemType.REASON_REQUIRED,
        )
    return text


def removal_reason(reason: str | None) -> str:
    """A removal says why, in 10 to 500 characters (R59.2): 422 ``reason-required`` otherwise."""
    text = " ".join((reason or "").split())
    low, high = REMOVAL_REASON
    if not low <= len(text) <= high:
        raise ValidationFailed(
            f"Say why the member leaves the team ({low} to {high} characters).",
            errors=[("/reason", "missing or out of range")],
            slug=ProblemType.REASON_REQUIRED,
        )
    return text


def membership_events(
    team_id: uuid.UUID,
    member_id: uuid.UUID,
    before: TeamMembership | None,
    role: TeamRole | None,
    *,
    handoff_id: uuid.UUID | None = None,
    reason: TextField | None = None,
) -> list[EntryDraft]:
    """``team.member_added``, ``team.role_changed`` or ``team.member_removed`` for one change (none when equal). A
    removal, and a change to viewer, names the handoff that moves the member's open work, and its reason travels as
    a text (D146, D200)."""
    if role is None:
        if before is None:
            return []
        payload: dict[str, object] = {"member": str(member_id)}
        if handoff_id is not None:
            payload["handoff"] = str(handoff_id)
        return [EntryDraft("team.member_removed", "team", team_id, payload, (reason,) if reason is not None else ())]
    if before is None:
        return [EntryDraft("team.member_added", "team", team_id, {"member": str(member_id), "role": role.value})]
    if before.role is role:
        return []
    changed: dict[str, object] = {"member": str(member_id), "role": role.value}
    if handoff_id is not None:
        changed["handoff"] = str(handoff_id)
    return [EntryDraft("team.role_changed", "team", team_id, changed, (reason,) if reason is not None else ())]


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
