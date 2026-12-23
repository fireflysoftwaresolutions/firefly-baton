"""Groups of the organization's provider mapped to teams, applied at each sign-in (ADR 0049 decision 6, D291, R61.7).

``GroupSync.plan`` compares the person's team memberships with the groups of an ID token and the provider's
mappings, and answers what to change:

- a membership an admin or a lead set by hand (``source`` ``manual``) never changes, nor does any membership in a
  team that no mapping targets, except the mapping memberships below;
- a team whose mapped group is present gets the person as ``lead`` when any present group maps them there as lead,
  else as ``member``;
- a mapping membership leaves when no present group maps to its team any more (the group is gone, or its mapping
  was deleted);
- the team's last lead is never taken out or lowered: the person stays, and the plan names the team for the notice;
- an Entra overage, or no groups claim from a provider that sends one, changes nothing and asks for the admins'
  daily notice.

Mappings target teams only, never organization roles. The application carries out the plan through the same paths
as the team operations (a removal moves the person's open work as one handoff) and journals each change.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from pyfly.domain import ValueObject

from baton_server.identity.domain.providers import GroupsState
from baton_server.identity.domain.teams import TeamRole


class MembershipSource(StrEnum):
    MANUAL = "manual"
    MAPPING = "mapping"


@dataclass(frozen=True, slots=True)
class GroupMapping(ValueObject):
    """A provider group value mapped to one team as ``member`` or ``lead``."""

    group_value: str
    team_id: uuid.UUID
    role: TeamRole

    def __post_init__(self) -> None:
        if not self.role.works:
            raise ValueError("a mapping makes a member or a lead, never a viewer")


@dataclass(frozen=True, slots=True)
class CurrentMembership(ValueObject):
    team_id: uuid.UUID
    role: TeamRole
    source: MembershipSource


@dataclass(frozen=True, slots=True)
class TeamChange(ValueObject):
    team_id: uuid.UUID
    role: TeamRole | None
    """The role to hold; None takes the person out of the team."""
    before: TeamRole | None


@dataclass(frozen=True, slots=True)
class SyncPlan(ValueObject):
    changes: tuple[TeamChange, ...] = ()
    kept_last_lead: tuple[uuid.UUID, ...] = ()
    """Teams where the person stays lead because they are its last one: their leads and the admins get a notice."""
    groups_unread: bool = False
    """An overage or a missing groups claim: nothing changed; the admins get one notice per person per day."""

    @property
    def empty(self) -> bool:
        return not self.changes and not self.kept_last_lead and not self.groups_unread


class GroupSync:
    @staticmethod
    def plan(
        current: Sequence[CurrentMembership],
        *,
        groups: Sequence[str] | None,
        groups_state: GroupsState,
        mappings: Sequence[GroupMapping],
        lead_counts: Mapping[uuid.UUID, int],
    ) -> SyncPlan:
        """What one sign-in changes; ``lead_counts`` holds the number of leads of each team the person is in."""
        if groups_state is GroupsState.NOT_SENT:
            return SyncPlan()
        if groups_state is not GroupsState.PRESENT or groups is None:
            return SyncPlan(groups_unread=True)
        present = set(groups)
        wanted: dict[uuid.UUID, TeamRole] = {}
        for mapping in mappings:
            if mapping.group_value in present and wanted.get(mapping.team_id) is not TeamRole.LEAD:
                wanted[mapping.team_id] = mapping.role
        held = {membership.team_id: membership for membership in current}
        changes: list[TeamChange] = []
        kept: list[uuid.UUID] = []

        def last_lead(membership: CurrentMembership) -> bool:
            return membership.role is TeamRole.LEAD and lead_counts.get(membership.team_id, 1) <= 1

        for team_id in sorted(wanted, key=str):
            role = wanted[team_id]
            membership = held.get(team_id)
            if membership is None:
                changes.append(TeamChange(team_id, role, None))
            elif membership.source is MembershipSource.MAPPING and membership.role is not role:
                if role is not TeamRole.LEAD and last_lead(membership):
                    kept.append(team_id)
                else:
                    changes.append(TeamChange(team_id, role, membership.role))
        for membership in sorted(current, key=lambda m: str(m.team_id)):
            if membership.source is not MembershipSource.MAPPING or membership.team_id in wanted:
                continue
            if last_lead(membership):
                kept.append(membership.team_id)
            else:
                changes.append(TeamChange(membership.team_id, None, membership.role))
        return SyncPlan(changes=tuple(changes), kept_last_lead=tuple(kept))
