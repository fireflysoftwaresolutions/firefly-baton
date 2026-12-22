"""What the work use cases return: records with the references a reader needs resolved in one batch per page.

The web adapter and the MCP adapter map these to the contract; neither re-reads the repositories.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.principal import ProjectRole
from baton_server.work.application.ports import DependencyRow, ItemLock
from baton_server.work.domain.comments import Comment
from baton_server.work.domain.items import WorkItem
from baton_server.work.domain.plans import Plan, Revision


@dataclass(frozen=True, slots=True)
class Person:
    id: uuid.UUID
    display_name: str
    former: bool = False


@dataclass(frozen=True, slots=True)
class ItemView:
    item: WorkItem
    role: ProjectRole
    project_key: str | None
    initiative_slug: str | None
    lock: ItemLock | None
    people: dict[uuid.UUID, Person] = field(default_factory=dict[uuid.UUID, Person])
    team_names: dict[uuid.UUID, str] = field(default_factory=dict[uuid.UUID, str])
    label_names: list[str] = field(default_factory=list[str])
    children_open: int = 0
    blocked_by_open: list[str] = field(default_factory=list[str])
    watching: bool = False
    spent_minutes: int | None = None
    parent_human_id: str | None = None
    plan: tuple[str, str] | None = None
    """The plan that holds the item: its human id and title."""
    milestone: dict[str, Any] | None = None
    """The item's milestone as a ``MilestoneRef`` body."""
    overdue: bool = False
    take_requests_open: int = 0


@dataclass(frozen=True, slots=True)
class CommentView:
    comment: Comment
    item_human_id: str
    people: dict[uuid.UUID, Person]


@dataclass(frozen=True, slots=True)
class Dependencies:
    blocked_by: list[DependencyRow]
    blocks: list[DependencyRow]


@dataclass(frozen=True, slots=True)
class ChangelogLine:
    """One journal entry of an item; for an assignment, the responsible before and after as holders (ids), which
    the answer names as the reader may see them (``ChangelogChange.assignee_from``, ``assignee_to``)."""

    entry_id: uuid.UUID
    type: str
    at: dt.datetime
    attribution: Attribution
    version: int | None
    change: dict[str, Any]
    reason: str | None
    reason_author: uuid.UUID | None
    original_time: str | None
    original_member: uuid.UUID | None
    assignee_from: Holder | None = None
    assignee_to: Holder | None = None
    team_names: Mapping[uuid.UUID, str] = field(default_factory=dict[uuid.UUID, str])


@dataclass(frozen=True, slots=True)
class ItemPage:
    """A page of ``listItems``; ``total`` counts every match the caller may see when a template or type filter is
    given (ADR 0042), else ``None``."""

    items: Sequence[ItemView]
    next_cursor: str | None
    total: int | None = None


@dataclass(frozen=True, slots=True)
class PlanView:
    plan: Plan
    project_key: str | None
    initiative_slug: str | None
    people: dict[uuid.UUID, Person]
    superseded_by_human_id: str | None = None
    body_version: int | None = None
    """The version whose body ``plan.body`` holds when a past version was asked for."""
    owner_active: bool = True
    milestone: dict[str, Any] | None = None
    """The settings' milestone as a ``MilestoneRef`` body."""


@dataclass(frozen=True, slots=True)
class RevisionView:
    revision: Revision
    people: dict[uuid.UUID, Person]


@dataclass(frozen=True, slots=True)
class MergedBranchItem:
    human_id: str
    branch: str
    merge_commit: str


@dataclass(frozen=True, slots=True)
class ReconcileReport:
    project_id: uuid.UUID
    in_progress_without_lock: list[str]
    open_on_merged_branch: list[MergedBranchItem]
    duplicates: list[list[str]]


@dataclass(frozen=True, slots=True)
class MergeResult:
    items_closed: list[str]
    results: list[uuid.UUID]
