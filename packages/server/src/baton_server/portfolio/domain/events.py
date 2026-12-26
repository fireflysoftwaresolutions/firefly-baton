"""Facts the portfolio publishes to other contexts, in the transaction that caused them (shared.kernel.facts).

Caches keyed by organization (rights, policy) evict on them (C-BE-17, C-BE-21); the live stream re-checks
visibility; coordination refuses claims of an archived project.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProjectAccessChanged:
    """Who may see or change the project changed: its team, visibility or a grant, or the members of its owning team
    and their roles there, which identity publishes it for (``team_roles_changed``)."""

    org_id: uuid.UUID
    project_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class ProjectTeamChanged:
    """A project moved to another team (R58.3, D146), published in the move's unit after the project is saved: each
    person of ``leaving`` holds no role in the project any more, and their open work there moves to ``work_to`` as
    the one handoff whose id stands beside them, which the project's journal entry names."""

    org_id: uuid.UUID
    project_id: uuid.UUID
    from_team_id: uuid.UUID
    to_team_id: uuid.UUID
    work_to: uuid.UUID
    leaving: tuple[tuple[uuid.UUID, uuid.UUID], ...]
    """``(member id, handoff id)`` of each person who leaves the project, by member id."""


@dataclass(frozen=True, slots=True)
class ProjectWorkRightLost:
    """A member lost the right to work in a project (ADR 0048, D201): ``revokeProjectGrant``, or a grant lowered to
    viewer, left them no role above viewer there. Published in that unit after the grant is saved and journaled;
    their open work in the project moves to ``work_to`` as the one handoff ``handoff_id`` the journal entry names."""

    org_id: uuid.UUID
    project_id: uuid.UUID
    member_id: uuid.UUID
    work_to: uuid.UUID
    handoff_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class ProjectArchived:
    org_id: uuid.UUID
    project_id: uuid.UUID
    archived: bool


@dataclass(frozen=True, slots=True)
class PolicyChanged:
    """A new policy version; ``project_id`` is ``None`` for the organization defaults."""

    org_id: uuid.UUID
    project_id: uuid.UUID | None
    version: int


@dataclass(frozen=True, slots=True)
class BindingChanged:
    """A source was bound to or unbound from a project, so remote resolution changed."""

    org_id: uuid.UUID
    project_id: uuid.UUID
    source_id: uuid.UUID
