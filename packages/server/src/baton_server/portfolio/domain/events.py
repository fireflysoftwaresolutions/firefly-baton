"""Facts the portfolio publishes to other contexts, in the transaction that caused them (shared.kernel.facts).

Caches keyed by organization (rights, policy) evict on them (C-BE-17, C-BE-21); the live stream re-checks
visibility; coordination refuses claims of an archived project.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProjectAccessChanged:
    """Who may see or change the project changed: its team, visibility or a grant."""

    org_id: uuid.UUID
    project_id: uuid.UUID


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
