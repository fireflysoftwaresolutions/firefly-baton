"""Work item use cases (R23 to R25): items, locks through coordination, dependencies, hierarchy, comments with
mentions, watchers, labels, reconcile, reported merges, search, and the reaction to an expired lock.

Each method runs in the unit of work the caller opened; it checks rights through the portfolio, changes the
records, keeps the search document in step, appends one journal entry per domain event in the same transaction
(R9.1) and hands notifications to the inbox.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pyfly.container import component, service

from baton_protocol.canonical import format_time
from baton_protocol.ids import InvalidTypeIdError, decode, encode, is_typeid
from baton_protocol.problems import ProblemType
from baton_server.coordination.domain.events import ItemLockChanged, ItemLockExpired, ItemLockExpiring, ItemLockRenewed
from baton_server.handoffs.domain.events import HandoffAccepted
from baton_server.inbox.domain.events import (
    Decider,
    DeciderBasis,
    PassedOver,
    PassReason,
    TakeAccepted,
    TakeFor,
    TeamAssignmentTaken,
    choose_decider,
)
from baton_server.journal.application.api import AsOf, EntryQuery, Journal
from baton_server.portfolio.application.api import PortfolioApi, is_overdue
from baton_server.registry.application.api import RegistryApi
from baton_server.shared.kernel.assignment import (
    UNCHANGED,
    Assignment,
    Channel,
    Holder,
    HolderKind,
    Unchanged,
    Via,
    channel_of,
    may_work_on,
    require_take_limits,
)
from baton_server.shared.kernel.assignment import Actor as AssignmentActor
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import (
    Conflict,
    Forbidden,
    NotFound,
    PersonRequired,
    ValidationFailed,
    WorkInProgress,
)
from baton_server.shared.kernel.events import ChainRef, DomainEvent, TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope
from baton_server.shared.kernel.text import sanitize_inline
from baton_server.work.application.assignments import AssigneeSpec, ItemAssignments, RoleChange
from baton_server.work.application.ports import (
    CommentRepository,
    DependencyGraph,
    Directory,
    DoneRequirements,
    Inbox,
    ItemLock,
    ItemLocks,
    ItemQuery,
    ItemSort,
    LabelRepository,
    LockChanges,
    MentionTarget,
    MergeEvidence,
    PlanRepository,
    SearchHit,
    SearchIndex,
    Sessions,
    SpentTime,
    TakeRequest,
    UnitLockChanges,
    WatchRepository,
    WorkHistory,
    WorkItemRepository,
    WorkLoad,
)
from baton_server.work.application.views import (
    ChangelogLine,
    CommentView,
    Dependencies,
    ItemPage,
    ItemView,
    MergedBranchItem,
    MergeResult,
    Person,
    ReconcileReport,
)
from baton_server.work.domain.comments import COMMENT_LIMIT, Comment
from baton_server.work.domain.ids import is_item_id, new_human_id
from baton_server.work.domain.imports import ImportedChange, history_events, link_of, original
from baton_server.work.domain.items import (
    CRITERION_LIMIT,
    MAX_DEPTH,
    SECTION_LIMIT,
    SECTIONS,
    Actor,
    Bucket,
    Criterion,
    ItemChanges,
    ItemEvent,
    ItemLink,
    ItemState,
    ItemType,
    LockAction,
    TransitionOutcome,
    WorkItem,
)
from baton_server.work.domain.labels import Label, label_key
from baton_server.work.domain.plans import Plan
from baton_server.work.domain.search import DocumentKind, comment_document, item_document
from baton_server.work.domain.values import UNSET, Unset, parse_enum

REASON_LIMIT = 2_000
HIDING_KINDS = frozenset({"project", "initiative", "work item"})
"""The scopes whose 404 an item's read answers as its own: whatever hides the item, the reader learns only that no
such item exists."""
SEARCH_WINDOW = 100
_SUMMARY_LIMIT = 300  # the inbox's limit on an entry's summary


def _member_id(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value is not None else None
    except ValueError:
        return None


@component
@dataclass(slots=True)
class WorkDeps:
    items: WorkItemRepository
    graph: DependencyGraph
    labels: LabelRepository
    comments: CommentRepository
    watches: WatchRepository
    search: SearchIndex
    portfolio: PortfolioApi
    locks: ItemLocks
    directory: Directory
    journal: Journal
    clock: DatabaseClock
    registry: RegistryApi
    assignments: ItemAssignments
    plans: PlanRepository
    inbox: Inbox | None = None
    merges: MergeEvidence | None = None
    spent: SpentTime | None = None
    sessions: Sessions | None = None
    load: WorkLoad | None = None
    history: WorkHistory | None = None
    lock_changes: UnitLockChanges | None = None
    done: DoneRequirements | None = None


def not_kept(what: str) -> ValidationFailed:
    """422 of an ``as_of`` read whose history read is not bound yet."""
    return ValidationFailed(
        f"as_of is not answered for {what} yet; read the present.", errors=[("/query/as_of", "not kept")]
    )


@dataclass(frozen=True, slots=True)
class NewItem:
    type: str
    title: str
    project_id: uuid.UUID | None = None
    initiative_id: uuid.UUID | None = None
    state: str = ItemState.READY.value
    bucket: str = Bucket.NEXT.value
    priority: str = "normal"
    assignee_member_id: uuid.UUID | None = None
    assignee_team_id: uuid.UUID | None = None
    assignee_agent_id: uuid.UUID | None = None
    due_date: dt.date | None = None
    description: dict[str, str] = field(default_factory=dict[str, str])
    criteria: list[tuple[str, bool]] = field(default_factory=list[tuple[str, bool]])
    estimate_minutes: int | None = None
    parent: str | None = None
    labels: list[str] = field(default_factory=list[str])
    external_refs: list[str] = field(default_factory=list[str])
    links: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    reason: str | None = None
    template: str | None = None
    """An exact item-type version of the type; the type's current version when ``None``."""
    fields: dict[str, Any] = field(default_factory=dict[str, Any])
    plan: str | None = None
    """The plan (``P-…``) the new item belongs to: its owner, a maintainer or an admin adds work to it."""
    milestone_id: uuid.UUID | None = None
    accountable_member_id: uuid.UUID | None = None
    capability: str | None = None


@dataclass(frozen=True, slots=True)
class ItemUpdate:
    """``updateItem``: absent fields are ``UNSET``; ``parent`` and ``initiative`` take ``None`` to clear them."""

    fields: dict[str, Any] | Unset = UNSET
    """Changed field values; ``None`` clears an optional field."""
    title: str | Unset = UNSET
    bucket: str | Unset = UNSET
    priority: str | Unset = UNSET
    assignee_member_id: uuid.UUID | Unset | None = UNSET
    assignee_team_id: uuid.UUID | Unset | None = UNSET
    assignee_agent_id: uuid.UUID | Unset | None = UNSET
    due_date: dt.date | Unset | None = UNSET
    description: dict[str, str] | Unset = UNSET
    criteria: list[tuple[str, bool]] | Unset = UNSET
    estimate_minutes: int | Unset | None = UNSET
    parent: str | Unset | None = UNSET
    initiative_id: uuid.UUID | Unset | None = UNSET
    labels: list[str] | Unset = UNSET
    external_refs: list[str] | Unset = UNSET
    links: list[tuple[str, str]] | Unset = UNSET
    milestone_id: uuid.UUID | Unset | None = UNSET
    capability: str | Unset | None = UNSET

    def responsible(self) -> AssigneeSpec | Unchanged | None:
        """The deprecated assignee fields as one responsible: an agent wins over a team, a team over a member;
        every named field ``null`` clears it (ADR 0044 decision 4)."""
        given = [
            (name, value)
            for name, value in (
                ("agent", self.assignee_agent_id),
                ("team", self.assignee_team_id),
                ("member", self.assignee_member_id),
            )
            if not isinstance(value, Unset)
        ]
        if not given:
            return UNCHANGED
        for name, value in given:
            if isinstance(value, uuid.UUID):
                return AssigneeSpec(**{f"{name}_id": value}, pointer=f"/assignee_{name}")
        return None


@dataclass(frozen=True, slots=True)
class TransitionInput:
    event: str
    reason: str | None = None
    branch: str | None = None
    session_id: uuid.UUID | None = None
    evidence: list[uuid.UUID] = field(default_factory=list[uuid.UUID])
    unchecked_ok: list[int] = field(default_factory=list[int])
    base_version: int | None = None


@dataclass(frozen=True, slots=True)
class ItemFilters:
    project_id: uuid.UUID | None = None
    initiative_id: uuid.UUID | None = None
    state: str | None = None
    open: bool | None = None
    bucket: str | None = None
    assignee: str | None = None
    """A ``mbr_`` id already decoded by the caller, or ``me``."""
    assignee_member_id: uuid.UUID | None = None
    label: str | None = None
    type: str | None = None
    blocked: bool | None = None
    overdue: bool | None = None
    parent: str | None = None
    linked_branch: str | None = None
    text: str | None = None
    sort: str = ItemSort.PRIORITY.value
    template: str | None = None
    """Only items that follow exactly this template version; the page then carries the total (ADR 0042)."""
    plan: str | None = None
    """A plan's ``P-…`` id: only its work (an unknown plan matches nothing)."""
    milestone_id: uuid.UUID | None = None
    responsible: str | None = None
    """``me`` (the caller and their agents) or ``unassigned``; otherwise one of the three ids below."""
    responsible_member_id: uuid.UUID | None = None
    """A person, with their agents."""
    responsible_agent_id: uuid.UUID | None = None
    responsible_team_id: uuid.UUID | None = None
    accountable: str | None = None
    """``me``, else ``accountable_member_id``."""
    accountable_member_id: uuid.UUID | None = None
    due_within_days: int | None = None
    """Open items due today or within this many days, overdue ones included (0 to 365)."""


DUE_WITHIN_MAXIMUM = 365


def _takes_own_new_work(principal: Principal, responsible: AssigneeSpec | None) -> bool:
    """An agent creating work for itself or for its own person takes it (R56.1, R46.7): it passes through the rule
    as a take, which an agent may make, rather than as an assignment, which needs the person."""
    if responsible is None or channel_of(principal) is not Channel.AGENT:
        return False
    if responsible.agent_id is not None:
        return responsible.agent_id == principal.agent_id
    return responsible.member_id is not None and responsible.member_id == principal.member_id


def _norm_title(title: str) -> str:
    return " ".join(title.casefold().split())


