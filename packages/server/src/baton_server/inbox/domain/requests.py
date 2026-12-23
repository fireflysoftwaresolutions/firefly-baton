"""Requests between members (R37.2, R37.7): ask a question, a review, an approval or a handoff.

States open, answered, declined, expired, withdrawn; a due time (24 hours by default, from policy). The addressee
answers or declines (any member of an addressed team, an agent on its member's behalf), except that an approval is
answered only by its person; the sender withdraws; the sweeper expires a request past its due time.

A run step's approval request (D115, subject ``step:<stp_ id>``) is opened and withdrawn by baton itself: its answer
approves or rejects (a rejection needs a reason of 10 to 2,000 characters, R37.10), counts as the person's only from
their own chat or Cowork session through the host-confirmed tool (ADR 0043), and it never expires while its step runs.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from pyfly.domain import AggregateRoot, ValueObject

from baton_protocol.canonical import format_time
from baton_protocol.problems import ProblemType
from baton_server.inbox.domain.events import (
    Decider,
    DeciderBasis,
    PassedOver,
    PassReason,
    TakeFor,
    choose_decider,
)
from baton_server.inbox.domain.values import require_reason
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import (
    Conflict,
    Forbidden,
    PersonRequired,
    TransitionNotAllowed,
    ValidationFailed,
)
from baton_server.shared.kernel.events import DomainEvent, TextField

TEXT_LIMIT: Final = 10_000
SUBJECT_LIMIT: Final = 300
STEP_SUBJECT: Final = "step:"
STEP_TEXT_LIMIT: Final = 2_000
REJECTION_MINIMUM: Final = 10


class RequestKind(StrEnum):
    QUESTION = "question"
    REVIEW = "review"
    APPROVAL = "approval"
    HANDOFF = "handoff"
    TAKE = "take"


TAKE_REASON_MINIMUM: Final = 10
TAKE_REASON_MAXIMUM: Final = 500


class RequestState(StrEnum):
    OPEN = "open"
    ANSWERED = "answered"
    DECLINED = "declined"
    EXPIRED = "expired"
    WITHDRAWN = "withdrawn"


@dataclass(frozen=True, slots=True)
class Addressee(ValueObject):
    """Exactly one of a member, a team or an agent."""

    member_id: uuid.UUID | None = None
    team_id: uuid.UUID | None = None
    agent_id: uuid.UUID | None = None

    def __post_init__(self) -> None:
        if sum(value is not None for value in (self.member_id, self.team_id, self.agent_id)) != 1:
            raise ValidationFailed(
                "Address a request to exactly one of to_member, to_team or to_agent.", errors=[("/to_member", "one")]
            )

    @property
    def kind(self) -> str:
        return "member" if self.member_id else "team" if self.team_id else "agent"

    @property
    def id(self) -> uuid.UUID:
        target = self.member_id or self.team_id or self.agent_id
        if target is None:
            raise ValueError("an addressee names someone")
        return target


@dataclass(slots=True, eq=False)
class Request(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    kind: RequestKind
    project_id: uuid.UUID | None
    subject_ref: str | None
    sender: Attribution
    """Who asked, whole (data-model.md, "Attribution columns"): the request's ``from``."""
    to: Addressee
    text: TextField
    due_at: dt.datetime
    created_at: dt.datetime
    state: RequestState = RequestState.OPEN
    answered_by: Attribution | None = None
    """Who answered or declined, whole."""
    answer_text: TextField | None = None
    answered_at: dt.datetime | None = None
    version: int = 1
    take_for: TakeFor | None = None
    """A take request's: who the work is asked for (D139)."""
    decider_basis: DeciderBasis | None = None
    passed_over: tuple[PassedOver, ...] = ()
    accepted: bool | None = None
    """A take request's answer: accepted (assigned through the rule) or declined."""

    @property
    def is_take(self) -> bool:
        return self.kind is RequestKind.TAKE

    @property
    def from_member_id(self) -> uuid.UUID:
        member = self.sender.member_id
        if member is None:
            raise ValueError("a request is sent by a member")
        return member

    @property
    def from_session_id(self) -> uuid.UUID | None:
        return self.sender.session_id

    @property
    def from_agent_id(self) -> uuid.UUID | None:
        return self.sender.agent_id

    @property
    def waiting_since(self) -> dt.datetime | None:
        """Since when its sender waits on the addressee (D196): an open handoff request, asked of the addressee's
        claims, waits from its creation; nobody waits on any other request."""
        return self.created_at if self.kind is RequestKind.HANDOFF and self.state is RequestState.OPEN else None

    @property
    def is_step_approval(self) -> bool:
        """An approval request baton opened for a run step (D115)."""
        return self.kind is RequestKind.APPROVAL and (self.subject_ref or "").startswith(STEP_SUBJECT)

    @property
    def answered_by_member_id(self) -> uuid.UUID | None:
        return self.answered_by.member_id if self.answered_by is not None else None

    @property
    def answered_by_agent_id(self) -> uuid.UUID | None:
        return self.answered_by.agent_id if self.answered_by is not None else None

    @classmethod
    def send(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        kind: RequestKind | str,
        project_id: uuid.UUID | None,
        subject_ref: str | None,
        sender: Attribution,
        to: Addressee,
        text: TextField,
        due_at: dt.datetime,
        now: dt.datetime,
    ) -> tuple[Request, list[DomainEvent]]:
        if sender.member_id is None:
            raise Forbidden("A member, or an agent on its member's behalf, sends a request.")
        if not 1 <= len(text.text) <= TEXT_LIMIT:
            raise ValidationFailed("A request is 1 to 10,000 characters.", errors=[("/text", "length")])
        if subject_ref is not None and len(subject_ref) > SUBJECT_LIMIT:
            raise ValidationFailed("A subject is at most 300 characters.", errors=[("/subject", "length")])
        if due_at <= now:
            raise ValidationFailed("A request is due in the future.", errors=[("/due_hours", "past")])
        request = cls(
            id,
            org_id,
            RequestKind(kind),
            project_id,
            subject_ref,
            sender,
            to,
            text,
            due_at,
            now,
        )
        payload: dict[str, Any] = {
            "kind": request.kind.value,
            "to_kind": to.kind,
            "to": str(to.id),
            "subject_ref": subject_ref,
            "due_at": format_time(due_at),
        }
        return request, [DomainEvent("request.sent", "request", id, payload, (text,))]

    @classmethod
    def ask_take(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        project_id: uuid.UUID | None,
        unit: str,
        sender: Attribution,
        decider: uuid.UUID,
        basis: DeciderBasis,
        take_for: TakeFor,
        text: TextField,
        due_at: dt.datetime,
        now: dt.datetime,
        passed_over: tuple[PassedOver, ...] = (),
    ) -> tuple[Request, list[DomainEvent]]:
        """A take request (D139, R56.2): baton addresses it to the decider it chose; the requester's note is its
        text. ``unit`` is ``item:<id>`` or ``step:<stp_ id>``."""
        if sender.member_id is None:
            raise Forbidden("A member, or an agent on its member's behalf, asks to take work.")
        if take_for is TakeFor.AGENT and sender.agent_id is None:
            raise ValidationFailed("Only an agent asks for work for itself.", errors=[("/for", "not an agent")])
        if not 1 <= len(text.text) <= TEXT_LIMIT:
            raise ValidationFailed("A request is 1 to 10,000 characters.", errors=[("/note", "length")])
        request = cls(
            id,
            org_id,
            RequestKind.TAKE,
            project_id,
            unit,
            sender,
            Addressee(member_id=decider),
            text,
            due_at,
            now,
            take_for=take_for,
            decider_basis=basis,
            passed_over=passed_over,
        )
        payload: dict[str, Any] = {
            "kind": RequestKind.TAKE.value,
            "unit": unit,
            "for": take_for.value,
            "decider_basis": basis.value,
            "to_kind": "member",
            "to": str(decider),
            "subject_ref": unit,
            "due_at": format_time(due_at),
        }
        return request, [DomainEvent("request.sent", "request", id, payload, (text,))]

    def _require_take_decider(self, by: Attribution, *, as_person: bool) -> None:
        if not self.is_take:
            raise TransitionNotAllowed("request", self.kind.value, "accept", [])
        if by.member_id is None or by.member_id != self.to.member_id:
            raise Conflict(
                ProblemType.TRANSITION_NOT_ALLOWED,
                "This take request is now with another decider; only the current decider answers it.",
            )
        if not as_person:
            raise PersonRequired(
                "A take request is answered by its decider, not an agent; your person answers it.",
                console_path="/inbox",
            )

    def accept_take(
        self, note: TextField | None, *, by: Attribution, as_person: bool, now: dt.datetime
    ) -> list[DomainEvent]:
        """The decider accepts: the work is assigned through the rule with this request as its reason."""
        self._require_open("answer")
        self._require_take_decider(by, as_person=as_person)
        self.state = RequestState.ANSWERED
        self.accepted = True
        self.answer_text = note if note is not None and note.text else None
        self.answered_by = by
        self.answered_at = now
        self.version += 1
        texts = (self.answer_text,) if self.answer_text is not None else ()
        payload = {"by": str(by.member_id) if by.member_id else None, "accepted": True}
        return [DomainEvent("request.answered", "request", self.id, payload, texts)]

    def decline_take(
        self, reason: TextField | None, *, by: Attribution, as_person: bool, now: dt.datetime
    ) -> list[DomainEvent]:
        """The decider declines with a reason of 10 to 500 characters (R56.4)."""
        self._require_open("decline")
        self._require_take_decider(by, as_person=as_person)
        why = require_reason(reason, minimum=TAKE_REASON_MINIMUM)
        if len(why.text) > TAKE_REASON_MAXIMUM:
            raise ValidationFailed("A reason has at most 500 characters.", errors=[("/reason", "at most 500")])
        self.state = RequestState.DECLINED
        self.accepted = False
        self.answer_text = why
        self.answered_by = by
        self.answered_at = now
        self.version += 1
        payload = {"by": str(by.member_id) if by.member_id else None, "accepted": False}
        return [DomainEvent("request.declined", "request", self.id, payload, (why,))]

    def pass_on(self, to: uuid.UUID, passed: PassedOver, *, basis: DeciderBasis) -> list[DomainEvent]:
        """baton passes an open take request on when its decider goes away or loses the role (R56.3)."""
        self._require_open("pass")
        if not self.is_take:
            raise TransitionNotAllowed("request", self.kind.value, "pass", [])
        previous = self.to.id
        self.to = Addressee(member_id=to)
        self.decider_basis = basis
        self.passed_over = (*self.passed_over, passed)
        self.version += 1
        payload = {"from": str(previous), "to": str(to), "reason": passed.reason.value}
        return [DomainEvent("request.passed", "request", self.id, payload)]

    def _require_open(self, event: str) -> None:
        if self.state is not RequestState.OPEN:
            raise TransitionNotAllowed("request", self.state.value, event, [])

    def _require_addressee(self, by: Attribution, in_team: bool, *, as_person: bool) -> None:
        """Only the addressee answers; an approval only as its person (``as_person``: the caller's channel is not
        an agent's, which the caller reads from the principal, since a device token names no agent)."""
        if self.to.member_id is not None:
            allowed = by.member_id == self.to.member_id
        elif self.to.team_id is not None:
            allowed = in_team
        else:
            allowed = by.agent_id == self.to.agent_id
        if not allowed:
            raise Forbidden("Only the addressee answers or declines a request.")
        if self.kind is RequestKind.APPROVAL and not as_person:
            raise PersonRequired(
                "An approval is answered only by its person, never by an agent (R37.7).", console_path="/inbox"
            )

    def answer(
        self,
        text: TextField,
        *,
        by: Attribution,
        in_team: bool,
        as_person: bool,
        now: dt.datetime,
    ) -> list[DomainEvent]:
        self._require_open("answer")
        self._require_addressee(by, in_team, as_person=as_person)
        if not 1 <= len(text.text) <= TEXT_LIMIT:
            raise ValidationFailed("An answer is 1 to 10,000 characters.", errors=[("/text", "length")])
        return self._close(RequestState.ANSWERED, text, by, now)

    def decline(
        self,
        reason: TextField | None,
        *,
        by: Attribution,
        in_team: bool,
        as_person: bool,
        now: dt.datetime,
    ) -> list[DomainEvent]:
        self._require_open("decline")
        self._require_addressee(by, in_team, as_person=as_person)
        why = require_reason(reason, minimum=1)
        return self._close(RequestState.DECLINED, why, by, now)

    def answer_approval(
        self, text: TextField | None, *, approve: bool, by: Attribution, as_person: bool, now: dt.datetime
    ) -> list[DomainEvent]:
        """A step approval's answer: by its person, or their agent through the host-confirmed tool (``as_person``);
        the note is optional when approving, the reason of 10 to 2,000 characters is required when rejecting."""
        self._require_open("answer")
        if self.to.member_id is None or by.member_id != self.to.member_id:
            raise Forbidden("Only the approver this request names answers it.")
        if not as_person:
            raise PersonRequired(
                "An approval is answered only by its person, never by an agent (R37.7).", console_path="/inbox"
            )
        if text is not None and len(text.text) > STEP_TEXT_LIMIT:
            raise ValidationFailed("A step approval's text is at most 2,000 characters.", errors=[("/text", "length")])
        if not approve:
            text = require_reason(text, minimum=REJECTION_MINIMUM, pointer="/text")
        self.state = RequestState.ANSWERED
        self.answer_text = text if text is not None and text.text else None
        self.answered_by = by
        self.answered_at = now
        self.version += 1
        texts = (self.answer_text,) if self.answer_text is not None else ()
        payload = {"by": str(by.member_id) if by.member_id else None}
        return [DomainEvent("request.answered", "request", self.id, payload, texts)]

    def withdraw_by_baton(self, reason: str) -> list[DomainEvent]:
        """baton withdraws a step approval request: the step has its approvals or left running, or the approver no
        longer holds the role (``request.withdrawn.reason``, D123)."""
        self._require_open("withdraw")
        self.state = RequestState.WITHDRAWN
        self.version += 1
        return [DomainEvent("request.withdrawn", "request", self.id, {"by": None, "reason": reason})]

    def withdraw(self, *, by_member_id: uuid.UUID | None) -> list[DomainEvent]:
        self._require_open("withdraw")
        if by_member_id != self.from_member_id:
            raise Forbidden("Only the sender withdraws a request.")
        self.state = RequestState.WITHDRAWN
        self.version += 1
        return [DomainEvent("request.withdrawn", "request", self.id, {"by": str(by_member_id)})]

    def expire(self, now: dt.datetime) -> list[DomainEvent]:
        """Past its due time an open request expires; a step approval request stays open while its step runs, and
        the sweeper asks the step first (R37.12)."""
        if self.state is not RequestState.OPEN or now < self.due_at or self.is_step_approval:
            return []
        self.state = RequestState.EXPIRED
        self.version += 1
        return [DomainEvent("request.expired", "request", self.id, {"by": None})]

    def _close(
        self,
        state: RequestState,
        text: TextField,
        by: Attribution,
        now: dt.datetime,
    ) -> list[DomainEvent]:
        self.state = state
        self.answer_text = text
        self.answered_by = by
        self.answered_at = now
        self.version += 1
        event_type = "request.answered" if state is RequestState.ANSWERED else "request.declined"
        payload = {"by": str(by.member_id) if by.member_id else None}
        return [DomainEvent(event_type, "request", self.id, payload, (text,))]


__all__ = [
    "Addressee",
    "Decider",
    "DeciderBasis",
    "PassReason",
    "PassedOver",
    "Request",
    "RequestKind",
    "RequestState",
    "TakeFor",
    "choose_decider",
]
