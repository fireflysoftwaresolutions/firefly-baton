"""Work items (R23, R24.1 to R24.5, R25.1, R25.2) and their state machine (requirements, "Work item").

An item is versioned: every change names the version it was based on and bumps it (R23.2, R23.4). Changes of scope
(title, description, done-when wording, bucket, initiative, defer, block, request changes, cancel, reopen) need a
reason of at least 10 characters (R23.3). Done needs every criterion checked or a reason naming the unchecked ones
(R23.5); a parent with open children is done only when the reason names them (R25.2). The lock itself is a
member-bound claim in the coordination context; a transition says whether to take or release it.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, ClassVar, Final
from urllib.parse import urlsplit

from pyfly.domain import AggregateRoot, ValueObject

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.assignment import Assignment, Holder, Via
from baton_server.shared.kernel.errors import Conflict, Forbidden, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent, TextField
from baton_server.shared.kernel.principal import ProjectRole
from baton_server.shared.kernel.versions import require_version
from baton_server.work.domain.values import UNSET, Unset, bounded_text, parse_enum, require_reason

MAX_DEPTH: Final = 4  # five levels: depth 0 to 4
MAX_CRITERIA: Final = 50
CRITERION_LIMIT: Final = 1_000
SECTION_LIMIT: Final = 20_000


_TYPE_KEY: Final = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
_CAPABILITY: Final = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def valid_capability(value: str | None, pointer: str = "/capability") -> str | None:
    """A capability the unit names for its agents (R46.2): the agents' vocabulary, 1 to 40 lowercase letters, digits
    and ``_``, starting with a letter."""
    if value is not None and not _CAPABILITY.match(value):
        raise ValidationFailed(
            "A capability is 1 to 40 lowercase letters, digits and '_', starting with a letter.",
            errors=[(pointer, "not a capability")],
        )
    return value


class ItemType(str):
    """A work item type key (R41.1): a built-in type or one the organization created; the registry knows which
    exist and the template each follows. ``TASK``, ``FEATURE``, ``BUG`` and ``SPIKE`` are devkit's four."""

    __slots__ = ()
    TASK: ClassVar[ItemType]
    FEATURE: ClassVar[ItemType]
    BUG: ClassVar[ItemType]
    SPIKE: ClassVar[ItemType]

    def __new__(cls, value: str) -> ItemType:
        if not _TYPE_KEY.match(value):
            raise ValueError(f"{value!r} is not a work item type key")
        return super().__new__(cls, value)

    @property
    def value(self) -> str:
        return str(self)

    @classmethod
    def of(cls, value: str, pointer: str = "/type") -> ItemType:
        try:
            return value if isinstance(value, ItemType) else cls(value)
        except ValueError:
            raise ValidationFailed(
                "A type key is 1 to 40 lowercase letters, digits and hyphens, starting with a letter.",
                errors=[(pointer, "not a type key")],
            ) from None


ItemType.TASK = ItemType("task")
ItemType.FEATURE = ItemType("feature")
ItemType.BUG = ItemType("bug")
ItemType.SPIKE = ItemType("spike")


class ItemState(StrEnum):
    BACKLOG = "backlog"
    READY = "ready"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    IN_REVIEW = "in_review"
    DONE = "done"
    CANCELED = "canceled"

    @property
    def open(self) -> bool:
        return self not in (ItemState.DONE, ItemState.CANCELED)


class Bucket(StrEnum):
    NOW = "now"
    NEXT = "next"
    LATER = "later"


class Priority(StrEnum):
    HIGH = "high"
    NORMAL = "normal"
    LOW = "low"


class ItemEvent(StrEnum):
    REFINE = "refine"
    DEFER = "defer"
    START = "start"
    RELEASE = "release"
    BLOCK = "block"
    UNBLOCK = "unblock"
    SUBMIT = "submit"
    REQUEST_CHANGES = "request_changes"
    DONE = "done"
    CANCEL = "cancel"
    REOPEN = "reopen"


class LinkKind(StrEnum):
    BRANCH = "branch"
    PULL_REQUEST = "pull_request"
    URL = "url"
    PLAN = "plan"
    REQUIREMENT = "requirement"
    ITEM = "item"
    RESULT = "result"


class LockAction(StrEnum):
    TAKE = "take"
    RELEASE = "release"


# Description sections by type (R23.1); done-when criteria are kept apart.
SECTIONS: Final[Mapping[ItemType, tuple[str, ...]]] = {
    ItemType.TASK: ("context",),
    ItemType.FEATURE: ("why", "scope", "out_of_scope"),
    ItemType.BUG: ("symptom", "steps", "expected_actual", "environment"),
    ItemType.SPIKE: ("question", "timebox"),
}