@service
class WorkService:
    def __init__(self, deps: WorkDeps) -> None:
        self._d = deps

    # -- shared steps --------------------------------------------------------------------------------------------

    async def _text(self, principal: Principal, field_name: str, text: str, limit: int) -> TextField:
        return await self._d.journal.store_text(
            principal.org_id, field_name, text, author_member_id=principal.member_id, limit=limit
        )

    async def _imported_text(
        self, principal: Principal, field_name: str, text: str, limit: int, author: uuid.UUID | None
    ) -> TextField:
        """A text devkit holds, stored as written by its original member, or by nobody when devkit names none;
        never by the importing member, whose journal entry records the import."""
        return await self._d.journal.store_text(
            principal.org_id, field_name, text, author_member_id=author, limit=limit
        )

    async def _reason(self, principal: Principal, reason: str | None) -> TextField | None:
        if reason is None or reason == "":
            return None
        return await self._text(principal, "reason", reason, REASON_LIMIT)

    @staticmethod
    def _chain(item: WorkItem) -> ChainRef:
        if item.project_id is not None:
            return ChainRef.project(item.project_id)
        if item.initiative_id is None:
            raise ValueError("a work item belongs to a project or an initiative")
        return ChainRef.initiative(item.initiative_id)

    async def _record(
        self,
        principal: Principal | None,
        item: WorkItem,
        events: Sequence[DomainEvent],
        *,
        attribution: Attribution | None = None,
        locks: Mapping[uuid.UUID, ItemLock] | None = None,
    ) -> None:
        """Journal ``events`` of ``item``; ``locks`` are the unit's item locks when the caller read them already, so
        a unit that journals many items reads their locks once."""
        if not events:
            return
        who = attribution or (principal.attribution() if principal else Attribution.system(item.org_id))
        # Every entry about the item carries its verified state after the change (ADR 0035): the item as stored,
        # with the lock it holds once this unit's lock changes are made (so record after taking or releasing it).
        lock = locks.get(item.id) if locks is not None else await self._lock_of(item)
        after = item.verified(lock_claim=lock.claim_id if lock is not None else None)
        stamped = [
            event.with_payload(after=after)
            if event.subject_type == "item" and str(event.subject_id) == str(item.id)
            else event
            for event in events
        ]
        await self._d.journal.record(
            item.org_id, self._chain(item), stamped, who.with_context(item_id=item.id), project_id=item.project_id
        )
        changes = self._d.lock_changes.current() if self._d.lock_changes is not None else None
        if changes is not None:
            changes.journaled[item.id] = after["lock_claim"]

    async def now(self) -> dt.datetime:
        """The database's time (due dates, windows)."""
        return await self._d.clock.now()

    async def record_item(self, principal: Principal, item: WorkItem, events: Sequence[DomainEvent]) -> None:
        """Journal entries of the item a caller wrote apart from the item's own changes (a rank, D150)."""
        await self._record(principal, item, events)

    async def record_board_limits(
        self, principal: Principal, kind: Any, scope_id: uuid.UUID, event: DomainEvent
    ) -> None:
        """``board.limits_changed``: a project's or a plan's chain; a team's board goes to the organization chain."""
        org_id = principal.org_id
        if kind.value == "project":
            await self._d.journal.record(
                org_id, ChainRef.project(scope_id), [event], principal.attribution(), project_id=scope_id
            )
            return
        if kind.value == "plan":
            plan = await self._d.plans.get(org_id, scope_id)
            if plan is not None and plan.project_id is not None:
                chain = ChainRef.project(plan.project_id)
                await self._d.journal.record(
                    org_id, chain, [event], principal.attribution(), project_id=plan.project_id
                )
                return
        await self._d.journal.record(org_id, ChainRef.organization(org_id), [event], principal.attribution())

    async def label_ids(self, org_id: uuid.UUID, names: Sequence[str]) -> list[uuid.UUID]:
        """The labels of these names that exist (a board filter matches any of them)."""
        found = await self._d.labels.by_keys(org_id, {label_key(name) for name in names})
        return sorted(label.id for label in found.values())

    async def resolve_item(self, org_id: uuid.UUID, ref: str) -> WorkItem:
        """An item by its human id (``T-…``) or its ``itm_`` id; 404 otherwise."""
        item: WorkItem | None = None
        if is_item_id(ref):
            item = await self._d.items.get_by_human_id(org_id, ref)
        elif is_typeid(ref, "itm"):
            try:
                item = await self._d.items.get(org_id, decode(ref, "itm"))
            except InvalidTypeIdError:
                item = None
        if item is None:
            raise NotFound("work item")
        return item

    async def _role(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID | None,
        initiative_id: uuid.UUID | None,
        needed: ProjectRole,
        scope: Scope,
        writable: bool = False,
    ) -> ProjectRole:
        """The caller's role on the item's scope: its project's role, or for an initiative's own item contributor
        when the caller may change the initiative, viewer when it may read it."""
        if project_id is not None:
            info = await self._d.portfolio.require_project(
                principal, project_id, needed, scope=scope, writable=writable
            )
            return info.role or ProjectRole.VIEWER
        if initiative_id is None:
            raise NotFound("work item")
        access = await self._d.portfolio.require_initiative(
            principal, initiative_id, write=needed is not ProjectRole.VIEWER, scope=scope
        )
        return ProjectRole.CONTRIBUTOR if access.member else ProjectRole.VIEWER

    async def _item_role(
        self, principal: Principal, item: WorkItem, needed: ProjectRole, scope: Scope, writable: bool = False
    ) -> ProjectRole:
        """The caller's role on an existing item's scope. A project or initiative the caller may not see answers as
        an unknown item does, so no operation that names the item tells that it exists (R1.5)."""
        try:
            return await self._role(
                principal,
                project_id=item.project_id,
                initiative_id=item.initiative_id,
                needed=needed,
                scope=scope,
                writable=writable,
            )
        except NotFound as hidden:
            if hidden.slug is not ProblemType.NOT_FOUND or getattr(hidden, "kind", None) not in HIDING_KINDS:
                raise
            raise NotFound("work item") from None

    async def _lock_of(self, item: WorkItem) -> ItemLock | None:
        return (await self._d.locks.item_locks(item.org_id, [item.id])).get(item.id)

    async def _labels(self, org_id: uuid.UUID, names: Sequence[str]) -> frozenset[uuid.UUID]:
        if not names:
            return frozenset()
        found = await self._d.labels.by_keys(org_id, {label_key(name) for name in names})
        missing = [name for name in names if label_key(name) not in found]
        if missing:
            raise ValidationFailed(
                "Create a label before using it.", errors=[("/labels", f"unknown label: {missing[0][:50]}")]
            )
        return frozenset(label.id for label in found.values())

    async def _parent_depth(
        self, item_id: uuid.UUID | None, org_id: uuid.UUID, parent_ref: str
    ) -> tuple[WorkItem, int]:
        """The parent and the depth the item gets under it; cycles and depth are checked under the graph lock."""
        await self._d.graph.lock(org_id)
        parent = await self.resolve_item(org_id, parent_ref)
        if item_id is not None and (
            parent.id == item_id or await self._d.items.is_ancestor(org_id, item_id, parent.id)
        ):
            raise ValidationFailed(
                "An item cannot be placed under itself or one of its children.", errors=[("/parent", "cycle")]
            )
        height = await self._d.items.subtree_height(org_id, item_id) if item_id is not None else 0
        depth = parent.depth + 1
        if depth + height > MAX_DEPTH:
            raise ValidationFailed("Items nest at most 5 levels.", errors=[("/parent", "too deep")])
        return parent, depth

    async def _criteria(
        self, principal: Principal, given: Sequence[tuple[str, bool]], current: Sequence[Criterion]
    ) -> list[Criterion]:
        """Criteria in the order given; a text equal to a current one keeps its stored text."""
        by_text = {criterion.text.text: criterion.text for criterion in current}
        kept: list[Criterion] = []
        for text, checked in given:
            stored = by_text.get(text) or await self._text(principal, "criterion", text, CRITERION_LIMIT)
            kept.append(Criterion(stored, checked))
        return kept

    async def _description(
        self, principal: Principal, given: dict[str, str], current: dict[str, TextField]
    ) -> dict[str, TextField | None]:
        result: dict[str, TextField | None] = {}
        for name, text in given.items():
            if text == "":
                result[name] = None
            elif name in current and current[name].text == text:
                result[name] = current[name]
            else:
                result[name] = await self._text(principal, name, text, SECTION_LIMIT)
        return result

    async def _index(self, item: WorkItem) -> None:
        await self._d.search.upsert(item.org_id, item_document(item))

    async def _notify_watchers(self, principal: Principal, item: WorkItem, summary: str) -> None:
        """The watchers (the informed people) and the working members of each informed team who may see the item's
        project are told (R54.3); a team viewer never is (ADR 0048)."""
        if self._d.inbox is None:
            return
        watchers = list(await self._d.watches.watchers(item.org_id, item.id))
        teams = sorted(h.team_id for h in item.informed if h.kind is HolderKind.TEAM and h.team_id is not None)
        members: set[uuid.UUID] = set()
        for team_id in teams:
            members |= set(await self._d.directory.team_members(item.org_id, team_id, working=True))
        if members and item.project_id is not None:
            readers = await self._d.portfolio.members_with_role(
                item.org_id, item.project_id, ProjectRole.VIEWER, among=members
            )
            watchers += sorted(set(readers) - set(watchers))
        if watchers:
            await self._d.inbox.notify(
                item.org_id,
                member_ids=watchers,
                kind="notice",
                ref_type="item",
                ref_id=item.human_id,
                summary=summary,
                project_id=item.project_id,
                exclude=principal.member_id,
            )

    async def _notify_assignment(self, principal: Principal, item: WorkItem) -> None:
        if self._d.inbox is None:
            return
        if item.assignee_team_id is not None:
            # A team viewer never takes the team's work (ADR 0048): only its leads and members who may work in the
            # project are told, since a team that does not own the project may hold members who only view it.
            members: Collection[uuid.UUID] = await self._d.directory.team_members(
                item.org_id, item.assignee_team_id, working=True
            )
            if item.project_id is not None:
                members = await self._d.portfolio.members_with_role(
                    item.org_id, item.project_id, ProjectRole.CONTRIBUTOR, among=members
                )
            await self._d.inbox.notify(
                item.org_id,
                member_ids=members,
                kind="team_assignment",
                ref_type="item",
                ref_id=item.human_id,
                summary=f"{item.human_id} assigned to your team",
                project_id=item.project_id,
                group_key=f"item:{item.id}:team:{item.assignee_team_id}",
                exclude=principal.member_id,
            )
        elif item.assignee_member_id is not None and item.assignee_member_id != principal.member_id:
            await self._d.inbox.notify(
                item.org_id,
                member_ids=[item.assignee_member_id],
                kind="notice",
                ref_type="item",
                ref_id=item.human_id,
                summary=f"{item.human_id} assigned to you",
                project_id=item.project_id,
            )

    async def _mention(self, principal: Principal, item: WorkItem, written: Sequence[str | None] | None = None) -> None:
        """The item's mentions come from its whole description, every section, as the member's export reads them;
        the people ``written`` names (the sections an update changed) are told, and on create every section. An
        update records them even when no ``@`` is left, so a mention taken out of the text leaves the item's."""
        body = "\n".join(text.text for text in item.description.values() if text.text)
        if self._d.inbox is None or (written is None and "@" not in body):
            return
        await self._d.inbox.mention(
            principal,
            source_type="item",
            source_id=item.id,
            text=body,
            project_id=item.project_id,
            ref=f"item:{item.human_id}",
            written=None if written is None else "\n".join(text for text in written if text),
        )

    # -- views ---------------------------------------------------------------------------------------------------

    def history(self) -> WorkHistory:
        """The history read behind ``as_of``; 422 while it is not bound."""
        if self._d.history is None:
            raise not_kept("work items")
        return self._d.history

    async def views(
        self,
        principal: Principal,
        items: Sequence[WorkItem],
        roles: dict[uuid.UUID, ProjectRole],
        *,
        moment: AsOf | None = None,
    ) -> list[ItemView]:
        """Resolve locks, people, labels, children, blockers, watching and spent time for a page in one pass. Items
        read as of ``moment`` show their plan, whether they were overdue, their open take requests and their lock at
        that moment, and the rest (names, children, blockers, watching, spent time) as they are now."""
        if not items:
            return []
        org_id = principal.org_id
        ids = [item.id for item in items]
        locks = await self._d.locks.item_locks(org_id, ids, moment=moment)
        member_ids = {m for item in items for m in (item.assignee_member_id, item.created_by_member_id) if m}
        member_ids |= {lock.holder_member_id for lock in locks.values()}
        member_ids |= {t.author_member_id for item in items for t in item.description.values() if t.author_member_id}
        member_ids |= {c.text.author_member_id for item in items for c in item.criteria if c.text.author_member_id}
        people = {
            m.id: Person(m.id, m.display_name, m.former)
            for m in (await self._d.directory.members(org_id, member_ids)).values()
        }
        teams = dict(
            await self._d.directory.team_names(org_id, {i.assignee_team_id for i in items if i.assignee_team_id})
        )
        labels = await self._d.labels.many(org_id, {label for item in items for label in item.labels})
        children = await self._d.items.child_counts(org_id, ids)
        blockers = await self._d.graph.open_blockers(org_id, ids)
        watching = await self._d.watches.watching(org_id, principal.member_id, ids) if principal.member_id else set()
        spent = await self._d.spent.spent_minutes(principal, ids) if self._d.spent else {}
        projects = await self._d.portfolio.projects(org_id, {i.project_id for i in items if i.project_id})
        slugs = await self._d.portfolio.initiative_slugs(org_id, {i.initiative_id for i in items if i.initiative_id})
        parents = await self._d.items.many(org_id, {i.parent_id for i in items if i.parent_id})
        role_teams = {h.team_id for i in items for h in (*i.consulted, *i.informed) if h.team_id is not None}
        if role_teams:
            teams.update(await self._d.directory.team_names(org_id, role_teams))
        plan_ids = {i.plan_id for i in items if i.plan_id is not None}
        found_plans: list[Plan]
        if moment is None:  # the page's plans in one read
            found_plans = list((await self._d.plans.many(org_id, plan_ids)).values())
        else:
            past = [await self.history().plan(org_id, plan_id, moment=moment) for plan_id in plan_ids]
            found_plans = [plan for plan in past if plan is not None]
        # An item names its plan only to a reader who may see the plan: an initiative's plan holds the items linked to
        # the initiative, of any project, so a reader of the item may not see the plan (R1.5).
        seen = await seen_plans(self._d.portfolio, principal, found_plans)
        plans = {plan.id: (plan.human_id, plan.title) for plan in found_plans if plan.id in seen}
        milestones = await self._d.portfolio.milestone_refs(org_id, {i.milestone_id for i in items if i.milestone_id})
        overdue = await self.overdue(org_id, items, at=moment.committed_at if moment is not None else None)
        takes: dict[uuid.UUID, int] = {}
        open_units = {item.id: item_unit(item) for item in items if item.state.open}
        if self._d.inbox is not None and open_units:  # the page's open take requests, counted in one read
            counted = await self._d.inbox.open_take_counts(org_id, set(open_units.values()), moment=moment)
            takes = {item_id: counted.get(unit, 0) for item_id, unit in open_units.items()}
        views: list[ItemView] = []
        for item in items:
            scope = item.project_id or item.initiative_id
            views.append(
                ItemView(
                    item=item,
                    role=roles.get(scope, ProjectRole.VIEWER) if scope else ProjectRole.VIEWER,
                    project_key=projects[item.project_id].key
                    if item.project_id is not None and item.project_id in projects
                    else None,
                    initiative_slug=slugs.get(item.initiative_id) if item.initiative_id else None,
                    lock=locks.get(item.id),
                    people=people,
                    team_names=teams,
                    label_names=sorted(labels[label].name for label in item.labels if label in labels),
                    children_open=children.get(item.id, 0),
                    blocked_by_open=list(blockers.get(item.id, ())),
                    watching=item.id in watching,
                    spent_minutes=spent.get(item.id) if self._d.spent else None,
                    parent_human_id=parents[item.parent_id].human_id
                    if item.parent_id is not None and item.parent_id in parents
                    else None,
                    plan=plans.get(item.plan_id) if item.plan_id is not None else None,
                    milestone=milestones.get(item.milestone_id) if item.milestone_id is not None else None,
                    overdue=item.id in overdue,
                    take_requests_open=takes.get(item.id, 0),
                )
            )
        return views

    async def overdue(
        self, org_id: uuid.UUID, items: Sequence[WorkItem], *, at: dt.datetime | None = None
    ) -> set[uuid.UUID]:
        """Open items whose due date has fallen due at 00:00 of the next day in their project's time zone, else the
        organization's, else UTC (D148), now or at ``at`` (a past read): one answer for every reader."""
        due = [item for item in items if item.state.open and item.due_date is not None]
        if not due:
            return set()
        zones = await self._d.portfolio.project_time_zones(org_id, {i.project_id for i in due if i.project_id})
        organization = (await self._d.directory.organization(org_id)).time_zone
        now = at if at is not None else await self._d.clock.now()
        return {
            item.id
            for item in due
            if item.due_date is not None
            and is_overdue(
                item.due_date,
                open=True,
                now=now,
                time_zone=(zones.get(item.project_id) if item.project_id is not None else None) or organization,
            )
        }

    async def _view(self, principal: Principal, item: WorkItem, role: ProjectRole) -> ItemView:
        scope = item.project_id or item.initiative_id
        roles = {scope: role} if scope else {}
        return (await self.views(principal, [item], roles))[0]

    # -- items ---------------------------------------------------------------------------------------------------

    async def create_item(self, principal: Principal, command: NewItem) -> ItemView:
        if command.project_id is None and command.initiative_id is None:
            raise ValidationFailed(
                "A work item belongs to a project or an initiative.", errors=[("/project", "required")]
            )
        role = await self._role(
            principal,
            project_id=command.project_id,
            initiative_id=command.initiative_id,
            needed=ProjectRole.CONTRIBUTOR,
            scope=Scope.WORK,
            writable=True,
        )
        if command.project_id is not None and command.initiative_id is not None:
            await self._d.portfolio.require_initiative(principal, command.initiative_id, write=True)
        org_id = principal.org_id
        plan = await self._plan_for_new_work(principal, command.plan, command.project_id, role)
        if command.milestone_id is not None:
            if command.project_id is None:
                raise ValidationFailed("A milestone belongs to a project.", errors=[("/milestone", "no project")])
            await self._d.portfolio.require_milestone(principal, command.milestone_id, project_id=command.project_id)
        item_id = uuid7()
        parent_id: uuid.UUID | None = None
        depth = 0
        if command.parent is not None:
            parent, depth = await self._parent_depth(None, org_id, command.parent)
            parent_id = parent.id
        item_type = ItemType.of(command.type)
        found = await self._d.registry.template_for(org_id, item_type, command.template)
        await self._d.registry.validate_fields(org_id, found.template_ref, command.fields)
        now = await self._d.clock.now()
        description = await self._description(principal, command.description, {})
        given = command.criteria or [(text, False) for text in found.template.done_when]
        criteria = await self._criteria(principal, given, [])
        item, events = WorkItem.create(
            id=item_id,
            org_id=org_id,
            human_id=new_human_id(item_type, now, prefix=found.prefix),
            type=item_type,
            project_id=command.project_id,
            initiative_id=command.initiative_id,
            title=command.title,
            actor=Actor(principal.member_id, role),
            now=now,
            state=command.state,
            bucket=command.bucket,
            priority=command.priority,
            due_date=command.due_date,
            description=description,
            criteria=criteria,
            estimate_minutes=command.estimate_minutes,
            parent_id=parent_id,
            depth=depth,
            labels=await self._labels(org_id, command.labels),
            external_refs=command.external_refs,
            links=[ItemLink.of(kind, ref, f"/links/{n}") for n, (kind, ref) in enumerate(command.links)],
            reason=await self._reason(principal, command.reason),
            template_ref=found.template_ref,
            fields=command.fields,
            sections=[section.name for section in found.template.sections],
            plan_id=plan.id if plan is not None else None,
            milestone_id=command.milestone_id,
            capability=command.capability,
        )
        responsible = _first_spec(command.assignee_agent_id, command.assignee_team_id, command.assignee_member_id)
        if responsible is not None or command.accountable_member_id is not None:
            change = RoleChange(
                responsible=responsible if responsible is not None else UNCHANGED,
                accountable=command.accountable_member_id if command.accountable_member_id is not None else UNCHANGED,
                reason=command.reason,
                via=Via.TAKE if _takes_own_new_work(principal, responsible) else Via.ASSIGN,
            )
            assignment = await self._d.assignments.decide(principal, item, change, creator=True)
            item.hold(assignment.responsible)
            item.accountable_member_id = assignment.accountable
        await self._d.items.add(item)
        await self._index(item)
        await self._record(principal, item, events)
        await self._notify_assignment(principal, item)
        await self._mention(principal, item)
        return await self._view(principal, item, role)

    async def import_item(
        self,
        principal: Principal,
        *,
        human_id: str,
        type: str,
        title: str,
        state: str,
        bucket: str,
        priority: str,
        body: str,
        version: int,
        project_id: uuid.UUID | None = None,
        initiative_id: uuid.UUID | None = None,
        assignee_member_id: uuid.UUID | None = None,
        due_date: dt.date | None = None,
        links: Sequence[str] = (),
        created_at: dt.datetime | None = None,
        updated_at: dt.datetime | None = None,
        original_member: uuid.UUID | None = None,
        history: Sequence[ImportedChange] = (),
    ) -> uuid.UUID:
        """A devkit work item, created with its human id or moved to a newer devkit version in place (R32.4): its
        fields as devkit holds them, and each changelog entry newer than the stored version as its native entry.
        Runs in the importer's batch unit; the principal carries trust ``imported``. Its texts are stored as their
        original members wrote them (a reason as its changelog entry's member), and an item devkit names nobody for
        is created by nobody. devkit's item lock is history only: no lock is taken."""
        if not is_item_id(human_id):
            raise ValidationFailed("Not a work item's human id.", errors=[("/human_id", "not an item id")])
        if version < 1:
            raise ValidationFailed("A devkit version is 1 or more.", errors=[("/version", "below 1")])
        role = await self._role(
            principal,
            project_id=project_id,
            initiative_id=initiative_id,
            needed=ProjectRole.CONTRIBUTOR,
            scope=Scope.IMPORT,
            writable=True,
        )
        org_id = principal.org_id
        item_type = ItemType.of(type)
        found = await self._d.registry.template_for(principal.org_id, item_type, None)
        sections = [section.name for section in found.template.sections] or list(SECTIONS.get(item_type, ()))
        if not sections:
            raise ValidationFailed("The type's template has no description section.", errors=[("/type", "no section")])
        section = sections[0]
        now = await self._d.clock.now()
        item_links = [link_of(text, f"/links/{n}") for n, text in enumerate(links)]
        reasons = [
            await self._imported_text(principal, "reason", change.why, REASON_LIMIT, change.original_member)
            if change.why
            else None
            for change in history
        ]
        existing = await self._d.items.get_by_human_id(org_id, human_id)
        if existing is None:
            text = await self._imported_text(principal, section, body, SECTION_LIMIT, original_member) if body else None
            item, events = WorkItem.create(
                id=uuid7(),
                org_id=org_id,
                human_id=human_id,
                type=item_type,
                project_id=project_id,
                initiative_id=initiative_id,
                title=title,
                actor=Actor(original_member, role),
                now=now,
                state=state,
                bucket=bucket,
                priority=priority,
                assignee_member_id=assignee_member_id,
                due_date=due_date,
                description={section: text} if text is not None else {},
                links=item_links,
                imported=True,
                original_time=format_time(created_at) if created_at is not None else None,
                original_member=original_member,
                template_ref=found.template_ref,
                sections=sections,
            )
            item.version = version
            events += history_events(item.id, ItemState.READY, history, after_version=1, author_texts=reasons)
            await self._d.items.add(item)
        else:
            item = existing
            if item.version >= version:
                return item.id
            stored = item.version
            current = item.description.get(section)
            text = current if current is not None and current.text == body else None
            if text is None and body:
                text = await self._imported_text(principal, section, body, SECTION_LIMIT, original_member)
            started = item.state
            changed = item.apply_imported(
                title=title,
                state=state,
                bucket=bucket,
                priority=priority,
                assignee_member_id=assignee_member_id,
                due_date=due_date,
                description={**item.description, section: text},
                links=item_links,
                version=version,
                now=now,
                closed_by_member_id=original_member,
            )
            events = history_events(item.id, started, history, after_version=stored, author_texts=reasons)
            if not events and changed:
                payload = {"version": version, "changed": changed, **original(updated_at, original_member)}
                events = [DomainEvent("item.changed", "item", item.id, payload)]
            await self._d.items.save(item, based_on=stored)
        await self._index(item)
        await self._record(principal, item, events)
        return item.id

    async def move_item_template(
        self,
        principal: Principal,
        ref: str,
        *,
        template: str,
        fields: Mapping[str, Any],
        based_on: int | None,
        reason: str,
    ) -> ItemView:
        """``moveItemTemplate``: onto a newer template version of the item's type, with a reason (R41.5); the item's
        fields plus ``fields`` are validated against the new version, so a field it now requires and the item lacks
        answers 422 naming it."""
        item = await self.resolve_item(principal.org_id, ref)
        role = await self._item_role(principal, item, ProjectRole.CONTRIBUTOR, Scope.WORK, writable=True)
        found = await self._d.registry.template_for(principal.org_id, item.type, template)
        merged = {name: value for name, value in {**item.fields, **fields}.items() if value is not None}
        await self._d.registry.validate_fields(principal.org_id, found.template_ref, merged)
        stored = item.version
        events = item.move_template(
            found.template_ref,
            fields=merged,
            sections=[section.name for section in found.template.sections],
            actor=Actor(principal.member_id, role),
            based_on=based_on,
            reason=await self._text(principal, "reason", reason, REASON_LIMIT),
            now=await self._d.clock.now(),
        )
        await self._d.items.save(item, based_on=stored)
        await self._index(item)
        await self._record(principal, item, events)
        return await self._view(principal, item, role)

    async def item(self, principal: Principal, ref: str, *, moment: AsOf | None = None) -> ItemView:
        """``getItem``. As of ``moment``, the item as it was then (its version, title, state and roles, from the
        history tables); who may read it is decided at the present, and 404 ``did_not_exist_as_of`` answers only
        them (ADR 0036)."""
        item = await self.resolve_item(principal.org_id, ref)
        role = await self._item_role(principal, item, ProjectRole.VIEWER, Scope.READ)
        if moment is None:
            return await self._view(principal, item, role)
        past = (await self.history().many(principal.org_id, [item.id], moment=moment)).get(item.id)
        if past is None:
            raise NotFound.did_not_exist("work item", moment.committed_at)
        scope = past.project_id or past.initiative_id
        return (await self.views(principal, [past], {scope: role} if scope else {}, moment=moment))[0]

    async def list_items(
        self,
        principal: Principal,
        filters: ItemFilters,
        *,
        limit: int | None,
        cursor: str | None,
        moment: AsOf | None = None,
    ) -> ItemPage:
        """``listItems``; as of ``moment``, the items that matched then, each as it was (ADR 0036). Who may see them,
        and the label, parent and plan a filter names, are read as they are now."""
        require_scope(principal, Scope.READ)
        roles = await self._d.portfolio.roles(principal)
        initiatives = await self._d.portfolio.initiatives(principal)
        today = (await self._d.clock.now()).date()
        label_id: uuid.UUID | None = None
        if filters.label is not None:
            found = await self._d.labels.by_keys(principal.org_id, [label_key(filters.label)])
            if not found:
                return ItemPage([], None, 0 if filters.template or filters.type else None)
            label_id = next(iter(found.values())).id
        parent_id = (await self.resolve_item(principal.org_id, filters.parent)).id if filters.parent else None
        plan_id: uuid.UUID | None = None
        if filters.plan is not None:
            plan = await self._d.plans.get_by_human_id(principal.org_id, filters.plan)
            if plan is None:
                return ItemPage([], None, 0 if filters.template or filters.type else None)
            plan_id = plan.id
        due_before: dt.date | None = None
        if filters.due_within_days is not None:
            if not 0 <= filters.due_within_days <= DUE_WITHIN_MAXIMUM:
                raise ValidationFailed(
                    f"due_within_days is 0 to {DUE_WITHIN_MAXIMUM}.",
                    errors=[("/query/due_within_days", f"0 to {DUE_WITHIN_MAXIMUM}")],
                )
            due_before = today + dt.timedelta(days=filters.due_within_days + 1)
        me = principal.member_id
        if me is None and "me" in (filters.responsible, filters.assignee, filters.accountable):
            return ItemPage([], None, 0 if filters.template or filters.type else None)  # no person: nothing is theirs
        responsible_member = me if filters.responsible == "me" else filters.responsible_member_id
        if filters.assignee == "me":
            responsible_member = me
        elif filters.assignee_member_id is not None:
            responsible_member = filters.assignee_member_id
        query = ItemQuery(
            visible_projects=frozenset(roles),
            visible_initiatives=frozenset(initiatives),
            project_id=filters.project_id,
            initiative_id=filters.initiative_id,
            state=parse_enum(ItemState, filters.state, "/state") if filters.state else None,
            open=filters.open,
            bucket=parse_enum(Bucket, filters.bucket, "/bucket") if filters.bucket else None,
            assignee_member_id=responsible_member,
            assignee_agent_id=filters.responsible_agent_id,
            assignee_team_id=filters.responsible_team_id,
            unassigned=True if filters.responsible == "unassigned" else None,
            accountable_member_id=me if filters.accountable == "me" else filters.accountable_member_id,
            plan_id=plan_id,
            milestone_id=filters.milestone_id,
            due_before=due_before,
            label_id=label_id,
            type=ItemType.of(filters.type) if filters.type else None,
            template_ref=filters.template,
            blocked=filters.blocked,
            overdue_before=today if filters.overdue else None,
            parent_id=parent_id,
            linked_branch=filters.linked_branch,
            text=filters.text,
            sort=parse_enum(ItemSort, filters.sort, "/sort"),
        )
        org_id, wanted = principal.org_id, PageRequest.of(limit, cursor)
        if moment is None:
            page = await self._d.items.list(org_id, query, wanted)
        else:
            page = await self.history().items(org_id, query, wanted, moment=moment)
        total = None
        if filters.template or filters.type:
            if moment is None:
                total = await self._d.items.count_matching(org_id, query)
            else:
                total = await self.history().count_matching(org_id, query, moment=moment)
        scope_roles: dict[uuid.UUID, ProjectRole] = dict(roles)
        scope_roles.update(
            {iid: ProjectRole.CONTRIBUTOR if a.member else ProjectRole.VIEWER for iid, a in initiatives.items()}
        )
        return ItemPage(await self.views(principal, page.items, scope_roles, moment=moment), page.next_cursor, total)

    async def children(
        self, principal: Principal, ref: str, *, limit: int | None, cursor: str | None, moment: AsOf | None = None
    ) -> Page[ItemView]:
        """The item's direct children; as of ``moment``, its children then, each as it was."""
        parent = await self.resolve_item(principal.org_id, ref)
        role = await self._item_role(principal, parent, ProjectRole.VIEWER, Scope.READ)
        wanted = PageRequest.of(limit, cursor)
        if moment is None:
            page = await self._d.items.children(principal.org_id, parent.id, wanted)
        else:
            await self._existed(principal.org_id, parent, moment)
            page = await self.history().children(principal.org_id, parent.id, wanted, moment=moment)
        roles = await self._d.portfolio.roles(principal)
        roles.update({scope: role for scope in (parent.project_id, parent.initiative_id) if scope})
        return Page(await self.views(principal, page.items, roles, moment=moment), page.next_cursor)

    async def _existed(self, org_id: uuid.UUID, item: WorkItem, moment: AsOf) -> None:
        """404 ``did_not_exist_as_of`` for an item created after ``moment`` (checked once today's rights let the
        reader see it, so the answer tells nothing of an item it may not see)."""
        if item.id not in await self.history().many(org_id, [item.id], moment=moment):
            raise NotFound.did_not_exist("work item", moment.committed_at)

    async def update_item(
        self, principal: Principal, ref: str, update: ItemUpdate, *, based_on: int | None, reason: str | None
    ) -> ItemView:
        item = await self.resolve_item(principal.org_id, ref)
        role = await self._item_role(principal, item, ProjectRole.CONTRIBUTOR, Scope.WORK, writable=True)
        org_id = principal.org_id
        if isinstance(update.milestone_id, uuid.UUID):
            if item.project_id is None:
                raise ValidationFailed("A milestone belongs to a project.", errors=[("/milestone", "no project")])
            await self._d.portfolio.require_milestone(principal, update.milestone_id, project_id=item.project_id)
        responsible = update.responsible()
        assignment: Assignment | None = None
        if not isinstance(responsible, Unchanged):
            via = Via.HAND_BACK if responsible is None and self._own_work(principal, item) else Via.UPDATE
            assignment = await self._d.assignments.decide(
                principal, item, RoleChange(responsible=responsible, reason=reason, via=via)
            )
        parent_id: uuid.UUID | Unset | None = UNSET
        depth = 0
        old_depth = item.depth
        if not isinstance(update.parent, Unset):
            if update.parent is None:
                await self._d.graph.lock(org_id)
                parent_id = None
            else:
                parent, depth = await self._parent_depth(item.id, org_id, update.parent)
                parent_id = parent.id
        if isinstance(update.initiative_id, uuid.UUID):
            await self._d.portfolio.require_initiative(principal, update.initiative_id, write=True)
        template = (
            await self._d.registry.template_of(org_id, item.template_ref) if item.template_ref is not None else None
        )
        fields: dict[str, Any] | Unset = UNSET
        if not isinstance(update.fields, Unset):
            if item.template_ref is None:
                raise ValidationFailed(
                    "The item follows no template; move it to one first.", errors=[("/fields", "no template")]
                )
            merged = {name: value for name, value in {**item.fields, **update.fields}.items() if value is not None}
            await self._d.registry.validate_fields(org_id, item.template_ref, merged, current=False)
            fields = merged
        changes = ItemChanges(
            fields=fields,
            sections=[section.name for section in template.sections] if template is not None else None,
            title=update.title,
            bucket=update.bucket,
            priority=update.priority,
            due_date=update.due_date,
            milestone_id=update.milestone_id,
            capability=update.capability,
            description=UNSET
            if isinstance(update.description, Unset)
            else await self._description(principal, update.description, item.description),
            criteria=UNSET
            if isinstance(update.criteria, Unset)
            else await self._criteria(principal, update.criteria, item.criteria),
            estimate_minutes=update.estimate_minutes,
            parent_id=parent_id,
            depth=depth,
            initiative_id=update.initiative_id,
            labels=UNSET if isinstance(update.labels, Unset) else await self._labels(org_id, update.labels),
            external_refs=update.external_refs,
            links=UNSET
            if isinstance(update.links, Unset)
            else [ItemLink.of(kind, ref_, f"/links/{n}") for n, (kind, ref_) in enumerate(update.links)],
        )
        lock = await self._lock_of(item)
        stored = item.version
        events = item.change(
            changes,
            actor=Actor(principal.member_id, role),
            lock_holder=lock.holder_member_id if lock else None,
            based_on=based_on,
            now=await self._d.clock.now(),
            reason=await self._reason(principal, reason),
            assignment=assignment,
        )
        await self._d.items.save(item, based_on=stored)
        if item.depth != old_depth:
            await self._d.items.shift_depths(org_id, item.id, item.depth - old_depth)
        await self._index(item)
        released = assignment is not None and assignment.release_lock
        if released:
            await self._d.locks.release_item_lock(principal, item_id=item.id, reason="released")
        await self._record(principal, item, events)
        if not released:
            await self._renew(principal, item)
        if assignment is not None and assignment.responsible_changed:
            await self._tell_assignment(principal, item, assignment)
        if not isinstance(update.description, Unset):
            await self._mention(principal, item, list(update.description.values()))
        await self._notify_watchers(principal, item, f"{item.human_id} changed")
        return await self._view(principal, item, role)

    async def transition_item(
        self,
        principal: Principal,
        ref: str,
        command: TransitionInput,
        *,
        via: str | None = None,
        wip: Mapping[str, int] | None = None,
    ) -> ItemView:
        """``transitionItem``; a board move names ``via`` board and the WIP limit it went over (D140)."""
        item = await self.resolve_item(principal.org_id, ref)
        role = await self._item_role(principal, item, ProjectRole.CONTRIBUTOR, Scope.WORK, writable=True)
        event = parse_enum(ItemEvent, command.event, "/event")
        lock = await self._lock_of(item)
        branch = command.branch
        taking: Assignment | None = None
        if event is ItemEvent.START:
            if item.project_id is None:
                raise ValidationFailed(
                    "Starting takes the item's lock in its project; link the item to a project first.",
                    errors=[("/event", "no project")],
                )
            if branch is None and command.session_id is not None and self._d.sessions is not None:
                branch = await self._d.sessions.session_branch(principal, command.session_id)
            taking = await self._start_takes(principal, item)
        open_children: list[str] = []
        missing: Sequence[str] = ()
        if event is ItemEvent.DONE:
            open_children = list(await self._d.items.open_children(principal.org_id, item.id))
            if self._d.done is not None and item.template_ref is not None:
                missing = await self._d.done.missing_for_done(
                    principal.org_id,
                    item.id,
                    project_id=item.project_id,
                    template_ref=item.template_ref,
                    requester=item.created_by_member_id,
                )
        stored = item.version
        outcome = item.transition(
            event,
            actor=Actor(principal.member_id, role),
            lock_holder=lock.holder_member_id if lock else None,
            based_on=command.base_version if command.base_version is not None else item.version,
            now=await self._d.clock.now(),
            reason=await self._reason(principal, command.reason),
            branch=branch,
            evidence=command.evidence,
            unchecked_ok=command.unchecked_ok,
            open_children=open_children,
            missing=missing,
        )
        await self._apply_lock(
            principal, item, outcome, release_reason="item_closed" if not item.state.open else "released"
        )
        events = list(outcome.events)
        if taking is not None:
            events += item.take_on_start(taking)
        await self._d.items.save(item, based_on=stored)
        if via is not None or wip is not None:
            extra = {"via": via, "wip": dict(wip) if wip is not None else None}
            events = [
                dataclasses.replace(e, payload={**e.payload, **extra}) if e.type == "item.transitioned" else e
                for e in events
            ]
        await self._record(principal, item, events)
        if outcome.lock is None:
            await self._renew(principal, item)
        if not item.state.open and self._d.inbox is not None:
            words = f"{item.human_id} is {item.state.value.replace('_', ' ')}."
            await self._d.inbox.withdraw_takes(item.org_id, item_unit(item), reason="unit_closed", words=words)
        await self._notify_watchers(principal, item, f"{item.human_id} is {item.state.value.replace('_', ' ')}")
        return await self._view(principal, item, role)

    async def _start_takes(self, principal: Principal, item: WorkItem) -> Assignment | None:
        """Starting unassigned work that may be taken at once takes it for the starter's person (R24.1, R56.1),
        through the rule as a take, for a person and for an agent alike; an agent starts only its own set of work
        (itself, its person, its person's agents, a team of its person: 403 ``person-required`` otherwise)."""
        actor = await self._d.assignments.actor(principal, item.project_id)
        if actor.is_agent and not may_work_on(actor, item.responsible):
            raise PersonRequired(
                "This work is someone else's; your person starts it, or asks to take it.",
                console_path=f"/items/{item.human_id}",
                command=f"baton work take {item.human_id}",
            )
        if item.responsible is not None or principal.member_id is None:
            return None
        unit = await self._d.assignments.unit(principal, item)
        if not unit.takeable:
            return None  # work of a plan closed to taking starts as it is; its decider assigns it
        take = RoleChange(responsible=AssigneeSpec(member_id=principal.member_id), via=Via.TAKE)
        return await self._d.assignments.decide(principal, item, take)

    async def _apply_lock(
        self, principal: Principal, item: WorkItem, outcome: TransitionOutcome, *, release_reason: str
    ) -> None:
        if outcome.lock is LockAction.TAKE and item.project_id is not None:
            await self._d.locks.lock_item(
                principal, item_id=item.id, project_id=item.project_id, branch=item.linked_branch
            )
        elif outcome.lock is LockAction.RELEASE:
            await self._d.locks.release_item_lock(principal, item_id=item.id, reason=release_reason)

    async def delegate_item(
        self, principal: Principal, ref: str, *, to: AssigneeSpec, reason: str, based_on: int | None
    ) -> ItemView:
        """The lock holder or a maintainer hands the item to a member, a team or an agent through the rule; the
        holder's lock is released and an item in progress returns to ready (R24.5, R54.7)."""
        item = await self.resolve_item(principal.org_id, ref)
        role = await self._item_role(principal, item, ProjectRole.CONTRIBUTOR, Scope.WORK, writable=True)
        assignment = await self._d.assignments.decide(
            principal, item, RoleChange(responsible=to, reason=reason, via=Via.DELEGATE)
        )
        return await self._apply_assignment(principal, item, role, assignment, based_on=based_on)

    async def assign_item(
        self,
        principal: Principal,
        ref: str,
        change: RoleChange,
        *,
        based_on: int | None,
        confirmed_tool: bool = False,
        session_is_own_chat: bool = False,
    ) -> tuple[ItemView, Assignment]:
        """``assignItem``: any role of the item through the one rule; the responsible handing their own work back
        to nobody is a hand-back (D159), which tells whoever assigned it, the accountable and the informed."""
        item = await self.resolve_item(principal.org_id, ref)
        role = await self._item_role(principal, item, ProjectRole.CONTRIBUTOR, Scope.WORK, writable=True)
        if change.responsible is None and self._own_work(principal, item):
            change = dataclasses.replace(change, via=Via.HAND_BACK)
        assignment = await self._d.assignments.decide(
            principal, item, change, confirmed_tool=confirmed_tool, session_is_own_chat=session_is_own_chat
        )
        view = await self._apply_assignment(principal, item, role, assignment, based_on=based_on)
        return view, assignment

    async def apply_assignment(
        self,
        principal: Principal,
        item: WorkItem,
        role: ProjectRole,
        assignment: Assignment,
        *,
        distribution: uuid.UUID | None = None,
        tell: bool = True,
    ) -> ItemView:
        """A decided assignment of another path (a distribution's change, ``via`` distribution); without ``tell``
        nobody hears of it here, because the path tells everyone once for all its changes (R55.5)."""
        return await self._apply_assignment(
            principal, item, role, assignment, based_on=None, distribution=distribution, tell=tell
        )

    async def tell_distribution(
        self,
        principal: Principal,
        *,
        plan: str,
        project_id: uuid.UUID | None,
        changes: Sequence[tuple[str, Assignment]],
        reason: str,
    ) -> None:
        """R55.5: each person whose work a distribution changed gets one inbox entry about the plan, listing the
        units they or their agents got or lost and who applied it (sanitized inline, D221), with the reason beside
        the summary as the applier's text (D258). The person who applied it is not told."""
        if self._d.inbox is None:
            return
        got: dict[uuid.UUID, list[str]] = {}
        lost: dict[uuid.UUID, list[str]] = {}
        for ref, assignment in changes:
            if not assignment.responsible_changed:
                continue
            after, before = assignment.responsible, assignment.previous_responsible
            if after is not None and (member := _person(after)) is not None:
                got.setdefault(member, []).append(ref)
            if before is not None and (member := _person(before)) is not None:
                lost.setdefault(member, []).append(ref)
        actor = principal.member_id
        who = await self._name_of(principal.org_id, actor)
        head = f"{plan} distributed" + (f" by {who}" if who else "")
        for member in sorted(got.keys() | lost.keys(), key=str):
            if member == actor:
                continue
            await self._d.inbox.notify(
                principal.org_id,
                member_ids=[member],
                kind="assignment",
                ref_type="plan",
                ref_id=plan,
                summary=_distributed(head, got.get(member, []), lost.get(member, [])),
                project_id=project_id,
                reason=reason,
                reason_author_member_id=actor,
            )

    async def _apply_assignment(
        self,
        principal: Principal,
        item: WorkItem,
        role: ProjectRole,
        assignment: Assignment,
        *,
        based_on: int | None,
        distribution: uuid.UUID | None = None,
        request: uuid.UUID | None = None,
        attribution: Attribution | None = None,
        tell: bool = True,
    ) -> ItemView:
        """Store and journal a decided assignment, release the lock when the work changed hands under it, and tell
        the people the change concerns (R54.6) unless the caller tells them itself."""
        stored = item.version
        reason = await self._reason(principal, assignment.reason)
        outcome = item.assign(
            assignment,
            based_on=based_on if based_on is not None else item.version,
            now=await self._d.clock.now(),
            reason=reason,
            distribution=distribution,
            request=request,
        )
        if not outcome.events:
            return await self._view(principal, item, role)
        if outcome.lock is LockAction.RELEASE:
            await self._d.locks.release_item_lock(principal, item_id=item.id, reason="released")
        await self._d.items.save(item, based_on=stored)
        await self._record(principal, item, outcome.events, attribution=attribution)
        if outcome.lock is None:
            await self._renew(principal, item)
        if tell:
            await self._tell_assignment(principal, item, assignment)
        return await self._view(principal, item, role)

    def _own_work(self, principal: Principal, item: WorkItem) -> bool:
        """The caller's person is responsible for the item, directly or through one of their agents."""
        responsible = item.responsible
        return responsible is not None and responsible.of_person(principal.member_id)

    async def _renew(self, principal: Principal, item: WorkItem) -> None:
        """Any action of the lock's holder on the item renews its lock in the same unit (D149 as changed)."""
        if principal.member_id is not None and item.project_id is not None and item.state.open:
            await self._d.locks.renew_lock_by_action(principal, item_id=item.id)

    async def _tell_assignment(
        self, principal: Principal | None, item: WorkItem, assignment: Assignment, *, actor: uuid.UUID | None = None
    ) -> None:
        """The new and the previous responsible, the accountable and the informed, and a new accountable and the
        people newly consulted or informed hear of it (R54.6); a hand-back tells whoever assigned it, the accountable
        and the informed (D159). A change of responsible says who made it, sanitized inline (D221), and carries the
        reason beside the summary as the actor's text, never inside it (D258). The actor (the caller's person, else
        ``actor``) is never told of their own change."""
        if self._d.inbox is None:
            return
        org_id = item.org_id
        actor = principal.member_id if principal is not None else actor
        told: set[uuid.UUID] = set()
        who = await self._name_of(org_id, actor) if principal is not None else None
        why = assignment.reason or None

        def said(text: str, by: str) -> str:
            """``text`` and who made the change (``by`` before the name)."""
            return text + (f"{by}{who}" if who else "")

        async def tell(
            members: Collection[uuid.UUID | None], kind: str, summary: str, *, with_reason: bool = False
        ) -> None:
            chosen = [m for m in dict.fromkeys(members) if m is not None and m != actor and m not in told]
            if not chosen or self._d.inbox is None:
                return
            told.update(chosen)
            await self._d.inbox.notify(
                org_id,
                member_ids=chosen,
                kind=kind,
                ref_type="item",
                ref_id=item.human_id,
                summary=summary,
                project_id=item.project_id,
                reason=why if with_reason else None,
                reason_author_member_id=actor if with_reason and why else None,
            )

        if assignment.responsible_changed:
            after, before = assignment.responsible, assignment.previous_responsible
            if after is not None and after.kind is HolderKind.TEAM and principal is not None:
                await self._notify_assignment(principal, item)
            elif after is not None and assignment.via is Via.DELEGATE:
                await tell([after.member_id], "delegated_item", f"{item.human_id} delegated to you", with_reason=True)
            elif after is not None:
                await tell(
                    [after.member_id], "assignment", said(f"{item.human_id} assigned to you", " by "), with_reason=True
                )
            if before is not None and before.member_id is not None:
                gone = said(f"{item.human_id} is no longer yours", ", changed by ")
                await tell([before.member_id], "assignment", gone, with_reason=True)
            if assignment.via is Via.HAND_BACK:
                people = [_person(h) for h in assignment.informed]
                await tell(
                    [await self._last_assigner(item), assignment.accountable, *people],
                    "assignment",
                    f"{item.human_id} was handed back",
                )
            else:
                kept = [_person(h) for h in assignment.informed if h not in assignment.informed_added]
                answers = None if assignment.accountable_changed else assignment.accountable
                await tell(
                    [answers, *kept],
                    "assignment",
                    said(f"{item.human_id} has a new responsible", ", changed by "),
                    with_reason=True,
                )
        if assignment.accountable_changed and assignment.accountable is not None:
            await tell([assignment.accountable], "assignment", f"You answer for {item.human_id}")
        await tell(
            [_person(h) for h in assignment.consulted_added], "consulted", f"You are consulted on {item.human_id}"
        )
        if assignment.via is not Via.WATCH:
            await tell(
                [_person(h) for h in assignment.informed_added], "informed", f"You are informed of {item.human_id}"
            )

    async def _name_of(self, org_id: uuid.UUID, member_id: uuid.UUID | None) -> str | None:
        """A member's display name for a summary, sanitized inline (D221); None when there is no such member."""
        if member_id is None:
            return None
        found = (await self._d.directory.members(org_id, [member_id])).get(member_id)
        return sanitize_inline(found.display_name) if found is not None else None

    async def _last_assigner(self, item: WorkItem) -> uuid.UUID | None:
        """Who last gave the item to someone (the newest ``item.assigned`` entry with a person)."""
        page = await self._d.journal.entries(
            item.org_id,
            EntryQuery(subject_type="item", subject_id=str(item.id), type_prefixes=("item.assigned", "item.delegated")),
            PageRequest(limit=20),
        )
        for entry in page.items:
            if entry.type in ("item.assigned", "item.delegated") and entry.attribution.member_id is not None:
                return entry.attribution.member_id
        return None

    async def take_item(
        self, principal: Principal, ref: str, *, for_person: bool, note: str | None, based_on: int | None
    ) -> TakeOutcome:
        """``takeItem``: taken at once what R56.1 allows (unassigned work in no plan or a plan open to take, a
        team's work for one of its members), else a take request to the decider baton chooses (R56.3), within the
        organization's limits (R56.7). Work under another member's lock opens nothing (409, R56.6)."""
        item = await self.resolve_item(principal.org_id, ref)
        role = await self._item_role(principal, item, ProjectRole.CONTRIBUTOR, Scope.INBOX, writable=True)
        if principal.member_id is None:
            raise ValidationFailed("A member, or an agent for its member, takes work.", errors=[("", "no member")])
        if not item.state.open:
            state = item.state.value.replace("_", " ")
            raise ValidationFailed(f"{item.human_id} is {state}; reopen it first.", errors=[("/item", state)])
        plan = await self._d.plans.get(item.org_id, item.plan_id) if item.plan_id is not None else None
        if plan is not None and plan.state is not None and plan.state.value == "superseded":
            raise ValidationFailed("The item's plan is superseded.", errors=[("/item", "plan superseded")])
        for_agent = principal.agent_id is not None and not for_person
        taker = (
            AssigneeSpec(agent_id=principal.agent_id)
            if for_agent and principal.agent_id is not None
            else AssigneeSpec(member_id=principal.member_id)
        )
        unit = await self._d.assignments.unit(principal, item)
        actor = await self._d.assignments.actor(principal, item.project_id)
        if unit.lock_holder is not None and unit.lock_holder != principal.member_id:
            raise WorkInProgress(
                "Another member holds this item's lock: the holder or a maintainer delegates it.",
                holder=unit.lock_holder_ref,
            )
        current = item.responsible
        team_take = current is not None and current.kind is HolderKind.TEAM and current.team_id in actor.team_ids
        if team_take or unit.takeable or (current is not None and current.of_person(principal.member_id)):
            via = Via.TEAM_TAKE if team_take else Via.TAKE
            assignment = await self._d.assignments.decide(principal, item, RoleChange(responsible=taker, via=via))
            view = await self._apply_assignment(principal, item, role, assignment, based_on=based_on)
            if self._d.inbox is not None and assignment.responsible_changed:
                person = await self._name_of(item.org_id, principal.member_id)
                await self._d.inbox.withdraw_takes(
                    item.org_id,
                    item_unit(item),
                    reason="taken_by_other",
                    words=f"taken by {person}" if person is not None else None,
                )
            return TakeOutcome(view, None, None, assignment.warnings)
        if actor.is_agent and current is not None and current.kind is not HolderKind.TEAM:
            raise PersonRequired(
                "This work is assigned to someone else; your person asks to take it.",
                console_path=unit.how.console_path,
                command=f"baton work take {item.human_id}",
            )
        request = await self._ask_to_take(principal, item, actor, for_agent=for_agent, note=note, plan=plan)
        return TakeOutcome(await self._view(principal, item, role), request, request.to.member_id, ())

    async def request_bodies(self, org_id: uuid.UUID, requests: Sequence[TakeRequest]) -> list[dict[str, Any]]:
        """The inbox's ``Request`` bodies of take requests this context opened."""
        if self._d.inbox is None:
            return []
        return await self._d.inbox.request_bodies(org_id, requests)

    async def _ask_to_take(
        self,
        principal: Principal,
        item: WorkItem,
        actor: AssignmentActor,
        *,
        for_agent: bool,
        note: str | None,
        plan: Plan | None,
    ) -> TakeRequest:
        """Open a take request to the first of the work's accountable, its plan's owner and the project's
        maintainers (member id order) who holds a role and is not away (R56.3), within the limits (R56.7)."""
        inbox = self._d.inbox
        member = principal.member_id
        if inbox is None or member is None or item.project_id is None:
            raise ValidationFailed("Only work of a project can be asked for.", errors=[("/item", "no project")])
        org_id = principal.org_id
        unit = item_unit(item)
        mine = [
            request.id
            for request in await inbox.open_takes(org_id, unit)
            if request.from_member_id == member and request.from_agent_id == principal.agent_id
        ]
        in_project = await inbox.open_takes_of(org_id, item.project_id, member, principal.agent_id)
        require_take_limits(
            actor, open_for_unit=mine, open_in_project=in_project, limits=await self._d.directory.work_limits(org_id)
        )
        decider, _ = await self._decider(item, plan, requester=member)
        if decider is None:
            raise ValidationFailed(
                "Nobody can decide this take request now: no maintainer of the project is available.",
                errors=[("/item", "no decider")],
            )
        request = await inbox.open_take(
            principal,
            unit=unit,
            title=item.title,
            project_id=item.project_id,
            decider=decider,
            take_for=TakeFor.AGENT if for_agent else TakeFor.PERSON,
            note=note,
        )
        await self._tell_responsible_of_take(item, requester=member, decider=decider.member_id)
        return request

    async def _tell_responsible_of_take(self, item: WorkItem, *, requester: uuid.UUID, decider: uuid.UUID) -> None:
        """The person responsible for the work is told who asked to take it and who decides (AC-305); an agent that
        is responsible hears in its briefing, never in its person's inbox (R54.3), and a responsible who decides
        already holds the request itself, so one request is one entry for them."""
        holder = item.assignee_member_id
        if self._d.inbox is None or holder is None or item.assignee_agent_id is not None or holder == decider:
            return
        asker = await self._name_of(item.org_id, requester) or "Someone"
        decides = await self._name_of(item.org_id, decider) or "a maintainer"
        await self._d.inbox.notify(
            item.org_id,
            member_ids=[holder],
            kind="notice",
            ref_type="item",
            ref_id=item.human_id,
            summary=f"{asker} asked to take {item.human_id}, which is yours; {decides} decides",
            project_id=item.project_id,
        )

    async def _decider(
        self, item: WorkItem, plan: Plan | None, *, requester: uuid.UUID
    ) -> tuple[Decider | None, dict[uuid.UUID, PassedOver]]:
        """The first of the item's accountable, its plan's owner and the project's maintainers (member id order) who
        may work in the project (a contributor or more: a viewer never decides, ADR 0048) and is not away today
        (R56.3), and why each person of the chain who cannot decide is passed over; the requester never decides their
        own request."""
        org_id, project_id = item.org_id, item.project_id
        if project_id is None:
            return None, {}
        maintainers = await self._d.portfolio.members_with_role(org_id, project_id, ProjectRole.MAINTAINER)
        chain: list[tuple[DeciderBasis, uuid.UUID]] = []
        if item.accountable_member_id is not None:
            chain.append((DeciderBasis.ACCOUNTABLE, item.accountable_member_id))
        if plan is not None and plan.owner_member_id is not None:
            chain.append((DeciderBasis.PLAN_OWNER, plan.owner_member_id))
        chain += [(DeciderBasis.MAINTAINER, m) for m in sorted(maintainers, key=str)]
        people = {m for _, m in chain}
        with_role = await self._d.portfolio.members_with_role(org_id, project_id, ProjectRole.CONTRIBUTOR, among=people)
        facts = await self._d.directory.work_facts(org_id, people)
        away = {m: f.availability.until for m, f in facts.items() if f.availability.away}
        unable = {m: PassedOver(m, PassReason.NO_ROLE) for m in people if m not in with_role}
        unable |= {m: PassedOver(m, PassReason.AWAY, until) for m, until in away.items() if m in with_role}
        return choose_decider(chain, away=away, with_role=with_role, requester=requester), unable

    async def pass_on_takes(self, org_id: uuid.UUID) -> int:
        """The timer's pass (R56.3): each open take request of an item whose decider is away today (the database's
        day) or holds no role on the project any more goes to the next decider of the item's chain, told to the
        new decider and journaled as ``request.passed``; one whose decider can answer, or that nobody else may
        decide, stays. Running it again changes nothing. Answers how many requests it passed on."""
        inbox = self._d.inbox
        if inbox is None:
            return 0
        passed = 0
        for project_id in await self._d.portfolio.active_project_ids(org_id):
            requests = [
                request
                for request in await inbox.open_takes_in_project(org_id, project_id)
                if (request.subject_ref or "").startswith(ITEM_UNIT) and request.to.member_id is not None
            ]
            if not requests:
                continue
            refs = [(request.subject_ref or "").removeprefix(ITEM_UNIT) for request in requests]
            items = await self._d.items.many_by_human_id(org_id, refs)
            for request, ref in zip(requests, refs, strict=True):
                item = items.get(ref)
                current = request.to.member_id
                if item is None or current is None:
                    continue
                plan = await self._d.plans.get(org_id, item.plan_id) if item.plan_id is not None else None
                decider, unable = await self._decider(item, plan, requester=request.from_member_id)
                if current not in unable or decider is None or decider.member_id == current:
                    continue
                await inbox.pass_take_on(
                    org_id, request.id, Decider(decider.member_id, decider.basis, (unable[current],))
                )
                passed += 1
        return passed

    async def _plan_for_new_work(
        self, principal: Principal, ref: str | None, project_id: uuid.UUID | None, role: ProjectRole
    ) -> Plan | None:
        """A new item created in a plan: the plan's owner, a maintainer or an admin adds work to it (R26.9)."""
        if ref is None:
            return None
        plan = await self._d.plans.get_by_human_id(principal.org_id, ref)
        if plan is None or (project_id is not None and plan.project_id not in (None, project_id)):
            raise ValidationFailed("No such plan in this project.", errors=[("/plan", "unknown plan")])
        plan.require_work()
        owner = principal.member_id is not None and principal.member_id == plan.owner_member_id
        if not (owner or role.at_least(ProjectRole.MAINTAINER) or principal.is_admin()):
            raise Forbidden("The plan's owner, a maintainer or an admin adds work to a plan.")
        return plan

    async def renew_item_lock(self, principal: Principal, ref: str) -> ItemView:
        """``renewItemLock``: the holder, or their agent, renews the lock for the lock time from now (D149)."""
        item = await self.resolve_item(principal.org_id, ref)
        role = await self._item_role(principal, item, ProjectRole.CONTRIBUTOR, Scope.WORK, writable=True)
        await self._d.locks.renew_item_lock(principal, item_id=item.id)
        renewed = await self.resolve_item(principal.org_id, ref)
        return await self._view(principal, renewed, role)

    async def on_item_lock_expiring(self, fact: ItemLockExpiring) -> None:
        """An hour before a lock runs out its holder gets one inbox notice with the renew action (D149)."""
        if self._d.inbox is None:
            return
        item = (await self._d.items.many(fact.org_id, [fact.item_id])).get(fact.item_id)
        if item is None:
            return
        await self._d.inbox.notify(
            fact.org_id,
            member_ids=[fact.holder_member_id],
            kind="lock_expiring",
            ref_type="item",
            ref_id=item.human_id,
            summary=f"Your lock on {item.human_id} ends in an hour",
            project_id=item.project_id,
            group_key=f"lock:{fact.claim_id}:{format_time(fact.lease_end)}",
        )

    async def on_item_lock_renewed(self, fact: ItemLockRenewed) -> None:
        """What renewed the lock, on the item (``WorkItem.lock.renewed_by``), in the renewal's unit."""
        if self._d.load is not None:
            await self._d.load.record_lock_renewal(fact.org_id, fact.item_id, fact.cause)

    async def on_take_accepted(self, fact: TakeAccepted) -> None:
        """A decider accepted a take request of an item: the requester becomes responsible through the rule, with
        the request as its reason (R56.4); a refusal undoes the answer."""
        if not fact.unit.startswith(ITEM_UNIT):
            return
        item = await self._d.items.get_by_human_id(fact.org_id, fact.unit.removeprefix(ITEM_UNIT))
        if item is None:
            raise NotFound("work item")
        requester = fact.requester
        if requester.member_id is None:
            raise ValidationFailed("A take request names its requester.", errors=[("/request", "no requester")])
        spec = (
            AssigneeSpec(agent_id=requester.agent_id)
            if fact.take_for == TakeFor.AGENT.value and requester.agent_id is not None
            else AssigneeSpec(member_id=requester.member_id)
        )
        principal = fact.decider_principal
        role = await self._item_role(principal, item, ProjectRole.VIEWER, Scope.INBOX)
        assignment = await self._d.assignments.decide(
            principal,
            item,
            RoleChange(responsible=spec, via=Via.TAKE),
            confirmed_tool=fact.confirmed_tool,
            session_is_own_chat=fact.session_is_own_chat,
        )
        await self._apply_assignment(principal, item, role, assignment, based_on=None, request=fact.request_id)

    async def changelog(
        self, principal: Principal, ref: str, *, limit: int | None, cursor: str | None, moment: AsOf | None = None
    ) -> Page[ChangelogLine]:
        """The item's journal entries, newest first, with each entry's reason text (R23.2); as of ``moment``, the
        entries committed by then."""
        item = await self.resolve_item(principal.org_id, ref)
        await self._item_role(principal, item, ProjectRole.VIEWER, Scope.READ)
        if moment is not None:
            await self._existed(principal.org_id, item, moment)
        page = await self._d.journal.entries(
            principal.org_id,
            EntryQuery(subject_type="item", subject_id=str(item.id)),
            PageRequest.of(limit, cursor),
            position=moment.position if moment is not None else None,
        )
        reason_ids = [text_id for entry in page.items for name, text_id, _ in entry.text_refs if name == "reason"]
        texts = await self._d.journal.texts(principal.org_id, reason_ids) if reason_ids else {}
        holders = {
            entry.id: (_holder_of(entry.payload, "from"), _holder_of(entry.payload, "to"))
            for entry in page.items
            if entry.type in _ASSIGNMENTS
        }
        teams = {holder.team_id for pair in holders.values() for holder in pair if holder and holder.team_id}
        team_names = await self._d.directory.team_names(principal.org_id, teams) if teams else {}
        lines: list[ChangelogLine] = []
        for entry in page.items:
            reason_id = next((text_id for name, text_id, _ in entry.text_refs if name == "reason"), None)
            text = texts.get(reason_id) if reason_id else None
            payload = dict(entry.payload)
            before, after = holders.get(entry.id, (None, None))
            lines.append(
                ChangelogLine(
                    entry.id,
                    entry.type,
                    entry.recorded_at,
                    entry.attribution,
                    payload.get("version"),
                    payload,
                    text.body if text else None,
                    text.author_member_id if text else None,
                    payload.get("original_time"),
                    _member_id(payload.get("original_member")),
                    assignee_from=before,
                    assignee_to=after,
                    team_names=team_names,
                )
            )
        return Page(lines, page.next_cursor)

    # -- dependencies --------------------------------------------------------------------------------------------

    async def dependencies(self, principal: Principal, ref: str, *, moment: AsOf | None = None) -> Dependencies:
        """The item's blockers and what it blocks; as of ``moment``, the dependencies then, with each blocker's state
        then."""
        item = await self.resolve_item(principal.org_id, ref)
        await self._item_role(principal, item, ProjectRole.VIEWER, Scope.READ)
        if moment is not None:
            await self._existed(principal.org_id, item, moment)
            blockers, blocking = await self.history().dependencies(principal.org_id, item.id, moment=moment)
            return Dependencies(list(blockers), list(blocking))
        return Dependencies(
            list(await self._d.graph.blockers(principal.org_id, item.id)),
            list(await self._d.graph.blocking(principal.org_id, item.id)),
        )

    async def add_dependency(self, principal: Principal, ref: str, blocker_ref: str) -> Dependencies:
        """``blocker_ref`` blocks ``ref``; a dependency that would close a cycle is refused (R25.1)."""
        org_id = principal.org_id
        blocked = await self.resolve_item(org_id, ref)
        await self._item_role(principal, blocked, ProjectRole.CONTRIBUTOR, Scope.WORK, writable=True)
        blocker = await self.resolve_item(org_id, blocker_ref)
        await self._item_role(principal, blocker, ProjectRole.VIEWER, Scope.READ)
        await self._d.graph.lock(org_id)
        # blocker blocks blocked: a cycle when blocked already reaches blocker along blocker edges.
        if blocker.id == blocked.id or await self._d.graph.reaches(org_id, blocked.id, blocker.id):
            raise Conflict(
                ProblemType.DEPENDENCY_CYCLE,
                "The dependency would close a cycle.",
                extensions={"blocker": blocker.human_id, "blocked": blocked.human_id},
            )
        if await self._d.graph.add(org_id, blocker.id, blocked.id, principal.member_id):
            payload = {"blocker": str(blocker.id), "blocked": str(blocked.id)}
            await self._record(principal, blocked, [DomainEvent("item.dependency_added", "item", blocked.id, payload)])
        return await self.dependencies(principal, ref)

    async def remove_dependency(self, principal: Principal, ref: str, blocker_ref: str) -> None:
        org_id = principal.org_id
        blocked = await self.resolve_item(org_id, ref)
        await self._item_role(principal, blocked, ProjectRole.CONTRIBUTOR, Scope.WORK, writable=True)
        blocker = await self.resolve_item(org_id, blocker_ref)
        await self._d.graph.lock(org_id)
        if not await self._d.graph.remove(org_id, blocker.id, blocked.id):
            raise NotFound("dependency")
        payload = {"blocker": str(blocker.id), "blocked": str(blocked.id)}
        await self._record(principal, blocked, [DomainEvent("item.dependency_removed", "item", blocked.id, payload)])

    # -- comments and watchers -----------------------------------------------------------------------------------

    async def _comment_view(self, org_id: uuid.UUID, comment: Comment, human_id: str) -> CommentView:
        found = await self._d.directory.members(org_id, [comment.author_member_id, *comment.mentions])
        return CommentView(comment, human_id, {m.id: Person(m.id, m.display_name, m.former) for m in found.values()})

    async def comments(
        self, principal: Principal, ref: str, *, limit: int | None, cursor: str | None, moment: AsOf | None = None
    ) -> Page[CommentView]:
        """The item's comments, oldest first; as of ``moment``, the comments then."""
        item = await self.resolve_item(principal.org_id, ref)
        await self._item_role(principal, item, ProjectRole.VIEWER, Scope.READ)
        if moment is not None:
            await self._existed(principal.org_id, item, moment)
        page = await self._d.comments.for_item(principal.org_id, item.id, PageRequest.of(limit, cursor), moment=moment)
        ids = {c.author_member_id for c in page.items} | {m for c in page.items for m in c.mentions}
        found = await self._d.directory.members(principal.org_id, ids)
        people = {m.id: Person(m.id, m.display_name, m.former) for m in found.values()}
        return Page([CommentView(c, item.human_id, people) for c in page.items], page.next_cursor)

    async def add_comment(self, principal: Principal, ref: str, text: str) -> CommentView:
        """Comments are allowed while another member holds the lock (R24.4)."""
        item = await self.resolve_item(principal.org_id, ref)
        await self._item_role(principal, item, ProjectRole.CONTRIBUTOR, Scope.WORK, writable=True)
        if principal.member_id is None:
            raise ValidationFailed("A member writes comments.", errors=[("/text", "no member")])
        body = await self._text(principal, "text", text, COMMENT_LIMIT)
        comment_id = uuid7()
        targets: list[uuid.UUID] = []
        if self._d.inbox is not None and "@" in text:
            found = await self._d.inbox.mention(
                principal,
                source_type="comment",
                source_id=comment_id,
                text=text,
                project_id=item.project_id,
                ref=_comment_ref(item, comment_id),
            )
            targets = _target_ids(found)
        comment, events = Comment.write(
            id=comment_id,
            org_id=principal.org_id,
            item_id=item.id,
            attribution=principal.attribution(),
            text=body,
            mentions=targets,
            now=await self._d.clock.now(),
        )
        await self._d.comments.add(comment)
        document = comment_document(comment, item.project_id, item.human_id)
        if document is not None:
            await self._d.search.upsert(principal.org_id, document)
        await self._record(principal, item, events)
        await self._renew(principal, item)
        await self._notify_watchers(principal, item, f"New comment on {item.human_id}")
        return await self._comment_view(principal.org_id, comment, item.human_id)

    async def _comment_and_item(
        self, principal: Principal, comment_id: uuid.UUID
    ) -> tuple[Comment, WorkItem, ProjectRole]:
        comment = await self._d.comments.get(principal.org_id, comment_id)
        if comment is None:
            raise NotFound("comment")
        items = await self._d.items.many(principal.org_id, [comment.item_id])
        item = items.get(comment.item_id)
        if item is None:
            raise NotFound("comment")
        role = await self._item_role(principal, item, ProjectRole.CONTRIBUTOR, Scope.WORK, writable=True)
        return comment, item, role

    async def edit_comment(
        self, principal: Principal, comment_id: uuid.UUID, text: str, *, based_on: int | None
    ) -> CommentView:
        comment, item, _ = await self._comment_and_item(principal, comment_id)
        body = await self._text(principal, "text", text, COMMENT_LIMIT)
        targets: list[uuid.UUID] = []
        if self._d.inbox is not None and "@" in text:
            found = await self._d.inbox.mention(
                principal,
                source_type="comment",
                source_id=comment.id,
                text=text,
                project_id=item.project_id,
                ref=_comment_ref(item, comment.id),
            )
            targets = _target_ids(found)
        stored = comment.version
        events = comment.edit(
            body,
            editor_member_id=principal.member_id,
            mentions=targets,
            based_on=based_on,
            now=await self._d.clock.now(),
        )
        await self._d.comments.save(comment, based_on=stored)
        document = comment_document(comment, item.project_id, item.human_id)
        if document is not None:
            await self._d.search.upsert(principal.org_id, document)
        await self._record(principal, item, events)
        return await self._comment_view(principal.org_id, comment, item.human_id)

    async def delete_comment(self, principal: Principal, comment_id: uuid.UUID) -> None:
        comment, item, role = await self._comment_and_item(principal, comment_id)
        stored = comment.version
        events = comment.delete(
            by_member_id=principal.member_id,
            maintainer=role.at_least(ProjectRole.MAINTAINER),
            now=await self._d.clock.now(),
        )
        await self._d.comments.save(comment, based_on=stored)
        await self._d.search.remove(principal.org_id, DocumentKind.COMMENT, comment.id)
        await self._record(principal, item, events)

    async def watch(self, principal: Principal, ref: str, *, watching: bool) -> None:
        """Watching makes the caller informed of the item (ADR 0044 decision 3), through the one rule."""
        item = await self.resolve_item(principal.org_id, ref)
        await self._item_role(principal, item, ProjectRole.VIEWER, Scope.WORK)
        if principal.member_id is None:
            raise ValidationFailed("A member watches items.", errors=[("/member", "no member")])
        me = (AssigneeSpec(member_id=principal.member_id),)
        roles = RoleChange(informed_add=me if watching else (), informed_remove=() if watching else me, via=Via.WATCH)
        await self._d.assignments.decide(principal, item, roles)
        change = self._d.watches.add if watching else self._d.watches.remove
        if await change(principal.org_id, item.id, principal.member_id):
            event = DomainEvent(
                "watch.added" if watching else "watch.removed", "item", item.id, {"member": str(principal.member_id)}
            )
            await self._record(principal, item, [event])

    # -- labels --------------------------------------------------------------------------------------------------

    async def labels(
        self, principal: Principal, *, limit: int | None, cursor: str | None, moment: AsOf | None = None
    ) -> Page[Label]:
        """The organization's labels; as of ``moment``, the labels then."""
        require_scope(principal, Scope.READ)
        return await self._d.labels.list(principal.org_id, PageRequest.of(limit, cursor), moment=moment)

    async def create_label(self, principal: Principal, *, name: str, color: str | None) -> Label:
        require_scope(principal, Scope.WORK)
        roles = await self._d.portfolio.roles(principal)
        if not any(role.at_least(ProjectRole.CONTRIBUTOR) for role in roles.values()):
            raise Forbidden("Contributors of a project create labels.")
        label, events = Label.create(
            id=uuid7(), org_id=principal.org_id, name=name, color=color, now=await self._d.clock.now()
        )
        await self._d.labels.add(label)
        await self._d.journal.record(
            principal.org_id, ChainRef.organization(principal.org_id), events, principal.attribution()
        )
        return label

    # -- reconcile and merges ------------------------------------------------------------------------------------

    async def _merged_branches(self, org_id: uuid.UUID, project_id: uuid.UUID) -> dict[str, str]:
        """Branches reported merged in the project (``merge.reported``), newest report first, up to 500."""
        page = await self._d.journal.entries(
            org_id, EntryQuery(project_id=project_id, type_prefixes=("merge.reported",)), PageRequest(limit=500)
        )
        merged: dict[str, str] = {}
        for entry in page.items:
            if entry.type != "merge.reported":
                continue
            branch = str(entry.payload.get("branch", ""))
            if branch and branch not in merged:
                merged[branch] = str(entry.payload.get("merge_commit", ""))
        return merged

    async def _reconcile(
        self, org_id: uuid.UUID, project_id: uuid.UUID
    ) -> tuple[list[WorkItem], list[tuple[WorkItem, str]], list[list[str]]]:
        running = list(await self._d.items.in_progress(org_id, project_id))
        locks = await self._d.locks.item_locks(org_id, [item.id for item in running])
        unlocked = [item for item in running if item.id not in locks]
        merged = await self._merged_branches(org_id, project_id)
        on_merged: list[tuple[WorkItem, str]] = []
        for branch, commit in merged.items():
            for item in await self._d.items.open_on_branch(org_id, project_id, branch):
                on_merged.append((item, commit))
        groups: dict[str, list[str]] = {}
        for row in await self._d.items.open_titles(org_id, project_id):
            groups.setdefault(_norm_title(row.title), []).append(row.human_id)
        duplicates = [sorted(ids) for ids in groups.values() if len(ids) > 1]
        return unlocked, on_merged, sorted(duplicates)

    async def reconcile_report(self, principal: Principal, project_id: uuid.UUID) -> ReconcileReport:
        await self._d.portfolio.require_project(principal, project_id, ProjectRole.VIEWER, scope=Scope.READ)
        unlocked, on_merged, duplicates = await self._reconcile(principal.org_id, project_id)
        return ReconcileReport(
            project_id,
            sorted(item.human_id for item in unlocked),
            [MergedBranchItem(item.human_id, item.linked_branch or "", commit) for item, commit in on_merged],
            duplicates,
        )

    async def apply_reconcile(
        self, principal: Principal, project_id: uuid.UUID, *, fix_locks: bool, close_merged: bool, reason: str
    ) -> ReconcileReport:
        """Items in progress without a lock go to ready; open items of merged branches become done (R24.6)."""
        await self._d.portfolio.require_project(
            principal, project_id, ProjectRole.CONTRIBUTOR, scope=Scope.WORK, writable=True
        )
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        if len(why.text.strip()) < 10:
            raise ValidationFailed(
                "Reconciling needs a reason of at least 10 characters.",
                errors=[("/reason", "at least 10 characters")],
                slug=ProblemType.REASON_REQUIRED,
            )
        unlocked, on_merged, _ = await self._reconcile(principal.org_id, project_id)
        now = await self._d.clock.now()
        if fix_locks:
            for item in unlocked:
                stored = item.version
                events = item.reconcile_missing_lock(now)
                await self._d.items.save(item, based_on=stored)
                await self._record(principal, item, [dataclasses.replace(e, texts=(why,)) for e in events])
        if close_merged:
            for item, commit in on_merged:
                stored = item.version
                missing = await self._missing_for_done(item)
                outcome = item.close_by_merge(
                    merge_commit=commit, evidence=(), now=now, reconcile=True, missing=missing
                )
                await self._apply_lock(principal, item, outcome, release_reason="item_closed")
                if item.version != stored:
                    await self._d.items.save(item, based_on=stored)
                await self._record(principal, item, [dataclasses.replace(e, texts=(why,)) for e in outcome.events])
                await self._tell_merge_kept_open(item, commit, missing)
        return await self.reconcile_report(principal, project_id)

    async def _missing_for_done(self, item: WorkItem) -> Sequence[str]:
        """Each check and approval the item's template still requires before it is done (R41.4); none without a
        template or the single-step procedure that reads them."""
        if self._d.done is None or item.template_ref is None:
            return ()
        return await self._d.done.missing_for_done(
            item.org_id,
            item.id,
            project_id=item.project_id,
            template_ref=item.template_ref,
            requester=item.created_by_member_id,
        )

    async def _tell_merge_kept_open(self, item: WorkItem, merge_commit: str, missing: Sequence[str]) -> None:
        """A merge left the item open because its template still requires ``missing``: its responsible and its
        accountable are told what it still needs and which merge it was (D985)."""
        people = [m for m in (item.assignee_member_id, item.accountable_member_id) if m is not None]
        if not missing or not people or self._d.inbox is None:
            return
        await self._d.inbox.notify(
            item.org_id,
            member_ids=list(dict.fromkeys(people)),
            kind="notice",
            ref_type="item",
            ref_id=item.human_id,
            summary=f"{item.human_id} stays open after the merge of {merge_commit[:12]}: it still needs "
            f"{', '.join(missing)}.",
            project_id=item.project_id,
        )

    async def report_merge(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        branch: str,
        into: str,
        merge_commit: str,
        pull_request: str | None,
        reason: str | None,
    ) -> MergeResult:
        """A merged branch closes its open items with the merge as evidence (R24.7)."""
        await self._d.portfolio.require_project(principal, project_id, ProjectRole.CONTRIBUTOR, scope=Scope.WORK)
        org_id = principal.org_id
        items = list(await self._d.items.open_on_branch(org_id, project_id, branch))
        results: list[uuid.UUID] = []
        if self._d.merges is not None:
            results = list(
                await self._d.merges.record_merge(
                    principal,
                    project_id=project_id,
                    branch=branch,
                    merge_commit=merge_commit,
                    pull_request=pull_request,
                    item_ids=[item.id for item in items],
                )
            )
        now = await self._d.clock.now()
        closed: list[WorkItem] = []
        for item in items:
            stored = item.version
            missing = await self._missing_for_done(item)
            outcome = item.close_by_merge(
                merge_commit=merge_commit, evidence=results, now=now, pull_request=pull_request, missing=missing
            )
            await self._apply_lock(principal, item, outcome, release_reason="item_closed")
            if item.version != stored:
                await self._d.items.save(item, based_on=stored)
                closed.append(item)
            await self._record(principal, item, outcome.events)
            await self._tell_merge_kept_open(item, merge_commit, missing)
        items = closed
        why = await self._reason(principal, reason)
        payload = {
            "branch": branch,
            "merge_commit": merge_commit,
            "pull_request": pull_request,
            "items_closed": [str(item.id) for item in items],
            "into": into,
        }
        event = DomainEvent("merge.reported", "project", project_id, payload, (why,) if why else ())
        await self._d.journal.record(
            org_id, ChainRef.project(project_id), [event], principal.attribution(), project_id=project_id
        )
        return MergeResult([item.human_id for item in items], results)

    # -- the reactions to a lock that ended or moved ---------------------------------------------------------------

    async def on_item_lock_changed(self, fact: ItemLockChanged) -> None:
        """Coordination ended or moved an item's lock (ADR 0051 decision 5, D329): kept until the unit's end, where
        the item is journaled with ``item.lock_changed`` unless another entry of it in the unit holds that lock."""
        if self._d.lock_changes is None:
            raise RuntimeError("work was built without the unit's lock changes")
        changes = self._d.lock_changes.begin(self._journal_lock_changes)
        changes.ended.setdefault(fact.item_id, []).append(fact)

    async def _journal_lock_changes(self, changes: LockChanges) -> None:
        """At the unit's end, before its journal position: each item whose lock ended or moved, and whose latest
        entry in the unit (an expiry's return to ready, a release, a handoff's assignment) does not already hold the
        lock it holds now, gets one ``item.lock_changed`` per change, attributed as the claim's end was. The item's
        version does not move: its lock is coordination's, not a field of its row. The unit's items and their locks
        are read in one call each, however many locks it moved (a member's removal moves them all)."""
        if not changes.ended:
            return
        org_id = next(iter(changes.ended.values()))[0].org_id
        ids = list(changes.ended)
        items = await self._d.items.many(org_id, ids)
        locks = await self._d.locks.item_locks(org_id, ids)
        for item_id, facts in changes.ended.items():
            item = items.get(item_id)
            if item is None:
                continue
            held = locks[item_id].claim_id if item_id in locks else None
            if item_id in changes.journaled and changes.journaled[item_id] == held:
                continue
            for fact in facts:
                payload: dict[str, Any] = {"cause": fact.cause, "claim": str(fact.claim_id)}
                if fact.successor_claim_id is not None:
                    payload["successor"] = str(fact.successor_claim_id)
                if fact.holder_member_id is not None:
                    payload["lock_holder"] = str(fact.holder_member_id)
                event = DomainEvent("item.lock_changed", "item", item.id, payload)
                attribution = fact.attribution or Attribution.system(org_id)
                await self._record(None, item, [event], attribution=attribution, locks=locks)

    async def on_item_lock_expired(self, fact: ItemLockExpired) -> None:
        """Coordination expired a lock: an in-progress item returns to ready (R24.3), journaled by baton."""
        items = await self._d.items.many(fact.org_id, [fact.item_id])
        item = items.get(fact.item_id)
        if item is None:
            return
        stored = item.version
        events = item.lock_expired(holder=fact.holder_member_id, now=await self._d.clock.now())
        if not events:
            return
        await self._d.items.save(item, based_on=stored)
        await self._record(None, item, events, attribution=Attribution.system(fact.org_id))

    async def on_team_assignment_taken(self, fact: TeamAssignmentTaken) -> None:
        """A member took a team assignment in the inbox (R37.1): the item becomes theirs, or their agent's when an
        agent took it for itself (D151), through the one rule; a refusal undoes the take. Only the team's leads and
        members take its work: a team viewer gets 403 even with a role of their own in the project (ADR 0048)."""
        if fact.ref_type != "item":
            return
        item = await self._d.items.get_by_human_id(fact.org_id, fact.ref_id)
        if item is None or item.assignee_team_id is None:
            return
        taker = (
            AssigneeSpec(agent_id=fact.agent_id)
            if fact.agent_id is not None
            else AssigneeSpec(member_id=fact.member_id)
        )
        if fact.principal is None:
            raise ValidationFailed("A team take names who took it.", errors=[("/inbox", "no taker")])
        role = await self._item_role(fact.principal, item, ProjectRole.CONTRIBUTOR, Scope.INBOX)
        if fact.member_id not in await self._d.directory.team_members(fact.org_id, item.assignee_team_id, working=True):
            raise Forbidden("Only the team's leads and members take the team's work.")
        assignment = await self._d.assignments.decide(
            fact.principal, item, RoleChange(responsible=taker, via=Via.TEAM_TAKE)
        )
        await self._apply_assignment(fact.principal, item, role, assignment, based_on=None)

    async def on_handoff_accepted(self, fact: HandoffAccepted) -> None:
        """An accepted handoff gives its carried items to the receiver (R35.6), in the accept transaction, through
        the assignment rule as a handoff: the receiver (or their agent accepting for them) becomes responsible and
        nothing else changes, the lock goes with the work, and a receiver who may not work in the project refuses
        the whole acceptance (422). An item someone reassigned meanwhile (to anyone but the sender) stays as it is.
        Only baton's own handover (``by_baton``) names no caller; any other fact without one is refused."""
        if fact.principal is None and not fact.by_baton:
            raise ValueError("An accepted handoff names the call that accepted it, unless baton handed the work over.")
        found = await self._d.items.many(fact.org_id, fact.item_ids)
        actor = await self._d.assignments.receiver(fact.org_id, fact.to_member_id, principal=fact.principal)
        change = RoleChange(responsible=AssigneeSpec(member_id=fact.to_member_id), via=Via.HANDOFF)
        now = await self._d.clock.now()
        for item_id in fact.item_ids:
            item = found.get(item_id)
            if item is None or item.assignee_member_id not in (None, fact.from_member_id):
                continue
            assignment = await self._d.assignments.decide_as(fact.org_id, actor, item, change)
            stored = item.version
            outcome = item.assign(assignment, based_on=stored, now=now, handoff=fact.handoff_id)
            if not outcome.events:
                continue
            await self._d.items.save(item, based_on=stored)
            await self._record(None, item, outcome.events, attribution=fact.attribution)
            await self._tell_assignment(None, item, assignment, actor=fact.to_member_id)

    # -- search --------------------------------------------------------------------------------------------------

    async def search(
        self,
        principal: Principal,
        query: str,
        *,
        kinds: Collection[str] | None,
        project_id: uuid.UUID | None,
        limit: int | None,
        cursor: str | None,
    ) -> Page[SearchHit]:
        """What the reader may see, ranked (R25.7, D32); pages walk the first 100 matches."""
        roles = await self._d.portfolio.roles(principal)
        initiatives = await self._d.portfolio.initiatives(principal)
        request = PageRequest.of(limit, cursor)
        projects = frozenset(roles)
        if project_id is not None:
            if project_id not in roles:
                raise NotFound("project")
            projects = frozenset({project_id})
        chosen = [parse_enum(DocumentKind, kind, "/kinds") for kind in kinds] if kinds else list(DocumentKind)
        offset = int(request.after.sort_key or 0) if request.after is not None else 0
        if offset >= SEARCH_WINDOW:
            return Page([], None)
        hits = await self._d.search.search(
            principal.org_id, query, project_ids=projects, kinds=chosen, limit=request.limit + 1, offset=offset
        )
        visible = [
            hit
            for hit in hits
            if (hit.project_id in projects)
            or (hit.project_id is None and project_id is None and hit.initiative_id in initiatives)
        ]
        kept = await self._with_items(principal.org_id, visible[: request.limit])
        if len(visible) > request.limit and offset + request.limit < SEARCH_WINDOW:
            return Page(kept, Cursor((offset + request.limit,), kept[-1].record_id).encode())
        return Page(kept, None)

    async def _with_items(self, org_id: uuid.UUID, hits: Sequence[SearchHit]) -> list[SearchHit]:
        """Each comment hit with its item's id, so its ref opens the item at the comment (AC-149): one read for the
        comments' items and one for the items."""
        comments = [hit.record_id for hit in hits if hit.kind is DocumentKind.COMMENT]
        if not comments:
            return list(hits)
        item_of = await self._d.comments.items_of(org_id, comments)
        found = await self._d.items.many(org_id, set(item_of.values()))
        named = {comment: found[item].human_id for comment, item in item_of.items() if item in found}
        return [
            dataclasses.replace(hit, item=named.get(hit.record_id)) if hit.kind is DocumentKind.COMMENT else hit
            for hit in hits
        ]


