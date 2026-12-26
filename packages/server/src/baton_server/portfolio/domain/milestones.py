"""Milestones of a project (R58.5, D142): a name unique in the project after NFC normalization, an optional due date,
a description in ``texts``, and the states open, done and canceled.

Closing a milestone that still has open items needs a reason that names them; canceling and reopening need a
reason of 10 to 500 characters. A project's next milestone is its next open one by due date, then name
(``Project.next_milestone``); the old ``Project.milestone`` string reads that milestone's name.
"""

from __future__ import annotations

import datetime as dt
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from pyfly.domain import AggregateRoot

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent, TextField
from baton_server.shared.kernel.versions import require_version

NAME_LIMIT: Final = 100
DESCRIPTION_LIMIT: Final = 2_000
REASON_MINIMUM: Final = 10
REASON_MAXIMUM: Final = 500
PER_PROJECT: Final = 200


class MilestoneState(StrEnum):
    OPEN = "open"
    DONE = "done"
    CANCELED = "canceled"


class MilestoneEvent(StrEnum):
    CLOSE = "close"
    CANCEL = "cancel"
    REOPEN = "reopen"


_FROM: Final = {
    MilestoneEvent.CLOSE: frozenset({MilestoneState.OPEN}),
    MilestoneEvent.CANCEL: frozenset({MilestoneState.OPEN}),
    MilestoneEvent.REOPEN: frozenset({MilestoneState.DONE, MilestoneState.CANCELED}),
}
_TO: Final = {
    MilestoneEvent.CLOSE: MilestoneState.DONE,
    MilestoneEvent.CANCEL: MilestoneState.CANCELED,
    MilestoneEvent.REOPEN: MilestoneState.OPEN,
}


def milestone_name(value: str, pointer: str = "/name") -> str:
    """The name as stored and compared: NFC, inner whitespace collapsed, 1 to 100 characters (EC-120)."""
    name = " ".join(unicodedata.normalize("NFC", value).split())
    if not 1 <= len(name) <= NAME_LIMIT:
        raise ValidationFailed("A milestone name is 1 to 100 characters.", errors=[(pointer, "length")])
    return name


def _reason(
    reason: TextField | None, *, needed: bool, open_items: Sequence[str] = (), name: str = ""
) -> TextField | None:
    """A reason of 10 to 500 characters where one is ``needed``; closing milestone ``name`` with ``open_items``
    needs one that names each of them, and the refusal names the milestone and its open items (R58.5)."""
    if reason is not None and len(reason.text.strip()) > REASON_MAXIMUM:
        raise ValidationFailed("A reason has at most 500 characters.", errors=[("/reason", "at most 500")])
    if not needed:
        return reason
    short = reason is None or len(reason.text.strip()) < REASON_MINIMUM
    named = reason is not None and not short and all(human_id in reason.text for human_id in open_items)
    if open_items and not named:
        count = f"{len(open_items)} open item{'s' if len(open_items) > 1 else ''}"
        them = "them" if len(open_items) > 1 else "it"
        error = ValidationFailed(
            f"{name} has {count}, {', '.join(open_items[:10])}: closing it needs a reason of 10 to 500 characters "
            f"that names {them}.",
            errors=[("/reason", "name the open items")],
            slug=ProblemType.REASON_REQUIRED,
        )
        error.extensions["open_items"] = list(open_items)
        raise error
    if short:
        raise ValidationFailed(
            "This change needs a reason of 10 to 500 characters.",
            errors=[("/reason", "10 to 500 characters")],
            slug=ProblemType.REASON_REQUIRED,
        )
    return reason


@dataclass(frozen=True, slots=True)
class MilestoneChanges:
    """The fields of ``updateMilestone``; absent ones keep their value, ``None`` clears a nullable one."""

    name: str | None = None
    due_date: dt.date | None = None
    clear_due_date: bool = False
    description: TextField | None = None
    clear_description: bool = False