_OPEN = (ItemState.BACKLOG, ItemState.READY, ItemState.IN_PROGRESS, ItemState.BLOCKED, ItemState.IN_REVIEW)
_FROM: Final[Mapping[ItemEvent, frozenset[ItemState]]] = {
    ItemEvent.REFINE: frozenset({ItemState.BACKLOG}),
    ItemEvent.DEFER: frozenset({ItemState.READY}),
    ItemEvent.START: frozenset({ItemState.BACKLOG, ItemState.READY}),
    ItemEvent.RELEASE: frozenset({ItemState.IN_PROGRESS}),
    ItemEvent.BLOCK: frozenset({ItemState.READY, ItemState.IN_PROGRESS, ItemState.IN_REVIEW}),
    ItemEvent.UNBLOCK: frozenset({ItemState.BLOCKED}),
    ItemEvent.SUBMIT: frozenset({ItemState.IN_PROGRESS}),
    ItemEvent.REQUEST_CHANGES: frozenset({ItemState.IN_REVIEW}),
    ItemEvent.DONE: frozenset({ItemState.IN_PROGRESS, ItemState.IN_REVIEW}),
    ItemEvent.CANCEL: frozenset(_OPEN),
    ItemEvent.REOPEN: frozenset({ItemState.DONE, ItemState.CANCELED}),
}
_TO: Final[Mapping[ItemEvent, ItemState]] = {
    ItemEvent.REFINE: ItemState.READY,
    ItemEvent.DEFER: ItemState.BACKLOG,
    ItemEvent.START: ItemState.IN_PROGRESS,
    ItemEvent.RELEASE: ItemState.READY,
    ItemEvent.BLOCK: ItemState.BLOCKED,
    ItemEvent.SUBMIT: ItemState.IN_REVIEW,
    ItemEvent.REQUEST_CHANGES: ItemState.IN_PROGRESS,
    ItemEvent.DONE: ItemState.DONE,
    ItemEvent.CANCEL: ItemState.CANCELED,
    ItemEvent.REOPEN: ItemState.READY,
}
_NEEDS_REASON: Final = frozenset(
    {ItemEvent.DEFER, ItemEvent.BLOCK, ItemEvent.REQUEST_CHANGES, ItemEvent.CANCEL, ItemEvent.REOPEN}
)


@dataclass(frozen=True, slots=True)
class Actor(ValueObject):
    """Who triggers a change: a member with a project role, or baton itself (lock expiry, merges)."""

    member_id: uuid.UUID | None
    role: ProjectRole | None
    is_system: bool = False

    @classmethod
    def system(cls) -> Actor:
        return cls(None, None, is_system=True)

    @property
    def maintainer(self) -> bool:
        return self.is_system or (self.role is not None and self.role.at_least(ProjectRole.MAINTAINER))

    @property
    def contributor(self) -> bool:
        return self.is_system or (self.role is not None and self.role.at_least(ProjectRole.CONTRIBUTOR))

    def holds(self, lock_holder: uuid.UUID | None) -> bool:
        return self.member_id is not None and self.member_id == lock_holder


@dataclass(frozen=True, slots=True)
class Criterion(ValueObject):
    text: TextField
    checked: bool = False


@dataclass(frozen=True, slots=True)
class ItemLink(ValueObject):
    kind: LinkKind
    ref: str

    @classmethod
    def of(cls, kind: str, ref: str, pointer: str) -> ItemLink:
        return cls(
            parse_enum(LinkKind, kind, f"{pointer}/kind"),
            bounded_text(ref, pointer=f"{pointer}/ref", minimum=1, maximum=600),
        )

    def wire(self) -> dict[str, str]:
        return {"kind": self.kind.value, "ref": self.ref}


@dataclass(frozen=True, slots=True)
class TransitionOutcome:
    events: list[DomainEvent]
    lock: LockAction | None = None


@dataclass(frozen=True, slots=True)
class ItemChanges:
    """The fields of ``updateItem``; ``UNSET`` keeps a field, ``None`` clears a nullable one.

    ``description`` maps section names to their new text (``None`` removes the section); ``depth`` is the new depth
    the application computed for ``parent_id`` (0 when the parent is cleared).
    """

    title: str | Unset = UNSET
    bucket: str | Unset = UNSET
    priority: str | Unset = UNSET
    assignee_member_id: uuid.UUID | Unset | None = UNSET
    assignee_team_id: uuid.UUID | Unset | None = UNSET
    assignee_agent_id: uuid.UUID | Unset | None = UNSET
    due_date: dt.date | Unset | None = UNSET
    description: Mapping[str, TextField | None] | Unset = UNSET
    criteria: Sequence[Criterion] | Unset = UNSET
    estimate_minutes: int | Unset | None = UNSET
    parent_id: uuid.UUID | Unset | None = UNSET
    depth: int = 0
    initiative_id: uuid.UUID | Unset | None = UNSET
    labels: frozenset[uuid.UUID] | Unset = UNSET
    external_refs: Sequence[str] | Unset = UNSET
    links: Sequence[ItemLink] | Unset = UNSET
    fields: Mapping[str, Any] | Unset = UNSET
    """The item's typed field values after the change, already valid against its template version."""
    milestone_id: uuid.UUID | Unset | None = UNSET
    """A milestone of the item's project, which the application checked."""
    capability: str | Unset | None = UNSET
    sections: Sequence[str] | None = None
    """The description sections the item's template declares; devkit's for its type when ``None``."""

    def touches_only_labels_and_links(self) -> bool:
        return all(
            isinstance(getattr(self, name), Unset)
            for name in (
                "title",
                "bucket",
                "priority",
                "assignee_member_id",
                "assignee_team_id",
                "assignee_agent_id",
                "due_date",
                "description",
                "criteria",
                "estimate_minutes",
                "parent_id",
                "initiative_id",
                "external_refs",
                "milestone_id",
                "capability",
            )
        )