ITEM_UNIT = "item:"


def item_unit(item: WorkItem) -> str:
    """The unit a take request names: ``item:<id>``."""
    return f"{ITEM_UNIT}{item.human_id}"


_ASSIGNMENTS = frozenset({"item.assigned", "item.delegated"})


def _holder_of(payload: Mapping[str, Any], side: str) -> Holder | None:
    """The responsible an assignment entry names on one side (``to``, ``from``): its agent with the agent's person,
    its team or its person, as ``item.assigned`` records them; None when nobody was."""
    member, team, agent = (_member_id(payload.get(f"{side}_{kind}")) for kind in ("member", "team", "agent"))
    if agent is not None:
        return Holder.agent(agent, person=member)
    if team is not None:
        return Holder.team(team)
    return Holder.person(member) if member is not None else None


def _first_spec(agent: uuid.UUID | None, team: uuid.UUID | None, member: uuid.UUID | None) -> AssigneeSpec | None:
    """The deprecated assignee fields of a new item as one responsible: an agent, else a team, else a member."""
    if agent is not None:
        return AssigneeSpec(agent_id=agent, pointer="/assignee_agent")
    if team is not None:
        return AssigneeSpec(team_id=team, pointer="/assignee_team")
    if member is not None:
        return AssigneeSpec(member_id=member, pointer="/assignee_member")
    return None


