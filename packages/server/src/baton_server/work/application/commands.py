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

from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.principal import Principal
from baton_server.work.application.assignments import AssigneeSpec, RoleChange
from baton_server.work.application.board import AssignmentFilters, BoardFilters, BoardMove
from baton_server.work.application.ports import BoardScopeKind, WipLimit
from baton_server.work.application.services import ItemFilters, ItemUpdate, NewItem, TransitionInput
from baton_server.work.domain.values import UNSET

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
    to: AssigneeSpec
    reason: str
    based_on: int | None = None


@dataclass(frozen=True)
class AssignItem(Command[Body]):
    """``assignItem`` and the MCP ``baton_assign`` (host-confirmed from the person's own chat, ADR 0044)."""

    principal: Principal
    ref: str
    change: RoleChange
    based_on: int | None = None
    confirmed_tool: bool = False
    session_is_own_chat: bool = False


@dataclass(frozen=True)
class TakeItem(Command[Body]):
    """``takeItem`` and the MCP ``baton_take``: taken at once, or a take request (R56)."""

    principal: Principal
    ref: str
    for_person: bool = False
    note: str | None = None
    based_on: int | None = None


@dataclass(frozen=True)
class RenewItemLock(Command[Body]):
    """``renewItemLock`` and ``baton task renew``."""

    principal: Principal
    ref: str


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
    body: str | None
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
    moment: AsOf | None = None
    """The journal's ``AsOf`` of an ``as_of`` read; None reads the present."""


@dataclass(frozen=True)
class ListItems(Query[Body]):
    principal: Principal
    filters: ItemFilters = field(default_factory=ItemFilters)
    limit: int | None = None
    cursor: str | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ListChildren(Query[Body]):
    principal: Principal
    ref: str
    limit: int | None = None
    cursor: str | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ListItemChangelog(Query[Body]):
    principal: Principal
    ref: str
    limit: int | None = None
    cursor: str | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ListDependencies(Query[Body]):
    principal: Principal
    ref: str
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ListComments(Query[Body]):
    principal: Principal
    ref: str
    limit: int | None = None
    cursor: str | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ListLabels(Query[Body]):
    principal: Principal
    limit: int | None = None
    cursor: str | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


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
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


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
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ListPlanRevisions(Query[Body]):
    principal: Principal
    ref: str
    limit: int | None = None
    cursor: str | None = None
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class ListPlanAnchors(Query[list[Body]]):
    principal: Principal
    ref: str
    moment: AsOf | None = None
    """The past moment read (``as_of``), resolved in the read's unit; None for now."""


@dataclass(frozen=True)
class GetPlanWork(Query[Body]):
    """``getPlanWork`` and ``baton_plan_work``: Who does what (R26.10)."""

    principal: Principal
    ref: str
    limit: int | None = None
    cursor: str | None = None
    markdown: bool = False
    moment: AsOf | None = None
    """The journal's ``AsOf`` of an ``as_of`` read; None reads the present."""


@dataclass(frozen=True)
class ListAssignments(Query[Body]):
    """``listAssignments`` and ``baton_assignments``: My work for people and agents (R26.10, R57.1)."""

    principal: Principal
    filters: AssignmentFilters
    limit: int | None = None
    cursor: str | None = None
    moment: AsOf | None = None
    """The journal's ``AsOf`` of an ``as_of`` read; None reads the present."""


@dataclass(frozen=True)
class ChangePlanWork(Command[Body]):
    """``addPlanWork`` (``add`` true) and ``removePlanWork``."""

    principal: Principal
    ref: str
    items: tuple[str, ...]
    runs: tuple[uuid.UUID, ...]
    reason: str
    add: bool = True


@dataclass(frozen=True)
class UpdatePlanSettings(Command[Body]):
    principal: Principal
    ref: str
    owner: Any = UNSET
    open_to_take: Any = UNSET
    default_accountable: Any = UNSET
    milestone: Any = UNSET
    reason: str | None = None
    based_on: int | None = None


@dataclass(frozen=True)
class GetBoard(Query[Body]):
    """``getBoard`` and ``baton_work_board`` (ADR 0045)."""

    principal: Principal
    filters: BoardFilters
    moment: AsOf | None = None


@dataclass(frozen=True)
class ListBoardCards(Query[Body]):
    principal: Principal
    filters: BoardFilters
    lane: str
    state: str
    limit: int | None = None
    cursor: str | None = None
    moment: AsOf | None = None


@dataclass(frozen=True)
class MoveItem(Command[Body]):
    """``moveItem`` and ``baton_board_move``."""

    principal: Principal
    ref: str
    move: BoardMove


@dataclass(frozen=True)
class PutBoardLimits(Command[Body]):
    principal: Principal
    kind: BoardScopeKind
    scope: str
    limits: tuple[WipLimit, ...]
    based_on: int | None = None


@dataclass(frozen=True)
class PreviewDistribution(Query[Body]):
    """``previewDistribution`` and ``baton_distribute``: any reader of the plan, agents included."""

    principal: Principal
    ref: str
    by: tuple[str, ...]
    reassign_not_started: bool = False
    moment: AsOf | None = None


@dataclass(frozen=True)
class ApplyDistribution(Command[Body]):
    """``applyDistribution`` and the host-confirmed ``baton_distribute_apply``."""

    principal: Principal
    ref: str
    by: tuple[str, ...]
    reassign_not_started: bool
    inputs_sha256: str
    changes: tuple[tuple[str, AssigneeSpec], ...]
    reason: str
    confirmed_tool: bool = False
    session_is_own_chat: bool = False
    basis_position: int | None = None
    """The journal position the preview read (``basis.position``): a 412 names each difference against it."""
