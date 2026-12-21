"""Requests between members (R37.2, R37.7): ask a question, a review, an approval or a handoff.

States open, answered, declined, expired, withdrawn; a due time (24 hours by default, from policy). The addressee
answers or declines (any member of an addressed team, an agent on its member's behalf), except that an approval is
answered only by its person; the sender withdraws; the sweeper expires a request past its due time.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from pyfly.domain import AggregateRoot, ValueObject

from baton_protocol.canonical import format_time
from baton_server.inbox.domain.values import require_reason
from baton_server.shared.kernel.errors import Forbidden, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent, TextField

TEXT_LIMIT: Final = 10_000
SUBJECT_LIMIT: Final = 300


class RequestKind(StrEnum):
    QUESTION = "question"
    REVIEW = "review"
    APPROVAL = "approval"
    HANDOFF = "handoff"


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
    from_member_id: uuid.UUID
    from_session_id: uuid.UUID | None
    from_agent_id: uuid.UUID | None
    to: Addressee
    text: TextField
    due_at: dt.datetime
    created_at: dt.datetime
    state: RequestState = RequestState.OPEN
    answered_by_member_id: uuid.UUID | None = None
    answered_by_agent_id: uuid.UUID | None = None
    answer_text: TextField | None = None
    answered_at: dt.datetime | None = None
    version: int = 1

    @classmethod
    def send(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        kind: RequestKind | str,
        project_id: uuid.UUID | None,
        subject_ref: str | None,
        from_member_id: uuid.UUID,
        from_session_id: uuid.UUID | None,
        from_agent_id: uuid.UUID | None,
        to: Addressee,
        text: TextField,
        due_at: dt.datetime,
        now: dt.datetime,
    ) -> tuple[Request, list[DomainEvent]]:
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
            from_member_id,
            from_session_id,
            from_agent_id,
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

    def _require_open(self, event: str) -> None:
        if self.state is not RequestState.OPEN:
            raise TransitionNotAllowed("request", self.state.value, event, [])

    def _require_addressee(self, by_member_id: uuid.UUID | None, by_agent_id: uuid.UUID | None, in_team: bool) -> None:
        if self.to.member_id is not None:
            allowed = by_member_id == self.to.member_id
        elif self.to.team_id is not None:
            allowed = in_team
        else:
            allowed = by_agent_id == self.to.agent_id
        if not allowed:
            raise Forbidden("Only the addressee answers or declines a request.")
        if self.kind is RequestKind.APPROVAL and by_agent_id is not None:
            raise Forbidden("An approval is answered only by its person, never by an agent (R37.7).")

    def answer(
        self,
        text: TextField,
        *,
        by_member_id: uuid.UUID | None,
        by_agent_id: uuid.UUID | None,
        in_team: bool,
        now: dt.datetime,
    ) -> list[DomainEvent]:
        self._require_open("answer")
        self._require_addressee(by_member_id, by_agent_id, in_team)
        if not 1 <= len(text.text) <= TEXT_LIMIT:
            raise ValidationFailed("An answer is 1 to 10,000 characters.", errors=[("/text", "length")])
        return self._close(RequestState.ANSWERED, text, by_member_id, by_agent_id, now)

    def decline(
        self,
        reason: TextField | None,
        *,
        by_member_id: uuid.UUID | None,
        by_agent_id: uuid.UUID | None,
        in_team: bool,
        now: dt.datetime,
    ) -> list[DomainEvent]:
        self._require_open("decline")
        self._require_addressee(by_member_id, by_agent_id, in_team)
        why = require_reason(reason, minimum=1)
        return self._close(RequestState.DECLINED, why, by_member_id, by_agent_id, now)

    def withdraw(self, *, by_member_id: uuid.UUID | None) -> list[DomainEvent]:
        self._require_open("withdraw")
        if by_member_id != self.from_member_id:
            raise Forbidden("Only the sender withdraws a request.")
        self.state = RequestState.WITHDRAWN
        self.version += 1
        return [DomainEvent("request.withdrawn", "request", self.id, {"by": str(by_member_id)})]

    def expire(self, now: dt.datetime) -> list[DomainEvent]:
        if self.state is not RequestState.OPEN or now < self.due_at:
            return []
        self.state = RequestState.EXPIRED
        self.version += 1
        return [DomainEvent("request.expired", "request", self.id, {"by": None})]

    def _close(
        self,
        state: RequestState,
        text: TextField,
        by_member_id: uuid.UUID | None,
        by_agent_id: uuid.UUID | None,
        now: dt.datetime,
    ) -> list[DomainEvent]:
        self.state = state
        self.answer_text = text
        self.answered_by_member_id = by_member_id
        self.answered_by_agent_id = by_agent_id
        self.answered_at = now
        self.version += 1
        event_type = "request.answered" if state is RequestState.ANSWERED else "request.declined"
        payload = {"by": str(by_member_id) if by_member_id else None}
        return [DomainEvent(event_type, "request", self.id, payload, (text,))]