def _distributed(head: str, got: Sequence[str], lost: Sequence[str]) -> str:
    """``<plan> distributed by <name>, you got A, B; you lost C``, listing in each part the units that fit in the
    inbox's summary and then how many more (R55.5); the reason goes beside it (D258)."""
    parts = [(label, refs) for label, refs in (("you got", got), ("you lost", lost)) if refs]
    fixed = len(head) + len(", ") + len("; ") * (len(parts) - 1) + sum(len(label) + 1 for label, _ in parts)
    room = (_SUMMARY_LIMIT - fixed) // len(parts)
    return f"{head}, " + "; ".join(f"{label} {_listed(refs, room)}" for label, refs in parts)


def _listed(refs: Sequence[str], room: int) -> str:
    """As many of ``refs`` as fit in ``room`` characters, then how many more."""
    for count in range(len(refs), 0, -1):
        more = len(refs) - count
        text = ", ".join(refs[:count]) + (f" and {more} more" if more else "")
        if len(text) <= room:
            return text
    return f"{len(refs)} units"


def _person(holder: Holder) -> uuid.UUID | None:
    """The person to tell about a role: a person, or an agent's person; a team hears through its fan-out."""
    return holder.member_id if holder.kind is not HolderKind.TEAM else None


@dataclass(frozen=True, slots=True)
class TakeOutcome:
    """``takeItem``'s answer: the item, and the take request when one opened (with its decider)."""

    view: ItemView
    request: TakeRequest | None
    decider: uuid.UUID | None
    warnings: tuple[Any, ...] = ()

    @property
    def taken(self) -> bool:
        return self.request is None


