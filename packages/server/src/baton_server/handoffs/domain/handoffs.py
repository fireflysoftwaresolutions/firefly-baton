"""Handoffs: what a sender passes to a receiver and its state machine (R35, requirements "State machines: Handoff").

A handoff has a sender (session, member, agent or team), a receiver (session, member, "my next session", agent or
team), the claims, work items and progress runs it carries, a context of five sections (together at most 20,000
characters, stored as texts outside the hashed content) and links to evidence. It is **proposed**, may be
**acknowledged** (seen), and ends **accepted**, **declined**, **expired** or **withdrawn**; only an accepted one
changes again, when its receiver dismisses it from the briefing.

It is a pyfly aggregate root. Every transition returns the journal entry draft of its fact, carrying ``after``: the
verified fields of the handoff after the change (events.md "The verified state", ADR 0035). The claims a handoff
carries change in coordination (claims.md P10); a transition here only records what that did.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from pyfly.domain import AggregateRoot, ValueObject

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import Conflict, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import EntryDraft, TextField

CONTEXT_FIELDS: Final = ("current_state", "next_steps", "decisions", "open_questions", "gotchas")
CONTEXT_LIMIT: Final = 20_000
REASON_MIN: Final = 10
REASON_MAX: Final = 2_000
DEFAULT_WINDOW: Final = dt.timedelta(hours=16)
MIN_WINDOW_HOURS: Final = 1
MAX_WINDOW_HOURS: Final = 168
REMINDER_EVERY: Final = dt.timedelta(hours=4)
BRIEFING_FOR: Final = dt.timedelta(days=7)


class HandoffState(StrEnum):
    PROPOSED = "proposed"
    ACKNOWLEDGED = "acknowledged"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    EXPIRED = "expired"
    WITHDRAWN = "withdrawn"

    @property
    def pending(self) -> bool:
        return self in (HandoffState.PROPOSED, HandoffState.ACKNOWLEDGED)


class SenderKind(StrEnum):
    SESSION = "session"
    MEMBER = "member"
    AGENT = "agent"
    TEAM = "team"


class ReceiverKind(StrEnum):
    SESSION = "session"
    MEMBER = "member"
    NEXT_SESSION = "next_session"
    AGENT = "agent"
    TEAM = "team"


_ALLOWED: Final[dict[HandoffState, tuple[str, ...]]] = {
    HandoffState.PROPOSED: ("accept", "acknowledge", "decline", "expire", "withdraw"),
    HandoffState.ACKNOWLEDGED: ("accept", "decline", "expire", "withdraw"),
    HandoffState.ACCEPTED: ("dismiss",),
    HandoffState.DECLINED: (),
    HandoffState.EXPIRED: (),
    HandoffState.WITHDRAWN: (),
}


@dataclass(frozen=True, slots=True)
class Receiver(ValueObject):
    """Who receives. ``member_id`` is the receiving member for every kind but a team: the session's member for
    ``session``, the sender's own member for ``next_session`` (UC-8 1a), the agent's member for ``agent``."""

    kind: ReceiverKind
    member_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    agent_id: uuid.UUID | None = None
    team_id: uuid.UUID | None = None

    def __post_init__(self) -> None:
        needed = {
            ReceiverKind.SESSION: ("session", self.session_id),
            ReceiverKind.AGENT: ("agent", self.agent_id),
            ReceiverKind.TEAM: ("team", self.team_id),
        }.get(self.kind)
        if needed is not None and needed[1] is None:
            raise ValidationFailed(
                f"A {self.kind.value} receiver names its {needed[0]}.",
                errors=[(f"/receiver/{needed[0]}", "required")],
            )
        if self.kind is ReceiverKind.TEAM:
            if self.member_id is not None:
                raise ValidationFailed("A team receiver names no member.", errors=[("/receiver/member", "not allowed")])
        elif self.member_id is None:
            raise ValidationFailed(
                f"A {self.kind.value} receiver names its member.", errors=[("/receiver/member", "required")]
            )

    @property
    def ref_id(self) -> uuid.UUID:
        """The id the journal names the receiver by (events.md ``handoff.proposed.receiver``)."""
        chosen = {
            ReceiverKind.SESSION: self.session_id,
            ReceiverKind.AGENT: self.agent_id,
            ReceiverKind.TEAM: self.team_id,
        }.get(self.kind, self.member_id)
        if chosen is None:  # unreachable after __post_init__
            raise ValueError("a receiver names its id")
        return chosen


@dataclass(frozen=True, slots=True)
class Evidence(ValueObject):
    """A link to evidence (the contract's ``ItemLink``): a branch, pull request, URL, plan, requirement, item or
    result."""

    kind: str
    ref: str


def validate_context(sections: Mapping[str, str]) -> None:
    """The five sections only, together at most 20,000 characters (R35.1)."""
    unknown = sorted(set(sections) - set(CONTEXT_FIELDS))
    if unknown:
        raise ValidationFailed(
            "The context has five sections only.", errors=[(f"/context/{name}", "unknown section") for name in unknown]
        )
    if sum(len(text) for text in sections.values()) > CONTEXT_LIMIT:
        raise ValidationFailed(
            "The context is at most 20,000 characters together.", errors=[("/context", "too long together")]
        )


def validate_reason(reason: str) -> str:
    """A decline reason of 10 to 2,000 characters (R35.2), without surrounding blanks."""
    kept = reason.strip()
    if not REASON_MIN <= len(kept) <= REASON_MAX:
        raise ValidationFailed("A decline reason is 10 to 2,000 characters.", errors=[("/reason", "length")])
    return kept


def window_of(hours: int | None) -> dt.timedelta:
    """The acceptance window: 16 hours by default, 1 hour to 7 days (R35.3)."""
    if hours is None:
        return DEFAULT_WINDOW
    if not MIN_WINDOW_HOURS <= hours <= MAX_WINDOW_HOURS:
        raise ValidationFailed("window_hours is 1 to 168.", errors=[("/window_hours", "out of range")])
    return dt.timedelta(hours=hours)


def _sorted(ids: Collection[uuid.UUID]) -> list[uuid.UUID]:
    return sorted(set(ids))


@dataclass(slots=True, eq=False)
class Handoff(AggregateRoot[uuid.UUID]):
    """``context`` maps each section written to its ``texts`` id; ``claim_ids``, ``item_ids`` and ``run_ids`` are
    what it carries (``handoff_items``), sorted; ``released_claim_ids`` the claims a revocation released while it was
    pending, which it no longer carries but still names (ADR 0052, D356), sorted."""

    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    project_id: uuid.UUID | None
    sender_kind: SenderKind
    sender: Attribution
    receiver: Receiver
    expires_at: dt.datetime
    created_at: dt.datetime
    state: HandoffState = HandoffState.PROPOSED
    sender_team_id: uuid.UUID | None = None
    context: dict[str, uuid.UUID] = field(default_factory=dict[str, uuid.UUID])
    evidence: tuple[Evidence, ...] = ()
    claim_ids: tuple[uuid.UUID, ...] = ()
    item_ids: tuple[uuid.UUID, ...] = ()
    run_ids: tuple[uuid.UUID, ...] = ()
    released_claim_ids: tuple[uuid.UUID, ...] = ()
    next_reminder_at: dt.datetime | None = None
    acknowledged_at: dt.datetime | None = None
    decided_at: dt.datetime | None = None
    decided_by_member_id: uuid.UUID | None = None
    accepting_session_id: uuid.UUID | None = None
    claims_parked_until: dt.datetime | None = None
    decline_reason_text_id: uuid.UUID | None = None
    dismissed_at: dt.datetime | None = None
    version: int = 1

    # -- creation ------------------------------------------------------------------------------------------------

    @classmethod
    def propose(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        project_id: uuid.UUID | None,
        sender_kind: SenderKind,
        sender: Attribution,
        receiver: Receiver,
        context: Mapping[str, TextField],
        evidence: Sequence[Evidence],
        claim_ids: Collection[uuid.UUID],
        item_ids: Collection[uuid.UUID],
        run_ids: Collection[uuid.UUID],
        now: dt.datetime,
        window: dt.timedelta,
        sender_team_id: uuid.UUID | None = None,
    ) -> tuple[Handoff, EntryDraft]:
        """A new proposed handoff; ``context`` holds the stored texts of the sections written
        (``Journal.store_text``)."""
        if sender.member_id is None:
            raise ValidationFailed(
                "A handoff is sent by a member or on a member's behalf.", errors=[("/", "no member")]
            )
        texts = tuple(context[name] for name in CONTEXT_FIELDS if name in context)
        stored: dict[str, uuid.UUID] = {}
        for text in texts:
            if text.text_id is None:
                raise ValueError("the context's texts are stored before the handoff is proposed")
            stored[text.field] = text.text_id
        expires_at = now + window
        reminder = now + REMINDER_EVERY
        handoff = cls(
            id=id,
            org_id=org_id,
            project_id=project_id,
            sender_kind=sender_kind,
            sender=sender,
            receiver=receiver,
            expires_at=expires_at,
            created_at=now,
            sender_team_id=sender_team_id,
            context=stored,
            evidence=tuple(evidence),
            claim_ids=tuple(_sorted(claim_ids)),
            item_ids=tuple(_sorted(item_ids)),
            run_ids=tuple(_sorted(run_ids)),
            next_reminder_at=reminder if reminder < expires_at else None,
        )
        entry = handoff._entry(
            "handoff.proposed",
            {
                "receiver_kind": receiver.kind.value,
                "receiver": receiver.ref_id,
                "claims": list(handoff.claim_ids),
                "items": list(handoff.item_ids),
                "runs": list(handoff.run_ids),
                "expires_at": expires_at,
            },
            texts=texts,
        )
        return handoff, entry

    # -- who ----------------------------------------------------------------------------------------------------

    def is_sender(self, member_id: uuid.UUID | None) -> bool:
        return member_id is not None and member_id == self.sender.member_id

    def is_receiver(self, member_id: uuid.UUID | None, *, team_ids: Collection[uuid.UUID]) -> bool:
        """The receiving member (of a session, an agent or "my next session"), or any member of a receiving team."""
        if member_id is None:
            return False
        if self.receiver.kind is ReceiverKind.TEAM:
            return self.receiver.team_id in team_ids
        return member_id == self.receiver.member_id

    @property
    def sender_session_id(self) -> uuid.UUID | None:
        return self.sender.session_id

    # -- transitions -------------------------------------------------------------------------------------------

    def acknowledge(self, *, by_member_id: uuid.UUID, now: dt.datetime) -> EntryDraft | None:
        """The receiver opened it: proposed → acknowledged; opening it again changes nothing."""
        if self.state is HandoffState.ACKNOWLEDGED:
            return None
        self._require("acknowledge")
        self.state = HandoffState.ACKNOWLEDGED
        self.acknowledged_at = now
        self.version += 1
        return self._entry("handoff.acknowledged", {"by": by_member_id})

    def accept(
        self,
        *,
        by_member_id: uuid.UUID,
        now: dt.datetime,
        session_id: uuid.UUID | None,
        new_claims: Sequence[uuid.UUID],
        parked_claims: Sequence[uuid.UUID],
        parked_until: dt.datetime | None,
    ) -> EntryDraft:
        """Accepted by the receiver (the first member of a receiving team to accept); ``session_id`` got the
        session-bound claims, and claims that parked lapse at ``parked_until`` (claims.md P10 step 5)."""
        if self.state is HandoffState.ACCEPTED:
            raise Conflict(
                ProblemType.ALREADY_ACCEPTED,
                "The handoff was already accepted.",
                extensions={_ACCEPTED_BY: str(self.decided_by_member_id)},
            )
        self._require("accept")
        self.state = HandoffState.ACCEPTED
        self.decided_at = now
        self.decided_by_member_id = by_member_id
        self.accepting_session_id = session_id
        self.claims_parked_until = parked_until if parked_claims else None
        self.next_reminder_at = None
        self.version += 1
        payload: dict[str, Any] = {"by": by_member_id, "session": session_id, "new_claims": _sorted(new_claims)}
        if parked_claims:
            payload["parked_claims"] = _sorted(parked_claims)
            payload["parked_until"] = self.claims_parked_until
        return self._entry("handoff.accepted", payload)

    @staticmethod
    def accepted_by(refusal: Conflict) -> uuid.UUID | None:
        """The member an ``already-accepted`` refusal names (the answer renders them as its ``holder``)."""
        value = refusal.extensions.get(_ACCEPTED_BY)
        return uuid.UUID(value) if isinstance(value, str) and value != "None" else None

    def decline(
        self,
        *,
        by_member_id: uuid.UUID,
        reason: TextField,
        now: dt.datetime,
        returned: Sequence[uuid.UUID],
        released: Sequence[uuid.UUID],
    ) -> EntryDraft:
        """Declined by the receiver with a stored reason; ``returned`` claims went back to the sender's live session,
        ``released`` ended (R35.7)."""
        self._require("decline")
        if reason.text_id is None:
            raise ValueError("a decline reason is stored before the handoff is declined")
        self.decline_reason_text_id = reason.text_id
        return self._end(HandoffState.DECLINED, now, by_member_id, returned, released, texts=(reason,))

    def withdraw(
        self,
        *,
        by_member_id: uuid.UUID,
        now: dt.datetime,
        returned: Sequence[uuid.UUID],
        released: Sequence[uuid.UUID],
    ) -> EntryDraft:
        """Withdrawn by the sender or an admin before acceptance (OQ-9)."""
        self._require("withdraw")
        return self._end(HandoffState.WITHDRAWN, now, by_member_id, returned, released)

    def expire(self, *, now: dt.datetime, returned: Sequence[uuid.UUID], released: Sequence[uuid.UUID]) -> EntryDraft:
        """The acceptance window ended with no answer (R35.3); ``released`` claims ended expired."""
        self._require("expire")
        return self._end(HandoffState.EXPIRED, now, None, returned, released)

    def release_claims(
        self,
        claim_ids: Collection[uuid.UUID],
        *,
        reason: str,
        device_id: uuid.UUID | None = None,
        token_id: uuid.UUID | None = None,
    ) -> EntryDraft | None:
        """A revocation released claims this pending handoff carried (D323, ADR 0052 decision 1): they leave what it
        carries, so an accept moves only the rest, and join the claims it released, which it still names for its
        receiver's count (D356); its version moves, while its state, items, runs and context stay. ``reason`` is the
        claims' ``device_lost`` with ``device_id`` or ``token_revoked`` with ``token_id``. None when it is no longer
        pending or carries none of them: an accept, a decline, a withdrawal or an expiry that committed first moved them
        (claims.md P13)."""
        gone = set(claim_ids) & set(self.claim_ids)
        if not self.state.pending or not gone:
            return None
        self.claim_ids = tuple(claim for claim in self.claim_ids if claim not in gone)
        self.released_claim_ids = tuple(_sorted({*self.released_claim_ids, *gone}))
        self.version += 1
        payload: dict[str, Any] = {"claims": _sorted(gone), "reason": reason}
        if device_id is not None:
            payload["device"] = device_id
        if token_id is not None:
            payload["token"] = token_id
        return self._entry("handoff.claims_released", payload)

    def dismiss(self, *, now: dt.datetime) -> None:
        """The receiver takes an accepted handoff out of their briefing (R35.8): their own view, so neither a new
        version nor a journal entry."""
        self._require("dismiss")
        if self.dismissed_at is None:
            self.dismissed_at = now

    def remind(self, *, now: dt.datetime) -> bool:
        """A reminder is due while pending (R35.4): True once per 4 hours, never after the window ends. Reminders
        are inbox items, not changes of the verified state, so the version stays."""
        if not self.state.pending or self.next_reminder_at is None or self.next_reminder_at > now:
            return False
        following = now + REMINDER_EVERY
        self.next_reminder_at = following if following < self.expires_at else None
        return True

    def in_briefing(self, now: dt.datetime) -> bool:
        """An accepted handoff's context is in the receiver's briefing for 7 days or until dismissed (R35.8)."""
        return (
            self.state is HandoffState.ACCEPTED
            and self.dismissed_at is None
            and self.decided_at is not None
            and now < self.decided_at + BRIEFING_FOR
        )

    # -- helpers ------------------------------------------------------------------------------------------------

    def _require(self, event: str) -> None:
        allowed = _ALLOWED[self.state]
        if event not in allowed:
            raise TransitionNotAllowed("handoff", self.state.value, event, allowed)

    def _end(
        self,
        state: HandoffState,
        now: dt.datetime,
        by_member_id: uuid.UUID | None,
        returned: Sequence[uuid.UUID],
        released: Sequence[uuid.UUID],
        *,
        texts: tuple[TextField, ...] = (),
    ) -> EntryDraft:
        self.state = state
        self.decided_at = now
        self.decided_by_member_id = by_member_id
        self.next_reminder_at = None
        self.version += 1
        return self._entry(
            f"handoff.{state.value}",
            {"returned_claims": _sorted(returned), "released_claims": _sorted(released)},
            texts=texts,
        )

    def verified(self) -> dict[str, Any]:
        """The handoff's verified fields (events.md "The verified state") at its current version."""
        return {
            "state": self.state.value,
            "sender_session": self.sender.session_id,
            "receiver_member": self.receiver.member_id,
            "receiver_team": self.receiver.team_id,
            "accepting_session": self.accepting_session_id,
            "claims": list(self.claim_ids),
            "items": list(self.item_ids),
            "claims_parked_until": self.claims_parked_until,
            "version": self.version,
        }

    def _entry(self, type_: str, payload: dict[str, Any], *, texts: tuple[TextField, ...] = ()) -> EntryDraft:
        return EntryDraft(type_, "handoff", self.id, {**payload, "after": self.verified()}, texts)


_ACCEPTED_BY: Final = "accepted_by_member"
