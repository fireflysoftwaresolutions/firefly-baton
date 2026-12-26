"""The inbox's commands and queries on pyfly's buses, shared by REST and MCP (R11.3).

Each carries the caller first, ids already decoded from their TypeIDs; each answers the contract's body
(``bodies.py``), so a REST answer and an MCP tool's structured content are the same object.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from pyfly.cqrs import Command, Query

from baton_server.journal.application.api import AsOf
from baton_server.ledger.application.api import EvidenceKind
from baton_server.shared.kernel.principal import Principal

type Body = dict[str, Any]


@dataclass(frozen=True)
class CreateRequest(Command[Body]):
    principal: Principal
    kind: str
    text: str
    to_member_id: uuid.UUID | None = None
    to_team_id: uuid.UUID | None = None
    to_agent_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    subject: str | None = None
    due_hours: int | None = None
    session_id: uuid.UUID | None = None


@dataclass(frozen=True)
class AnswerRequest(Command[Body]):
    principal: Principal
    request_id: uuid.UUID
    text: str | None
    approve: bool | None = None
    evidence: tuple[uuid.UUID, ...] = field(default_factory=tuple[uuid.UUID, ...])
    evidence_kind: EvidenceKind = EvidenceKind.CHECK
    """``result`` when ``evidence`` names results (a run step that requires no check, D124)."""
    confirmed_tool: bool = False
    """Sent through a host-confirmed tool: ``baton_step_approve``, or ``baton_take_answer`` (ADR 0043, ADR 0044)."""
    session_is_own_chat: bool = False
    """The calling session is the approver's own chat or Cowork session."""
    accept: bool | None = None
    """A take request's answer: true accepts it (R56.4)."""
    session_id: uuid.UUID | None = None
    """The caller's own session the answer is made from, when its token names none (a chat at ``/mcp``): a step
    approval records it as the approver's session."""


@dataclass(frozen=True)
class DeclineRequest(Command[Body]):
    principal: Principal
    request_id: uuid.UUID
    reason: str
    confirmed_tool: bool = False
    """A take request declined through the host-confirmed ``baton_take_answer``."""
    session_is_own_chat: bool = False


@dataclass(frozen=True)
class WithdrawRequest(Command[Body]):
    principal: Principal
    request_id: uuid.UUID


@dataclass(frozen=True)
class MarkInboxDone(Command[None]):
    principal: Principal
    item_id: uuid.UUID


@dataclass(frozen=True)
class TakeInboxItem(Command[Body]):
    principal: Principal
    item_id: uuid.UUID
    for_person: bool = False
    """An agent takes a team's work for its person instead of itself (``TakeInboxItem.for``, D151)."""


@dataclass(frozen=True)
class GetRequest(Query[Body]):
    principal: Principal
    request_id: uuid.UUID
    moment: AsOf | None = None


@dataclass(frozen=True)
class ListRequests(Query[Body]):
    principal: Principal
    limit: int | None = None
    cursor: str | None = None
    direction: str | None = None
    state: str | None = None
    project_id: uuid.UUID | None = None
    moment: AsOf | None = None


@dataclass(frozen=True)
class ListInbox(Query[Body]):
    principal: Principal
    limit: int | None = None
    cursor: str | None = None
    done: bool | None = None
    kind: str | None = None
    project_id: uuid.UUID | None = None