async def seen_plans(portfolio: PortfolioApi, principal: Principal, plans: Collection[Plan]) -> frozenset[uuid.UUID]:
    """The ids of the plans the caller may see (R1.5): a plan of a project it sees, or of an initiative it may read.
    Anything that names a plan the caller did not look up itself (a board lane, an item's plan) names only these."""
    if not plans:
        return frozenset()
    visible = await portfolio.visible_projects(principal)
    readable = await portfolio.initiatives(principal) if any(p.project_id is None for p in plans) else {}
    return frozenset(
        plan.id
        for plan in plans
        if (plan.project_id in visible if plan.project_id is not None else plan.initiative_id in readable)
    )


def require_scope(principal: Principal, scope: Scope) -> None:
    if not principal.has_scope(scope):
        raise Forbidden(
            f"The token lacks the {scope.value} scope this operation needs.",
            slug=ProblemType.INSUFFICIENT_SCOPE,
            extensions={"scope": scope.value},
        )


def _comment_ref(item: WorkItem, comment_id: uuid.UUID) -> str:
    """Where a comment's mention points: the item, then ``#`` and the comment (ADR 0055), so a link opens the comment
    and each comment gives its own mention."""
    return f"item:{item.human_id}#{encode('cmt', comment_id)}"


def _target_ids(found: Sequence[MentionTarget]) -> list[uuid.UUID]:
    """The member or team id of each resolved mention."""
    ids: list[uuid.UUID] = []
    for target in found:
        target_id = target.member_id or target.team_id
        if target_id is not None:
            ids.append(target_id)
    return ids
