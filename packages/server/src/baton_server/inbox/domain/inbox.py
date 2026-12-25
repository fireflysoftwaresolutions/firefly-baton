"""The one inbox per member (R37.5): requests, decisions, approvals, mentions, handoffs, delegated items, team
assignments, contention and session notices; each can be marked done.

An inbox item is a member's personal view, not a project record, so marking it done is not a journal fact. A team
assignment reaches every member of the team under one group key until one takes it (R37.1).

Two times order a member's open items (D196): since when someone waits on the reader for it (``waiting_since``) and
when it is due or ends on its own (``ends_at``). Whoever creates an item names them from the record it is about; a
lock warning ends when the lease it warns of ends, which its group key records. Both are cleared once it is done.

A standing ask (D493) is different: baton keeps it current while what it asks still waits, one open item per member
who may answer it, restates its summary and its time as the record changes, and closes it once nothing waits. Its
only action is ``open``; a person cannot mark it done, since it would come back true.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from pyfly.domain import AggregateRoot

from baton_server.shared.kernel.errors import TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.ids import uuid7

SUMMARY_LIMIT: Final = 300
LOCK_WARNING_PREFIX: Final = "lock:"
"""The group key of a lock warning is ``lock:<claim uuid>:<lease end>``, the end as ``format_time`` writes it."""
_LOCK_WARNING: Final = re.compile(
    r"^lock:[0-9a-f-]{36}:(?P<end>[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z)$"
)
STANDING_ASKS: Final = frozenset({"lessons", "placeholder"})
"""The ref types of standing asks: ``lessons``, a project's agent lessons that wait for a person (``ref_id``
``lessons:<prj_ id>``, D493); ``placeholder``, an import's placeholder that waits for an admin to merge it
(``placeholder:<mbr_ id>``, D511)."""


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
    reason: TextField | None = None
    """The reason a person gave, with its author, for a reassignment or a break (D258): their text, stored apart and
    never inside ``summary``, which holds only baton's words."""
    waiting_since: dt.datetime | None = None
    """Since when someone waits on the member for it (D196); None for items nobody waits on, and once done."""
    ends_at: dt.datetime | None = None
    """When what it is about is due or ends on its own (D196); None when nothing ends, and once done."""
    initiative_id: uuid.UUID | None = None
    """The initiative a record of which the item is about (a decision asked in one), with no project."""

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
        reason: TextField | None = None,
        waiting_since: dt.datetime | None = None,
        ends_at: dt.datetime | None = None,
        initiative_id: uuid.UUID | None = None,
    ) -> InboxItem:
        """``waiting_since`` and ``ends_at`` as the record the item is about gives them; a lock warning's end is its
        lease end, read from its group key when the caller names none."""
        if not 1 <= len(summary) <= SUMMARY_LIMIT:
            raise ValidationFailed("An inbox summary is 1 to 300 characters.", errors=[("/summary", "length")])
        chosen = InboxKind(kind)
        if ends_at is None and chosen is InboxKind.LOCK_EXPIRING:
            ends_at = lock_warning_end(group_key)
        return cls(
            uuid7(), org_id, member_id, chosen, ref_type, ref_id, project_id, summary, now, group_key,
            reason=reason, waiting_since=waiting_since, ends_at=ends_at, initiative_id=initiative_id,
        )  # fmt: skip

    @property
    def done(self) -> bool:
        return self.done_at is not None

    @property
    def standing(self) -> bool:
        """A standing ask, which baton keeps and closes (D493)."""
        return self.ref_type in STANDING_ASKS

    def actions(self) -> list[str]:
        if self.done or self.standing:
            return ["open"]
        if self.kind is InboxKind.TEAM_ASSIGNMENT and self.taken_by_member_id is not None:
            return ["open", "done"]
        return list(_ACTIONS.get(self.kind, ["open", "done"]))

    def mark_done(self, now: dt.datetime) -> None:
        """The member is done with it. An open standing ask refuses: it closes when nothing waits (D493)."""
        if self.standing and not self.done:
            raise TransitionNotAllowed("inbox item", self.kind.value, "done", self.actions())
        self.close(now)

    def close(self, now: dt.datetime) -> None:
        """Done once: nobody waits on it any more and nothing of it ends (D196)."""
        if self.done_at is None:
            self.done_at = now
        self.waiting_since = None
        self.ends_at = None

    def restate(self, summary: str, since: dt.datetime) -> bool:
        """A standing ask says what waits now and since when: its summary and ``created_at`` follow the record it is
        about (D493). Answers whether either changed."""
        if not 1 <= len(summary) <= SUMMARY_LIMIT:
            raise ValidationFailed("An inbox summary is 1 to 300 characters.", errors=[("/summary", "length")])
        if (self.summary, self.created_at) == (summary, since):
            return False
        self.summary = summary
        self.created_at = since
        return True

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


def lock_warning_end(group_key: str | None) -> dt.datetime | None:
    """The lease end a lock warning's group key records (``lock:<claim>:<end>``, D256); None for any other key."""
    match = _LOCK_WARNING.match(group_key or "")
    return dt.datetime.fromisoformat(match["end"]) if match is not None else None


def lock_warning_prefix(claim_id: uuid.UUID) -> str:
    """The start of the group key of every warning about one lock, whatever lease end it warns of."""
    return f"{LOCK_WARNING_PREFIX}{claim_id}:"
