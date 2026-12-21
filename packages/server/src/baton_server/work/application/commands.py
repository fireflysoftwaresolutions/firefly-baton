"""The work context's commands and queries on pyfly's buses, shared by REST and MCP (R11.3).

Each carries the caller first; items and plans are named as the API names them (``T-…``, ``P-…`` or their TypeIDs),
other ids are decoded from their TypeIDs. Each answers the contract's body (``bodies.py``).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pyfly.cqrs import Command, Query

from baton_server.shared.kernel.principal import Principal
from baton_server.work.application.services import ItemFilters, ItemUpdate, NewItem, TransitionInput

type Body = dict[str, Any]


@dataclass(frozen=True)
class CreateItem(Command[Body]):
    principal: Principal
    item: NewItem


@dataclass(frozen=True)
class UpdateItem(Command[Body]):
    principal: Principal
    ref: str
    update: ItemUpdate
    based_on: int | None
    reason: str | None = None


@dataclass(frozen=True)
class MoveItemTemplate(Command[Body]):
    principal: Principal
    ref: str
    template: str
    fields: Mapping[str, Any]
    based_on: int | None
    reason: str


@dataclass(frozen=True)
class TransitionItem(Command[Body]):
    principal: Principal
    ref: str
    transition: TransitionInput


@dataclass(frozen=True)
class DelegateItem(Command[Body]):
    principal: Principal
    ref: str
    to_member_id: uuid.UUID
    reason: str
    based_on: int | None = None


@dataclass(frozen=True)
class AddDependency(Command[Body]):
    principal: Principal
    ref: str
    blocker: str


@dataclass(frozen=True)
class RemoveDependency(Command[None]):
    principal: Principal
    ref: str
    blocker: str


@dataclass(frozen=True)
class CreateComment(Command[Body]):
    principal: Principal
    ref: str
    text: str


@dataclass(frozen=True)
class UpdateComment(Command[Body]):
    principal: Principal
    comment_id: uuid.UUID
    text: str
    based_on: int | None


@dataclass(frozen=True)
class DeleteComment(Command[None]):
    principal: Principal
    comment_id: uuid.UUID


@dataclass(frozen=True)
class WatchItem(Command[None]):
    principal: Principal
    ref: str
    watching: bool


@dataclass(frozen=True)
class CreateLabel(Command[Body]):
    principal: Principal
    name: str
    color: str | None = None


@dataclass(frozen=True)
class ApplyReconcile(Command[Body]):
    principal: Principal
    project_id: uuid.UUID
    reason: str
    fix_locks: bool = False
    close_merged: bool = False


@dataclass(frozen=True)
class ReportMerge(Command[Body]):
    principal: Principal
    project_id: uuid.UUID
    branch: str
    into: str
    merge_commit: str
    pull_request: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class CreatePlan(Command[Body]):
    principal: Principal
    kind: str
    title: str
    body: str
    project_id: uuid.UUID | None = None
    initiative_id: uuid.UUID | None = None
    path_hint: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class RevisePlan(Command[Body]):
    principal: Principal
    ref: str
    body: str
    reason: str
    based_on: int | None
    title: str | None = None


@dataclass(frozen=True)
class ApprovePlan(Command[Body]):
    principal: Principal
    ref: str
    version: int
    reason: str | None = None


@dataclass(frozen=True)
class SupersedePlan(Command[Body]):
    principal: Principal
    ref: str
    by: str
    reason: str


@dataclass(frozen=True)
class VerifyPlanBody(Command[Body]):
    principal: Principal
    ref: str
    sha256: str


@dataclass(frozen=True)
class GetItem(Query[Body]):
    principal: Principal
    ref: str


@dataclass(frozen=True)
class ListItems(Query[Body]):
    principal: Principal
    filters: ItemFilters = field(default_factory=ItemFilters)
    limit: int | None = None
    cursor: str | None = None


@dataclass(frozen=True)
class ListChildren(Query[Body]):
    principal: Principal
    ref: str
    limit: int | None = None
    cursor: str | None = None


@dataclass(frozen=True)
class ListItemChangelog(Query[Body]):
    principal: Principal
    ref: str
    limit: int | None = None
    cursor: str | None = None


@dataclass(frozen=True)
class ListDependencies(Query[Body]):
    principal: Principal
    ref: str


@dataclass(frozen=True)
class ListComments(Query[Body]):
    principal: Principal
    ref: str
    limit: int | None = None
    cursor: str | None = None


@dataclass(frozen=True)
class ListLabels(Query[Body]):
    principal: Principal
    limit: int | None = None
    cursor: str | None = None


@dataclass(frozen=True)
class GetReconcileReport(Query[Body]):
    principal: Principal
    project_id: uuid.UUID


@dataclass(frozen=True)
class Search(Query[Body]):
    principal: Principal
    q: str
    kinds: tuple[str, ...] | None = None
    project_id: uuid.UUID | None = None
    limit: int | None = None
    cursor: str | None = None


@dataclass(frozen=True)
class GetPlan(Query[Body]):
    principal: Principal
    ref: str
    version: int | None = None


@dataclass(frozen=True)
class ListPlans(Query[Body]):
    principal: Principal
    limit: int | None = None
    cursor: str | None = None
    project_id: uuid.UUID | None = None
    initiative_id: uuid.UUID | None = None
    kind: str | None = None
    state: str | None = None
    text: str | None = None


@dataclass(frozen=True)
class ListPlanRevisions(Query[Body]):
    principal: Principal
    ref: str
    limit: int | None = None
    cursor: str | None = None


@dataclass(frozen=True)
class ListPlanAnchors(Query[list[Body]]):
    principal: Principal
    ref: str
