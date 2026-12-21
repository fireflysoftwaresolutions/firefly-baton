"""The one inbox per member (R37.5): requests, decisions, approvals, mentions, handoffs, delegated items, team
assignments, contention and session notices; each can be marked done.

An inbox item is a member's personal view, not a project record, so marking it done is not a journal fact. A team
assignment reaches every member of the team under one group key until one takes it (R37.1).
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from pyfly.domain import AggregateRoot

from baton_server.shared.kernel.errors import TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.ids import uuid7

SUMMARY_LIMIT: Final = 300


class InboxKind(StrEnum):
    REQUEST = "request"
    DECISION = "decision"
    APPROVAL = "approval"
    MENTION = "mention"
    HANDOFF = "handoff"
    DELEGATED_ITEM = "delegated_item"
    TEAM_ASSIGNMENT = "team_assignment"
    CONTENTION = "contention"
    BREAK = "break"
    SESSION_ENDED = "session_ended"
    CHANGE_NOT_APPLIED = "change_not_applied"
    NOTICE = "notice"
    ASSIGNMENT = "assignment"
    """Work assigned to the member, or taken from them (R54.6)."""
    CONSULTED = "consulted"
    INFORMED = "informed"
    LOCK_EXPIRING = "lock_expiring"
    """An item lock the member holds is about to expire; renewable from the inbox."""


_ACTIONS: Final[dict[InboxKind, list[str]]] = {
    InboxKind.REQUEST: ["open", "answer", "decline", "done"],
    InboxKind.DECISION: ["open", "decide", "done"],
    InboxKind.APPROVAL: ["open", "approve", "reject", "done"],
    InboxKind.HANDOFF: ["open", "accept", "decline", "done"],
    InboxKind.TEAM_ASSIGNMENT: ["open", "take", "done"],
    InboxKind.LOCK_EXPIRING: ["open", "renew", "done"],
}


@dataclass(slots=True, eq=False)
class InboxItem(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    member_id: uuid.UUID
    kind: InboxKind
    ref_type: str
    ref_id: str
    project_id: uuid.UUID | None
    summary: str
    created_at: dt.datetime
    group_key: str | None = None
    taken_by_member_id: uuid.UUID | None = None
    done_at: dt.datetime | None = None

    @classmethod
    def new(
        cls,
        *,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        kind: InboxKind | str,
        ref_type: str,
        ref_id: str,
        summary: str,
        project_id: uuid.UUID | None,
        now: dt.datetime,
        group_key: str | None = None,
    ) -> InboxItem:
        if not 1 <= len(summary) <= SUMMARY_LIMIT:
            raise ValidationFailed("An inbox summary is 1 to 300 characters.", errors=[("/summary", "length")])
        return cls(uuid7(), org_id, member_id, InboxKind(kind), ref_type, ref_id, project_id, summary, now, group_key)

    @property
    def done(self) -> bool:
        return self.done_at is not None

    def actions(self) -> list[str]:
        if self.done:
            return ["open"]
        if self.kind is InboxKind.TEAM_ASSIGNMENT and self.taken_by_member_id is not None:
            return ["open", "done"]
        return list(_ACTIONS.get(self.kind, ["open", "done"]))

    def mark_done(self, now: dt.datetime) -> None:
        if self.done_at is None:
            self.done_at = now

    def take(self, member_id: uuid.UUID, now: dt.datetime) -> None:
        if self.kind is not InboxKind.TEAM_ASSIGNMENT or self.done or self.taken_by_member_id is not None:
            raise TransitionNotAllowed(
                "inbox item", self.kind.value, "take", [a for a in self.actions() if a != "take"]
            )
        self.taken_by_member_id = member_id

    def taken_elsewhere(self, member_id: uuid.UUID, now: dt.datetime) -> None:
        """Another member of the team took the assignment: this copy closes and says who took it."""
        self.taken_by_member_id = member_id
        self.mark_done(now)
