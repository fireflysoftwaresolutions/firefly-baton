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
from baton_protocol.ids import InvalidTypeIdError, decode, is_typeid
from baton_protocol.problems import ProblemType
from baton_server.coordination.domain.events import ItemLockExpired
from baton_server.handoffs.domain.events import HandoffAccepted
from baton_server.inbox.domain.events import TeamAssignmentTaken
from baton_server.journal.application.api import EntryQuery, Journal
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.registry.application.api import RegistryApi
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, DomainEvent, TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope
from baton_server.work.application.ports import (
    CommentRepository,
    DependencyGraph,
    Directory,
    Inbox,
    ItemLock,
    ItemLocks,
    ItemQuery,
    ItemSort,
    LabelRepository,
    MentionTarget,
    MergeEvidence,
    SearchHit,
    SearchIndex,
    Sessions,
    SpentTime,
    WatchRepository,
    WorkItemRepository,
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
from baton_server.work.domain.search import DocumentKind, comment_document, item_document
from baton_server.work.domain.values import UNSET, Unset, parse_enum

REASON_LIMIT = 2_000
SEARCH_WINDOW = 100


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
    inbox: Inbox | None = None
    merges: MergeEvidence | None = None
    spent: SpentTime | None = None
    sessions: Sessions | None = None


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
    ) -> None:
        if not events:
            return
        who = attribution or (principal.attribution() if principal else Attribution.system(item.org_id))
        await self._d.journal.record(
            item.org_id, self._chain(item), events, who.with_context(item_id=item.id), project_id=item.project_id
        )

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
            principal, initiative_id, write=needed is not ProjectRole.VIEWER
        )
        return ProjectRole.CONTRIBUTOR if access.member else ProjectRole.VIEWER

    async def _item_role(
        self, principal: Principal, item: WorkItem, needed: ProjectRole, scope: Scope, writable: bool = False
    ) -> ProjectRole:
        return await self._role(
            principal,
            project_id=item.project_id,
            initiative_id=item.initiative_id,
            needed=needed,
            scope=scope,
            writable=writable,
        )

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

    async def _check_people(
        self, org_id: uuid.UUID, member: uuid.UUID | Unset | None, team: uuid.UUID | Unset | None
    ) -> None:
        if isinstance(member, uuid.UUID) and member not in await self._d.directory.members(org_id, [member]):
            raise ValidationFailed("No such member.", errors=[("/assignee_member", "unknown member")])
        if isinstance(team, uuid.UUID) and team not in await self._d.directory.team_names(org_id, [team]):
            raise ValidationFailed("No such team.", errors=[("/assignee_team", "unknown team")])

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
        if self._d.inbox is None:
            return
        watchers = await self._d.watches.watchers(item.org_id, item.id)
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
            members = await self._d.directory.team_members(item.org_id, item.assignee_team_id)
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

    async def _mention(self, principal: Principal, item: WorkItem, texts: Sequence[str]) -> None:
        body = "\n".join(text for text in texts if text)
        if self._d.inbox is not None and "@" in body:
            await self._d.inbox.mention(
                principal,
                source_type="item",
                source_id=item.id,
                text=body,
                project_id=item.project_id,
                ref=f"item:{item.human_id}",
            )

    # -- views ---------------------------------------------------------------------------------------------------

    async def views(
        self, principal: Principal, items: Sequence[WorkItem], roles: dict[uuid.UUID, ProjectRole]
    ) -> list[ItemView]:
        """Resolve locks, people, labels, children, blockers, watching and spent time for a page in one pass."""
        if not items:
            return []
        org_id = principal.org_id
        ids = [item.id for item in items]
        locks = await self._d.locks.item_locks(org_id, ids)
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
                )
            )
        return views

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
        await self._check_people(org_id, command.assignee_member_id, command.assignee_team_id)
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
            assignee_member_id=command.assignee_member_id,
            assignee_team_id=command.assignee_team_id,
            assignee_agent_id=command.assignee_agent_id,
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
        )
        await self._d.items.add(item)
        await self._index(item)
        await self._record(principal, item, events)
        await self._notify_assignment(principal, item)
        await self._mention(principal, item, [t.text for t in item.description.values()])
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
        Runs in the importer's batch unit; the principal carries trust ``imported``. devkit's item lock is history
        only: no lock is taken."""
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
        reasons = [await self._reason(principal, change.why) for change in history]
        existing = await self._d.items.get_by_human_id(org_id, human_id)
        if existing is None:
            text = await self._text(principal, section, body, SECTION_LIMIT) if body else None
            item, events = WorkItem.create(
                id=uuid7(),
                org_id=org_id,
                human_id=human_id,
                type=item_type,
                project_id=project_id,
                initiative_id=initiative_id,
                title=title,
                actor=Actor(original_member or principal.member_id, role),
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
                text = await self._text(principal, section, body, SECTION_LIMIT)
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

    async def item(self, principal: Principal, ref: str) -> ItemView:
        item = await self.resolve_item(principal.org_id, ref)
        role = await self._item_role(principal, item, ProjectRole.VIEWER, Scope.READ)
        return await self._view(principal, item, role)

    async def list_items(
        self, principal: Principal, filters: ItemFilters, *, limit: int | None, cursor: str | None
    ) -> ItemPage:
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
        query = ItemQuery(
            visible_projects=frozenset(roles),
            visible_initiatives=frozenset(initiatives),
            project_id=filters.project_id,
            initiative_id=filters.initiative_id,
            state=parse_enum(ItemState, filters.state, "/state") if filters.state else None,
            open=filters.open,
            bucket=parse_enum(Bucket, filters.bucket, "/bucket") if filters.bucket else None,
            assignee_member_id=filters.assignee_member_id,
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
        page = await self._d.items.list(principal.org_id, query, PageRequest.of(limit, cursor))
        total = (
            await self._d.items.count_matching(principal.org_id, query) if filters.template or filters.type else None
        )
        scope_roles: dict[uuid.UUID, ProjectRole] = dict(roles)
        scope_roles.update(
            {iid: ProjectRole.CONTRIBUTOR if a.member else ProjectRole.VIEWER for iid, a in initiatives.items()}
        )
        return ItemPage(await self.views(principal, page.items, scope_roles), page.next_cursor, total)

    async def children(
        self, principal: Principal, ref: str, *, limit: int | None, cursor: str | None
    ) -> Page[ItemView]:
        parent = await self.resolve_item(principal.org_id, ref)
        role = await self._item_role(principal, parent, ProjectRole.VIEWER, Scope.READ)
        page = await self._d.items.children(principal.org_id, parent.id, PageRequest.of(limit, cursor))
        roles = await self._d.portfolio.roles(principal)
        roles.update({scope: role for scope in (parent.project_id, parent.initiative_id) if scope})
        return Page(await self.views(principal, page.items, roles), page.next_cursor)

    async def update_item(
        self, principal: Principal, ref: str, update: ItemUpdate, *, based_on: int | None, reason: str | None
    ) -> ItemView:
        item = await self.resolve_item(principal.org_id, ref)
        role = await self._item_role(principal, item, ProjectRole.CONTRIBUTOR, Scope.WORK, writable=True)
        org_id = principal.org_id
        await self._check_people(org_id, update.assignee_member_id, update.assignee_team_id)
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
            assignee_member_id=update.assignee_member_id,
            assignee_team_id=update.assignee_team_id,
            assignee_agent_id=update.assignee_agent_id,
            due_date=update.due_date,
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
        )
        await self._d.items.save(item, based_on=stored)
        if item.depth != old_depth:
            await self._d.items.shift_depths(org_id, item.id, item.depth - old_depth)
        await self._index(item)
        await self._record(principal, item, events)
        if any(event.type == "item.assigned" for event in events):
            await self._notify_assignment(principal, item)
        if not isinstance(update.description, Unset):
            await self._mention(principal, item, list(update.description.values()))
        await self._notify_watchers(principal, item, f"{item.human_id} changed")
        return await self._view(principal, item, role)

    async def transition_item(self, principal: Principal, ref: str, command: TransitionInput) -> ItemView:
        item = await self.resolve_item(principal.org_id, ref)
        role = await self._item_role(principal, item, ProjectRole.CONTRIBUTOR, Scope.WORK, writable=True)
        event = parse_enum(ItemEvent, command.event, "/event")
        lock = await self._lock_of(item)
        branch = command.branch
        if event is ItemEvent.START:
            if item.project_id is None:
                raise ValidationFailed(
                    "Starting takes the item's lock in its project; link the item to a project first.",
                    errors=[("/event", "no project")],
                )
            if branch is None and command.session_id is not None and self._d.sessions is not None:
                branch = await self._d.sessions.session_branch(principal, command.session_id)
        open_children: list[str] = []
        if event is ItemEvent.DONE:
            open_children = list(await self._d.items.open_children(principal.org_id, item.id))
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
        )
        await self._apply_lock(
            principal, item, outcome, release_reason="item_closed" if not item.state.open else "released"
        )
        await self._d.items.save(item, based_on=stored)
        await self._record(principal, item, outcome.events)
        await self._notify_watchers(principal, item, f"{item.human_id} is {item.state.value.replace('_', ' ')}")
        return await self._view(principal, item, role)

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
        self, principal: Principal, ref: str, *, to_member_id: uuid.UUID, reason: str, based_on: int | None
    ) -> ItemView:
        item = await self.resolve_item(principal.org_id, ref)
        role = await self._item_role(principal, item, ProjectRole.CONTRIBUTOR, Scope.WORK, writable=True)
        await self._check_people(principal.org_id, to_member_id, UNSET)
        if item.project_id is not None:
            teammate = Principal(
                org_id=principal.org_id,
                kind=principal.kind,
                scopes=frozenset({Scope.READ}),
                trust=principal.trust,
                surface=principal.surface,
                member_id=to_member_id,
            )
            if (await self._d.portfolio.roles(teammate)).get(item.project_id) is None:
                raise ValidationFailed(
                    "The teammate cannot see the project.", errors=[("/to", "cannot see the project")]
                )
        lock = await self._lock_of(item)
        stored = item.version
        outcome = item.delegate(
            to_member_id=to_member_id,
            actor=Actor(principal.member_id, role),
            lock_holder=lock.holder_member_id if lock else None,
            reason=await self._text(principal, "reason", reason, REASON_LIMIT),
            based_on=based_on if based_on is not None else item.version,
            now=await self._d.clock.now(),
        )
        await self._apply_lock(principal, item, outcome, release_reason="released")
        await self._d.items.save(item, based_on=stored)
        await self._record(principal, item, outcome.events)
        if self._d.inbox is not None:
            await self._d.inbox.notify(
                principal.org_id,
                member_ids=[to_member_id],
                kind="delegated_item",
                ref_type="item",
                ref_id=item.human_id,
                summary=f"{item.human_id} delegated to you",
                project_id=item.project_id,
            )
        return await self._view(principal, item, role)

    async def changelog(
        self, principal: Principal, ref: str, *, limit: int | None, cursor: str | None
    ) -> Page[ChangelogLine]:
        """The item's journal entries, newest first, with each entry's reason text (R23.2)."""
        item = await self.resolve_item(principal.org_id, ref)
        await self._item_role(principal, item, ProjectRole.VIEWER, Scope.READ)
        page = await self._d.journal.entries(
            principal.org_id, EntryQuery(subject_type="item", subject_id=str(item.id)), PageRequest.of(limit, cursor)
        )
        reason_ids = [text_id for entry in page.items for name, text_id, _ in entry.text_refs if name == "reason"]
        texts = await self._d.journal.texts(principal.org_id, reason_ids) if reason_ids else {}
        lines: list[ChangelogLine] = []
        for entry in page.items:
            reason_id = next((text_id for name, text_id, _ in entry.text_refs if name == "reason"), None)
            text = texts.get(reason_id) if reason_id else None
            payload = dict(entry.payload)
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
                )
            )
        return Page(lines, page.next_cursor)

    # -- dependencies --------------------------------------------------------------------------------------------

    async def dependencies(self, principal: Principal, ref: str) -> Dependencies:
        item = await self.resolve_item(principal.org_id, ref)
        await self._item_role(principal, item, ProjectRole.VIEWER, Scope.READ)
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
        self, principal: Principal, ref: str, *, limit: int | None, cursor: str | None
    ) -> Page[CommentView]:
        item = await self.resolve_item(principal.org_id, ref)
        await self._item_role(principal, item, ProjectRole.VIEWER, Scope.READ)
        page = await self._d.comments.for_item(principal.org_id, item.id, PageRequest.of(limit, cursor))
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
                ref=f"item:{item.human_id}",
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
        role = await self._item_role(principal, item, ProjectRole.VIEWER, Scope.WORK, writable=True)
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
                ref=f"item:{item.human_id}",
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
        item = await self.resolve_item(principal.org_id, ref)
        await self._item_role(principal, item, ProjectRole.VIEWER, Scope.WORK)
        if principal.member_id is None:
            raise ValidationFailed("A member watches items.", errors=[("/member", "no member")])
        change = self._d.watches.add if watching else self._d.watches.remove
        if await change(principal.org_id, item.id, principal.member_id):
            event = DomainEvent(
                "watch.added" if watching else "watch.removed", "item", item.id, {"member": str(principal.member_id)}
            )
            await self._record(principal, item, [event])

    # -- labels --------------------------------------------------------------------------------------------------

    async def labels(self, principal: Principal, *, limit: int | None, cursor: str | None) -> Page[Label]:
        require_scope(principal, Scope.READ)
        return await self._d.labels.list(principal.org_id, PageRequest.of(limit, cursor))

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
                outcome = item.close_by_merge(merge_commit=commit, evidence=(), now=now, reconcile=True)
                await self._apply_lock(principal, item, outcome, release_reason="item_closed")
                await self._d.items.save(item, based_on=stored)
                await self._record(principal, item, [dataclasses.replace(e, texts=(why,)) for e in outcome.events])
        return await self.reconcile_report(principal, project_id)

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
        for item in items:
            stored = item.version
            outcome = item.close_by_merge(merge_commit=merge_commit, evidence=results, now=now)
            await self._apply_lock(principal, item, outcome, release_reason="item_closed")
            await self._d.items.save(item, based_on=stored)
            await self._record(principal, item, outcome.events)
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

    # -- the reaction to an expired lock -------------------------------------------------------------------------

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
        """A member took a team assignment in the inbox (R37.1): the item becomes theirs."""
        if fact.ref_type != "item":
            return
        item = await self._d.items.get_by_human_id(fact.org_id, fact.ref_id)
        if item is None or item.assignee_team_id is None:
            return
        stored = item.version
        events = item.change(
            ItemChanges(assignee_member_id=fact.member_id, assignee_team_id=None),
            actor=Actor.system(),
            lock_holder=None,
            based_on=stored,
            now=await self._d.clock.now(),
        )
        await self._d.items.save(item, based_on=stored)
        await self._record(None, item, events, attribution=fact.attribution)

    async def on_handoff_accepted(self, fact: HandoffAccepted) -> None:
        """An accepted handoff gives its carried items to the receiver (R35.6), in the accept transaction; an item
        someone reassigned meanwhile (to anyone but the sender) stays as it is."""
        found = await self._d.items.many(fact.org_id, fact.item_ids)
        now = await self._d.clock.now()
        for item_id in fact.item_ids:
            item = found.get(item_id)
            if item is None or item.assignee_member_id not in (None, fact.from_member_id):
                continue
            if item.assignee_member_id == fact.to_member_id:
                continue
            stored = item.version
            events = item.change(
                ItemChanges(assignee_member_id=fact.to_member_id, assignee_team_id=None),
                actor=Actor.system(),
                lock_holder=None,
                based_on=stored,
                now=now,
            )
            await self._d.items.save(item, based_on=stored)
            await self._record(None, item, events, attribution=fact.attribution)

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
        if len(visible) > request.limit and offset + request.limit < SEARCH_WINDOW:
            kept = visible[: request.limit]
            return Page(kept, Cursor((offset + request.limit,), kept[-1].record_id).encode())
        return Page(visible[: request.limit], None)


def require_scope(principal: Principal, scope: Scope) -> None:
    if not principal.has_scope(scope):
        raise Forbidden(
            f"The token lacks the {scope.value} scope this operation needs.",
            slug=ProblemType.INSUFFICIENT_SCOPE,
            extensions={"scope": scope.value},
        )


def _target_ids(found: Sequence[MentionTarget]) -> list[uuid.UUID]:
    """The member or team id of each resolved mention."""
    ids: list[uuid.UUID] = []
    for target in found:
        target_id = target.member_id or target.team_id
        if target_id is not None:
            ids.append(target_id)
    return ids