def _uuid(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None


def validate_external_refs(refs: Sequence[str]) -> list[str]:
    if len(refs) > 20:
        raise ValidationFailed("At most 20 external references.", errors=[("/external_refs", "too many")])
    for index, ref in enumerate(refs):
        parts = urlsplit(ref)
        if parts.scheme not in ("http", "https") or not parts.netloc or len(ref) > 2048:
            raise ValidationFailed(
                "External references are http or https URLs of issues.", errors=[(f"/external_refs/{index}", "url")]
            )
    return list(dict.fromkeys(refs))


def validate_criteria(criteria: Sequence[Criterion]) -> list[Criterion]:
    if len(criteria) > MAX_CRITERIA:
        raise ValidationFailed("At most 50 done-when criteria.", errors=[("/criteria", "too many")])
    for index, criterion in enumerate(criteria):
        if not 1 <= len(criterion.text.text) <= CRITERION_LIMIT:
            raise ValidationFailed(
                "A criterion is 1 to 1,000 characters.", errors=[(f"/criteria/{index}/text", "length")]
            )
    return list(criteria)


def validate_description(
    item_type: ItemType, description: Mapping[str, TextField | None], allowed: Sequence[str] | None = None
) -> dict[str, TextField]:
    """The item's description sections: those its template declares (``allowed``), else devkit's for its type."""
    allowed = tuple(allowed) if allowed is not None else SECTIONS.get(item_type, ())
    kept: dict[str, TextField] = {}
    for name, value in description.items():
        if name not in allowed:
            raise ValidationFailed(
                f"A {item_type.value} has the sections {', '.join(allowed)}.",
                errors=[(f"/description/{name}", "section")],
            )
        if value is not None and value.text:
            if len(value.text) > SECTION_LIMIT:
                raise ValidationFailed(
                    "A section is at most 20,000 characters.", errors=[(f"/description/{name}", "length")]
                )
            kept[name] = value
    return kept


def _check_depth(item_id: uuid.UUID, parent_id: uuid.UUID | None, depth: int) -> None:
    if parent_id == item_id:
        raise ValidationFailed("An item cannot be its own parent.", errors=[("/parent", "self")])
    if not 0 <= depth <= MAX_DEPTH:
        raise ValidationFailed("Items nest at most 5 levels.", errors=[("/parent", "too deep")])


_PAYLOAD_VALUES: Final = (
    "priority",
    "bucket",
    "due_date",
    "estimate_minutes",
    "external_refs",
    "links",
    "labels",
    "milestone_id",
    "capability",
)


@dataclass(slots=True, eq=False)
class WorkItem(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    human_id: str
    type: ItemType
    project_id: uuid.UUID | None
    initiative_id: uuid.UUID | None
    title: str
    state: ItemState
    created_at: dt.datetime
    updated_at: dt.datetime
    bucket: Bucket = Bucket.NEXT
    priority: Priority = Priority.NORMAL
    assignee_member_id: uuid.UUID | None = None
    assignee_team_id: uuid.UUID | None = None
    assignee_agent_id: uuid.UUID | None = None
    due_date: dt.date | None = None
    description: dict[str, TextField] = field(default_factory=dict[str, TextField])
    criteria: list[Criterion] = field(default_factory=list[Criterion])
    estimate_minutes: int | None = None
    parent_id: uuid.UUID | None = None
    depth: int = 0
    linked_branch: str | None = None
    external_refs: list[str] = field(default_factory=list[str])
    links: list[ItemLink] = field(default_factory=list[ItemLink])
    labels: frozenset[uuid.UUID] = frozenset()
    blocked_reason: TextField | None = None
    closed_at: dt.datetime | None = None
    closed_by_member_id: uuid.UUID | None = None
    created_by_member_id: uuid.UUID | None = None
    imported: bool = False
    version: int = 1
    template_ref: str | None = None
    """The template version the item follows (R41.5); it changes only through ``move_template``."""
    fields: dict[str, Any] = field(default_factory=dict[str, Any])
    """Values of the template's typed fields by name, valid against ``template_ref``."""
    plan_id: uuid.UUID | None = None
    """The one plan that holds the item (R26.9); it changes through the plan's work, never ``updateItem``."""
    milestone_id: uuid.UUID | None = None
    accountable_member_id: uuid.UUID | None = None
    """The one person who answers for the item, or nobody (R54.2)."""
    consulted: frozenset[Holder] = frozenset()
    informed: frozenset[Holder] = frozenset()
    """The informed people are the item's watchers (ADR 0044 decision 3)."""
    capability: str | None = None
    """The capability an agent needs to be responsible (R46.2); people are assigned any work."""
    board_rank: str | None = None
    """The shared order of the board (D150); ``None`` until stored, which ranks a new item last."""
    lock_renewed_by: str | None = None
    """What renewed the item's lock last (claims.md P4); written by the renewal, never by the item's own changes."""

    @property
    def responsible(self) -> Holder | None:
        """Who does the item (R54.1): an agent with its person, a team until someone takes it, or a person."""
        if self.assignee_agent_id is not None:
            return Holder.agent(self.assignee_agent_id, person=self.assignee_member_id)
        if self.assignee_team_id is not None:
            return Holder.team(self.assignee_team_id)
        if self.assignee_member_id is not None:
            return Holder.person(self.assignee_member_id)
        return None

    def hold(self, responsible: Holder | None) -> None:
        """An agent keeps its person beside it (``assignee_member_id``), so every read names the person."""
        self.assignee_member_id = responsible.member_id if responsible is not None else None
        self.assignee_agent_id = responsible.agent_id if responsible is not None else None
        self.assignee_team_id = responsible.team_id if responsible is not None else None

    # -- creation ------------------------------------------------------------------------------------------------

    @classmethod
    def create(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        human_id: str,
        type: ItemType | str,
        project_id: uuid.UUID | None,
        initiative_id: uuid.UUID | None,
        title: str,
        actor: Actor,
        now: dt.datetime,
        state: str = ItemState.READY.value,
        bucket: str = Bucket.NEXT.value,
        priority: str = Priority.NORMAL.value,
        assignee_member_id: uuid.UUID | None = None,
        assignee_team_id: uuid.UUID | None = None,
        assignee_agent_id: uuid.UUID | None = None,
        due_date: dt.date | None = None,
        description: Mapping[str, TextField | None] | None = None,
        criteria: Sequence[Criterion] = (),
        estimate_minutes: int | None = None,
        parent_id: uuid.UUID | None = None,
        depth: int = 0,
        labels: frozenset[uuid.UUID] = frozenset(),
        external_refs: Sequence[str] = (),
        links: Sequence[ItemLink] = (),
        reason: TextField | None = None,
        imported: bool = False,
        original_time: str | None = None,
        original_member: uuid.UUID | None = None,
        template_ref: str | None = None,
        fields: Mapping[str, Any] | None = None,
        sections: Sequence[str] | None = None,
        plan_id: uuid.UUID | None = None,
        milestone_id: uuid.UUID | None = None,
        accountable_member_id: uuid.UUID | None = None,
        capability: str | None = None,
    ) -> tuple[WorkItem, list[DomainEvent]]:
        if not actor.contributor:
            raise Forbidden("Contributors and maintainers add work items.")
        if project_id is None and initiative_id is None:
            raise ValidationFailed(
                "A work item belongs to a project or an initiative.", errors=[("/project", "required")]
            )
        item_type = ItemType.of(type)
        first = parse_enum(ItemState, state, "/state")
        if first not in (ItemState.BACKLOG, ItemState.READY) and not imported:
            raise ValidationFailed("A new item starts in backlog or ready.", errors=[("/state", "backlog or ready")])
        _check_depth(id, parent_id, depth)
        item = cls(
            id=id,
            org_id=org_id,
            human_id=human_id,
            type=item_type,
            project_id=project_id,
            initiative_id=initiative_id,
            title=bounded_text(title, pointer="/title", minimum=1, maximum=200),
            state=first,
            created_at=now,
            updated_at=now,
            bucket=parse_enum(Bucket, bucket, "/bucket"),
            priority=parse_enum(Priority, priority, "/priority"),
            assignee_member_id=assignee_member_id,
            assignee_team_id=assignee_team_id,
            assignee_agent_id=assignee_agent_id,
            due_date=due_date,
            description=validate_description(item_type, description or {}, sections),
            criteria=validate_criteria(criteria),
            estimate_minutes=_estimate(estimate_minutes),
            parent_id=parent_id,
            depth=depth,
            labels=labels,
            external_refs=validate_external_refs(external_refs),
            links=list(links),
            closed_at=now if not first.open else None,
            created_by_member_id=actor.member_id,
            imported=imported,
            template_ref=template_ref,
            fields=dict(fields or {}),
            plan_id=plan_id,
            milestone_id=milestone_id,
            accountable_member_id=accountable_member_id,
            capability=valid_capability(capability),
        )
        if len(item.links) > 50:
            raise ValidationFailed("At most 50 links.", errors=[("/links", "too many")])
        payload: dict[str, Any] = {
            "human_id": human_id,
            "type": item_type.value,
            "state": first.value,
            "bucket": item.bucket.value,
            "priority": item.priority.value,
            "parent": _uuid(parent_id),
            "version": 1,
            "template": template_ref,
            "plan": _uuid(plan_id),
            "original_time": original_time,
            "original_member": str(original_member) if original_member is not None else None,
        }
        return item, [DomainEvent("item.created", "item", id, payload, item._texts(reason))]

    def move_template(
        self,
        template_ref: str,
        *,
        fields: Mapping[str, Any],
        sections: Sequence[str],
        actor: Actor,
        based_on: int | None,
        reason: TextField,
        now: dt.datetime,
    ) -> list[DomainEvent]:
        """Move the item onto a newer template version of its type with a reason (R41.5): ``fields`` are its values
        under the new version, already valid against it; a description section the new version drops is refused."""
        if not actor.contributor:
            raise Forbidden("Contributors and maintainers move work items to a new template.")
        require_reason(reason)
        next_version = require_version(self.version, based_on)
        if template_ref == self.template_ref:
            raise ValidationFailed(
                "The item already follows this template.", errors=[("/template", "the same version")]
            )
        validate_description(self.type, self.description, sections)
        self.template_ref = template_ref
        self.fields = dict(fields)
        self.version = next_version
        self.updated_at = now
        payload = {"version": self.version, "changed": ["fields", "template"], "template": template_ref}
        return [DomainEvent("item.changed", "item", self.id, payload, (reason,))]

    def apply_imported(
        self,
        *,
        title: str,
        state: str,
        bucket: str,
        priority: str,
        assignee_member_id: uuid.UUID | None,
        due_date: dt.date | None,
        description: Mapping[str, TextField | None],
        links: Sequence[ItemLink],
        version: int,
        now: dt.datetime,
        closed_by_member_id: uuid.UUID | None,
    ) -> list[str]:
        """A newer devkit version of an imported item, as devkit holds it: its fields set without the state
        machine (devkit decided them), closed or reopened with its state; answers the wire names that changed.
        The entries come from devkit's history, not from here."""
        if version <= self.version:
            raise ValueError("an import only moves an item to a newer devkit version")
        updates: dict[str, Any] = {
            "title": bounded_text(title, pointer="/title", minimum=1, maximum=200),
            "state": parse_enum(ItemState, state, "/state"),
            "bucket": parse_enum(Bucket, bucket, "/bucket"),
            "priority": parse_enum(Priority, priority, "/priority"),
            "assignee_member_id": assignee_member_id,
            "due_date": due_date,
            "description": validate_description(self.type, description),
            "links": list(links),
        }
        changed = sorted(name for name, value in updates.items() if getattr(self, name) != value)
        for name in changed:
            setattr(self, name, updates[name])
        if self.state.open:
            self.closed_at = None
            self.closed_by_member_id = None
        elif self.closed_at is None:
            self.closed_at = now
            self.closed_by_member_id = closed_by_member_id
        self.version = version
        self.updated_at = now
        return ["assignee_member" if name == "assignee_member_id" else name for name in changed]

    def verified(self, *, lock_claim: uuid.UUID | None) -> dict[str, Any]:
        """The item's verified fields (events.md "The verified state") at its current version: the ``after`` of
        every entry about it, which state verification folds. ``lock_claim`` is its granted ``item:`` claim."""
        return {
            "state": self.state.value,
            "type": self.type.value,
            "template": self.template_ref,
            "bucket": self.bucket.value,
            "priority": self.priority.value,
            "assignee_member": self.assignee_member_id,
            "assignee_team": self.assignee_team_id,
            "assignee_agent": self.assignee_agent_id,
            "parent": self.parent_id,
            "lock_claim": lock_claim,
            "version": self.version,
        }

    def _texts(self, *extra: TextField | None) -> tuple[TextField, ...]:
        texts = [*self.description.values(), *(criterion.text for criterion in self.criteria)]
        texts.extend(text for text in extra if text is not None)
        return tuple(texts)

    # -- the state machine ---------------------------------------------------------------------------------------

    def allowed_events(self) -> list[str]:
        return sorted(event.value for event, sources in _FROM.items() if self.state in sources)

    def may(self, event: ItemEvent, actor: Actor, lock_holder: uuid.UUID | None) -> bool:
        """Whether ``actor`` may run ``event`` now: the moves a board offers its reader (R57.9)."""
        if self.state not in _FROM[event]:
            return False
        try:
            self._authorize(event, actor, lock_holder)
        except Forbidden:
            return False
        return True

    @staticmethod
    def target_of(event: ItemEvent) -> ItemState:
        """The state an event leads to (``unblock`` returns to the state before the block; ready on the board)."""
        return _TO.get(event, ItemState.READY)

    @staticmethod
    def needs_reason(event: ItemEvent) -> bool:
        return event in _NEEDS_REASON

    def _authorize(self, event: ItemEvent, actor: Actor, lock_holder: uuid.UUID | None) -> None:
        if actor.is_system:
            return
        holder = actor.holds(lock_holder)
        assignee = actor.member_id is not None and actor.member_id == self.assignee_member_id
        allowed: bool
        match event:
            case ItemEvent.REFINE | ItemEvent.DEFER | ItemEvent.START | ItemEvent.REQUEST_CHANGES:
                allowed = actor.contributor
            case ItemEvent.RELEASE:
                allowed = holder or actor.maintainer or (lock_holder is None and actor.contributor)
            case ItemEvent.BLOCK | ItemEvent.UNBLOCK:
                allowed = actor.contributor and (holder or assignee or actor.maintainer or lock_holder is None)
            case ItemEvent.SUBMIT:
                allowed = holder or (lock_holder is None and actor.contributor)
            case ItemEvent.DONE:
                allowed = holder or actor.maintainer or (lock_holder is None and actor.contributor)
            case ItemEvent.CANCEL:
                creator = actor.member_id is not None and actor.member_id == self.created_by_member_id
                early = self.state in (ItemState.BACKLOG, ItemState.READY)
                allowed = actor.contributor and (holder or assignee or actor.maintainer or (creator and early))
            case ItemEvent.REOPEN:
                closer = actor.member_id is not None and actor.member_id == self.closed_by_member_id
                allowed = actor.maintainer or (closer and actor.contributor)
        if not allowed:
            raise Forbidden(f"This caller may not {event.value} the item.", extensions={"event": event.value})

    def transition(
        self,
        event: ItemEvent | str,
        *,
        actor: Actor,
        lock_holder: uuid.UUID | None,
        based_on: int | None,
        now: dt.datetime,
        reason: TextField | None = None,
        branch: str | None = None,
        evidence: Sequence[uuid.UUID] = (),
        unchecked_ok: Sequence[int] = (),
        open_children: Sequence[str] = (),
        missing: Sequence[str] = (),
    ) -> TransitionOutcome:
        """``missing``: what the item's template still requires before done (R41.4), which no reason replaces."""
        chosen = parse_enum(ItemEvent, event, "/event")
        next_version = require_version(self.version, based_on)
        if self.state not in _FROM[chosen]:
            raise TransitionNotAllowed("work item", self.state.value, chosen.value, self.allowed_events())
        self._authorize(chosen, actor, lock_holder)
        if chosen is ItemEvent.START and lock_holder is not None and not actor.holds(lock_holder):
            raise Conflict(
                ProblemType.ITEM_LOCKED,
                "Another member holds the item's lock.",
                extensions={"holder": str(lock_holder)},
            )
        if chosen in _NEEDS_REASON:
            # A closed item comes back only by a reopen with a reason (R23.6), and its refusal says so.
            require_reason(
                reason, change=f"A reopen of {self.human_id}" if chosen is ItemEvent.REOPEN else "This change"
            )
        unchecked: list[int] = []
        if chosen is ItemEvent.DONE:
            if missing:
                raise Conflict(
                    ProblemType.EXIT_CRITERIA_UNMET,
                    f"{self.human_id} cannot be done yet: it needs {missing[0]}; no reason replaces a required check "
                    "or approval.",
                    extensions={"missing": list(missing)},
                )
            unchecked = self._check_done(reason, unchecked_ok, open_children)
        source = self.state
        if chosen is ItemEvent.UNBLOCK:
            target = ItemState.IN_PROGRESS if lock_holder is not None else ItemState.READY
        else:
            target = _TO[chosen]
        lock: LockAction | None = None
        if chosen is ItemEvent.START:
            self.bucket = Bucket.NOW
            if branch is not None:
                self.linked_branch = bounded_text(branch, pointer="/branch", minimum=1, maximum=255)
            lock = LockAction.TAKE
        elif chosen in (ItemEvent.RELEASE, ItemEvent.DONE, ItemEvent.CANCEL):
            lock = LockAction.RELEASE
        if chosen is ItemEvent.BLOCK:
            self.blocked_reason = reason
        elif chosen is ItemEvent.UNBLOCK:
            self.blocked_reason = None
        if not target.open:
            self.closed_at = now
            self.closed_by_member_id = actor.member_id
        elif not source.open:
            self.closed_at = None
            self.closed_by_member_id = None
        self.state = target
        self.version = next_version
        self.updated_at = now
        payload = self._transition_payload(
            chosen.value, source, branch=self.linked_branch if lock is LockAction.TAKE else None
        )
        payload["unchecked_criteria"] = unchecked or None
        payload["evidence"] = [str(result) for result in evidence] or None
        texts = (reason,) if reason is not None else ()
        return TransitionOutcome([DomainEvent("item.transitioned", "item", self.id, payload, texts)], lock)

    def _transition_payload(
        self, event: str, source: ItemState, *, branch: str | None = None, lock_holder: uuid.UUID | None = None
    ) -> dict[str, Any]:
        return {
            "version": self.version,
            "event": event,
            "from": source.value,
            "to": self.state.value,
            "branch": branch,
            "unchecked_criteria": None,
            "evidence": None,
            "lock_holder": _uuid(lock_holder),
        }

    def _check_done(
        self, reason: TextField | None, unchecked_ok: Sequence[int], open_children: Sequence[str]
    ) -> list[int]:
        unchecked = [index for index, criterion in enumerate(self.criteria) if not criterion.checked]
        if unchecked:
            named = set(unchecked_ok)
            if reason is None or len(reason.text.strip()) < 10 or not set(unchecked) <= named:
                error = ValidationFailed(
                    "Check every done-when criterion, or give a reason and list the unchecked ones in unchecked_ok.",
                    errors=[("/unchecked_ok", "unchecked criteria")],
                    slug=ProblemType.CRITERIA_UNCHECKED,
                )
                error.extensions["unchecked"] = unchecked
                raise error
        if open_children:
            text = reason.text if reason is not None else ""
            missing = [child for child in open_children if child not in text]
            if missing:
                raise Conflict(
                    ProblemType.CHILDREN_OPEN,
                    "Child items are open; close them, or give a reason that names each open child.",
                    extensions={"children": list(open_children)},
                )
        return unchecked

    def lock_expired(self, *, holder: uuid.UUID, now: dt.datetime) -> list[DomainEvent]:
        """An expired lock returns an in-progress item to ready and leaves a blocked one blocked (R24.3)."""
        if self.state is not ItemState.IN_PROGRESS:
            return []
        source = self.state
        self.state = ItemState.READY
        self.version += 1
        self.updated_at = now
        return [
            DomainEvent(
                "item.transitioned",
                "item",
                self.id,
                self._transition_payload("lock_expired", source, lock_holder=holder),
            )
        ]

    def close_by_merge(
        self,
        *,
        merge_commit: str,
        evidence: Sequence[uuid.UUID],
        now: dt.datetime,
        reconcile: bool = False,
        pull_request: str | None = None,
        missing: Sequence[str] = (),
    ) -> TransitionOutcome:
        """The linked branch was merged: an open item becomes done with the merge as evidence (R24.6, R24.7); its
        changelog line names the merge commit, and the pull request when the report named one. An item whose template
        still requires a check or an approval (``missing``, R41.4) stays open: no merge replaces them, and its
        changelog notes the merge with what is missing (``item.merge_noted``); its version does not move."""
        if not self.state.open:
            return TransitionOutcome([])
        if missing:
            noted: dict[str, Any] = {"merge_commit": merge_commit, "missing": list(missing)}
            if pull_request is not None:
                noted["pull_request"] = pull_request
            return TransitionOutcome([DomainEvent("item.merge_noted", "item", self.id, noted)])
        source = self.state
        self.state = ItemState.DONE
        self.closed_at = now
        self.closed_by_member_id = None
        self.version += 1
        self.updated_at = now
        payload = self._transition_payload("merged", source, branch=self.linked_branch)
        payload["evidence"] = [str(result) for result in evidence] or None
        payload["merge_commit"] = merge_commit
        if pull_request is not None:
            payload["pull_request"] = pull_request
        events = [DomainEvent("item.transitioned", "item", self.id, payload)]
        if reconcile:
            events.append(
                DomainEvent("item.reconciled", "item", self.id, {"fix": "branch_merged", "merge_commit": merge_commit})
            )
        return TransitionOutcome(events, LockAction.RELEASE)

    def reconcile_missing_lock(self, now: dt.datetime) -> list[DomainEvent]:
        """An item in progress without a lock goes back to ready (R24.6)."""
        if self.state is not ItemState.IN_PROGRESS:
            return []
        source = self.state
        self.state = ItemState.READY
        self.version += 1
        self.updated_at = now
        return [
            DomainEvent("item.transitioned", "item", self.id, self._transition_payload("reconcile", source)),
            DomainEvent("item.reconciled", "item", self.id, {"fix": "lock_missing", "merge_commit": None}),
        ]

    def take_on_start(self, assignment: Assignment) -> list[DomainEvent]:
        """The responsible a start takes (R24.1, R56.1), in the start's own version: only the responsible changes,
        and ``item.assigned`` names that version."""
        if not assignment.responsible_changed or assignment.roles_changed:
            return []
        self.hold(assignment.responsible)
        payload = assignment.assigned_payload(version=self.version)
        return [DomainEvent("item.assigned", "item", self.id, payload)]

    def assign(
        self,
        assignment: Assignment,
        *,
        based_on: int | None,
        now: dt.datetime,
        reason: TextField | None = None,
        distribution: uuid.UUID | None = None,
        request: uuid.UUID | None = None,
        handoff: uuid.UUID | None = None,
    ) -> TransitionOutcome:
        """Apply who does the item as the assignment rule decided it (``assignItem`` and every other path): the
        responsible in ``item.assigned`` (``item.delegated`` for a delegation, with the ``handoff`` it came from for an
        accepted handoff), the other roles in ``item.roles_changed``, the reason in ``texts``. When the work changes
        hands under its holder's lock, the lock goes and an item in progress returns to ready (R24.5, R54.7). A closed
        item is reopened first."""
        if not assignment.changed:
            return TransitionOutcome([])
        if assignment.responsible_changed and not self.state.open:
            raise TransitionNotAllowed("item", self.state.value, "assign", ["reopen"])
        self.version = require_version(self.version, based_on)
        source = self.state
        lock = LockAction.RELEASE if assignment.release_lock else None
        self._take_roles(assignment)
        self.updated_at = now
        texts = (reason,) if reason is not None else ()
        events: list[DomainEvent] = []
        if assignment.responsible_changed:
            kind = "item.delegated" if assignment.via is Via.DELEGATE else "item.assigned"
            payload = assignment.assigned_payload(
                version=self.version, distribution=distribution, request=request, handoff=handoff
            )
            events.append(DomainEvent(kind, "item", self.id, payload, texts))
        roles = assignment.roles_payload(version=self.version, distribution=distribution)
        if roles is not None:
            events.append(DomainEvent("item.roles_changed", "item", self.id, roles, () if events else texts))
        events.extend(self._returned_to_ready(source, assignment))
        return TransitionOutcome(events, lock)

    def _take_roles(self, assignment: Assignment) -> None:
        """Who does the item, as the rule decided it, for every path that applies an assignment (``assignItem``,
        ``updateItem``'s deprecated assignee fields and the rest): when the work changes hands under its holder's lock,
        the lock goes and an item in progress returns to ready (R24.5, R54.7)."""
        if assignment.release_lock and self.state is ItemState.IN_PROGRESS:
            self.state = ItemState.READY
        self.hold(assignment.responsible)
        self.accountable_member_id = assignment.accountable
        self.consulted = assignment.consulted
        self.informed = assignment.informed

    def _returned_to_ready(self, source: ItemState, assignment: Assignment) -> list[DomainEvent]:
        """The ``item.transitioned`` entry of an item ``_take_roles`` returned to ready, at the change's version."""
        if self.state is source:
            return []
        via = "delegate" if assignment.via is Via.DELEGATE else ItemEvent.RELEASE.value
        return [DomainEvent("item.transitioned", "item", self.id, self._transition_payload(via, source))]

    # -- changes -------------------------------------------------------------------------------------------------

    def change(
        self,
        changes: ItemChanges,
        *,
        actor: Actor,
        lock_holder: uuid.UUID | None,
        based_on: int | None,
        now: dt.datetime,
        reason: TextField | None = None,
        assignment: Assignment | None = None,
    ) -> list[DomainEvent]:
        """``updateItem``: the fields named change in one version. Who does the item changes only by an
        ``assignment`` the rule decided (the deprecated assignee fields), applied in the same version; the assignee
        fields of ``changes`` are for baton's own paths (an accepted handoff, the importer)."""
        if not actor.contributor:
            raise Forbidden("Contributors and maintainers change work items.")
        if (
            lock_holder is not None
            and not actor.holds(lock_holder)
            and not actor.is_system
            and not changes.touches_only_labels_and_links()
        ):
            raise Conflict(
                ProblemType.ITEM_LOCKED,
                "Another member holds the item's lock; only labels and links can change.",
                extensions={"holder": str(lock_holder)},
            )
        next_version = require_version(self.version, based_on)
        updates = self._updates(changes)
        if not isinstance(changes.fields, Unset):
            updates["fields"] = dict(changes.fields)
        changed = sorted(name for name, value in updates.items() if getattr(self, name) != value)
        if "bucket" in changed and updates["bucket"] is Bucket.NOW and not self.state.open:
            # A closed item keeps the state it was closed in (R23.6): only reopen, with a reason, brings it to Now.
            raise TransitionNotAllowed("item", self.state.value, "move to now", ["reopen"])
        scope = {"title", "description", "bucket", "initiative_id"} & set(changed)
        if "criteria" in changed and [c.text.text for c in updates["criteria"]] != [c.text.text for c in self.criteria]:
            scope.add("criteria")
        if scope:
            require_reason(reason)
        if "initiative_id" in changed and updates["initiative_id"] is None and self.project_id is None:
            raise ValidationFailed(
                "An item of an initiative only stays linked to it.", errors=[("/initiative", "required")]
            )
        if "parent_id" in changed:
            _check_depth(self.id, updates["parent_id"], updates["depth"])
        added_labels = sorted(updates.get("labels", self.labels) - self.labels, key=str)
        removed_labels = sorted(self.labels - updates.get("labels", self.labels), key=str)
        new_texts: list[TextField] = []
        if "description" in changed:
            new_texts.extend(t for k, t in updates["description"].items() if self.description.get(k) != t)
        if "criteria" in changed:
            old = {c.text.text_id for c in self.criteria}
            new_texts.extend(c.text for c in updates["criteria"] if c.text.text_id not in old)
        old_assignee = (self.assignee_member_id, self.assignee_team_id, self.assignee_agent_id)
        source = self.state
        if assignment is not None and assignment.changed:
            if assignment.responsible_changed and not self.state.open:
                raise TransitionNotAllowed("item", self.state.value, "assign", ["reopen"])
            self._take_roles(assignment)
        for name in changed:
            setattr(self, name, updates[name])
        if "parent_id" in changed:
            self.depth = updates["depth"]
        self.version = next_version
        self.updated_at = now
        if assignment is not None and assignment.responsible_changed:
            changed = sorted({*changed, "assignee_member_id"})
        wire = [_WIRE.get(name, name) for name in changed if name != "depth"]
        payload: dict[str, Any] = {"version": self.version, "changed": sorted(dict.fromkeys(wire))}
        for name in _PAYLOAD_VALUES:
            if name in changed:
                payload[_WIRE.get(name, name)] = _payload_value(name, getattr(self, name))
        texts = (*new_texts, reason) if reason is not None else tuple(new_texts)
        events = [DomainEvent("item.changed", "item", self.id, payload, texts)]
        if assignment is not None and assignment.responsible_changed:
            assigned = assignment.assigned_payload(version=self.version)
            events.append(DomainEvent("item.assigned", "item", self.id, assigned, (reason,) if reason else ()))
            events.extend(self._returned_to_ready(source, assignment))
        elif (self.assignee_member_id, self.assignee_team_id, self.assignee_agent_id) != old_assignee:
            events.append(
                DomainEvent(
                    "item.assigned",
                    "item",
                    self.id,
                    {
                        "version": self.version,
                        "to_member": _uuid(self.assignee_member_id),
                        "to_team": _uuid(self.assignee_team_id),
                        "to_agent": _uuid(self.assignee_agent_id),
                    },
                )
            )
        if "parent_id" in changed:
            events.append(
                DomainEvent("item.parent_set", "item", self.id, {"parent": _uuid(self.parent_id), "depth": self.depth})
            )
        if "initiative_id" in changed:
            events.append(
                DomainEvent("item.linked_initiative", "item", self.id, {"initiative": _uuid(self.initiative_id)})
            )
        events.extend(DomainEvent("item.labeled", "item", self.id, {"label": str(label)}) for label in added_labels)
        events.extend(DomainEvent("item.unlabeled", "item", self.id, {"label": str(label)}) for label in removed_labels)
        return events

    def _updates(self, changes: ItemChanges) -> dict[str, Any]:
        updates: dict[str, Any] = {}
        if not isinstance(changes.title, Unset):
            updates["title"] = bounded_text(changes.title, pointer="/title", minimum=1, maximum=200)
        if not isinstance(changes.bucket, Unset):
            updates["bucket"] = parse_enum(Bucket, changes.bucket, "/bucket")
        if not isinstance(changes.priority, Unset):
            updates["priority"] = parse_enum(Priority, changes.priority, "/priority")
        for name in (
            "assignee_member_id",
            "assignee_team_id",
            "assignee_agent_id",
            "due_date",
            "initiative_id",
            "milestone_id",
        ):
            value = getattr(changes, name)
            if not isinstance(value, Unset):
                updates[name] = value
        if not isinstance(changes.capability, Unset):
            updates["capability"] = valid_capability(changes.capability)
        if not isinstance(changes.description, Unset):
            merged: dict[str, TextField | None] = dict(self.description)
            merged.update(changes.description)
            updates["description"] = validate_description(self.type, merged, changes.sections)
        if not isinstance(changes.criteria, Unset):
            updates["criteria"] = validate_criteria(changes.criteria)
        if not isinstance(changes.estimate_minutes, Unset):
            updates["estimate_minutes"] = _estimate(changes.estimate_minutes)
        if not isinstance(changes.parent_id, Unset):
            updates["parent_id"] = changes.parent_id
            updates["depth"] = changes.depth if changes.parent_id is not None else 0
        if not isinstance(changes.labels, Unset):
            if len(changes.labels) > 20:
                raise ValidationFailed("At most 20 labels.", errors=[("/labels", "too many")])
            updates["labels"] = frozenset(changes.labels)
        if not isinstance(changes.external_refs, Unset):
            updates["external_refs"] = validate_external_refs(changes.external_refs)
        if not isinstance(changes.links, Unset):
            if len(changes.links) > 50:
                raise ValidationFailed("At most 50 links.", errors=[("/links", "too many")])
            updates["links"] = list(changes.links)
        return updates


_WIRE: Final = {
    "assignee_member_id": "assignee",
    "assignee_team_id": "assignee",
    "assignee_agent_id": "assignee",
    "parent_id": "parent",
    "initiative_id": "initiative",
    "milestone_id": "milestone",
}


def _estimate(minutes: int | None) -> int | None:
    if minutes is not None and not 1 <= minutes <= 100_000:
        raise ValidationFailed("An estimate is 1 to 100,000 minutes.", errors=[("/estimate_minutes", "range")])
    return minutes


def _payload_value(name: str, value: Any) -> Any:
    if name == "milestone_id":
        return _uuid(value)
    if name == "due_date":
        return value.isoformat() if value is not None else None
    if name in ("priority", "bucket"):
        return value.value
    if name == "links":
        return [link.wire() for link in value]
    if name == "labels":
        return sorted(str(label) for label in value)
    if name == "external_refs":
        return list(value)
    return value