@dataclass(slots=True, eq=False)
class Milestone(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    project_id: uuid.UUID
    name: str
    created_at: dt.datetime
    due_date: dt.date | None = None
    description: TextField | None = None
    state: MilestoneState = MilestoneState.OPEN
    closed_at: dt.datetime | None = None
    version: int = 1

    @classmethod
    def create(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        name: str,
        now: dt.datetime,
        due_date: dt.date | None = None,
        description: TextField | None = None,
    ) -> tuple[Milestone, list[DomainEvent]]:
        if description is not None and not 1 <= len(description.text) <= DESCRIPTION_LIMIT:
            raise ValidationFailed("A description is 1 to 2,000 characters.", errors=[("/description", "length")])
        milestone = cls(
            id=id,
            org_id=org_id,
            project_id=project_id,
            name=milestone_name(name),
            created_at=now,
            due_date=due_date,
            description=description,
        )
        payload = {"name": milestone.name, "due_date": _date(due_date)}
        texts = (description,) if description is not None else ()
        return milestone, [DomainEvent("milestone.created", "milestone", id, payload, texts)]

    @property
    def open(self) -> bool:
        return self.state is MilestoneState.OPEN

    def change(self, changes: MilestoneChanges, *, based_on: int | None) -> list[DomainEvent]:
        next_version = require_version(self.version, based_on)
        changed: dict[str, Any] = {}
        if changes.name is not None and milestone_name(changes.name) != self.name:
            changed["name"] = milestone_name(changes.name)
        due = None if changes.clear_due_date else changes.due_date
        if (changes.clear_due_date or changes.due_date is not None) and due != self.due_date:
            changed["due_date"] = due
        description = None if changes.clear_description else changes.description
        if description is not None and not 1 <= len(description.text) <= DESCRIPTION_LIMIT:
            raise ValidationFailed("A description is 1 to 2,000 characters.", errors=[("/description", "length")])
        current = self.description.text if self.description is not None else None
        given = description.text if description is not None else None
        if (changes.clear_description or changes.description is not None) and given != current:
            changed["description"] = description
        if not changed:
            return []
        for name, value in changed.items():
            setattr(self, name, value)
        self.version = next_version
        payload = {"name": self.name, "due_date": _date(self.due_date), "changed": sorted(changed)}
        texts = (description,) if "description" in changed and description is not None else ()
        return [DomainEvent("milestone.changed", "milestone", self.id, payload, texts)]

    def transition(
        self,
        event: MilestoneEvent | str,
        *,
        reason: TextField | None,
        open_items: Sequence[str],
        based_on: int | None,
        now: dt.datetime,
    ) -> list[DomainEvent]:
        """Close (done), cancel or reopen; ``open_items`` are the human ids of the milestone's open items."""
        try:
            chosen = MilestoneEvent(event)
        except ValueError:
            raise ValidationFailed("event is close, cancel or reopen.", errors=[("/event", "unknown")]) from None
        if self.state not in _FROM[chosen]:
            allowed = sorted(e.value for e, sources in _FROM.items() if self.state in sources)
            raise TransitionNotAllowed("milestone", self.state.value, chosen.value, allowed)
        needed = chosen is not MilestoneEvent.CLOSE or bool(open_items)
        why = _reason(
            reason, needed=needed, open_items=open_items if chosen is MilestoneEvent.CLOSE else (), name=self.name
        )
        next_version = require_version(self.version, based_on)
        source = self.state
        self.state = _TO[chosen]
        self.closed_at = None if self.state is MilestoneState.OPEN else now
        self.version = next_version
        payload = {"event": chosen.value, "from": source.value, "to": self.state.value, "open_items": len(open_items)}
        texts = (why,) if why is not None else ()
        return [DomainEvent("milestone.transitioned", "milestone", self.id, payload, texts)]


def _date(value: dt.date | None) -> str | None:
    return value.isoformat() if value is not None else None
