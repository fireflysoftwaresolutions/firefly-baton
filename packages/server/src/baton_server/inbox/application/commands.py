"""The inbox's commands and queries on pyfly's buses, shared by REST and MCP (R11.3).

Each carries the caller first, ids already decoded from their TypeIDs; each answers the contract's body
(``bodies.py``), so a REST answer and an MCP tool's structured content are the same object.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from pyfly.cqrs import Command, Query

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
    text: str
    approve: bool | None = None
    evidence: tuple[uuid.UUID, ...] = field(default_factory=tuple[uuid.UUID, ...])


@dataclass(frozen=True)
class DeclineRequest(Command[Body]):
    principal: Principal
    request_id: uuid.UUID
    reason: str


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


@dataclass(frozen=True)
class GetRequest(Query[Body]):
    principal: Principal
    request_id: uuid.UUID


@dataclass(frozen=True)
class ListRequests(Query[Body]):
    principal: Principal
    limit: int | None = None
    cursor: str | None = None
    direction: str | None = None
    state: str | None = None
    project_id: uuid.UUID | None = None


@dataclass(frozen=True)
class ListInbox(Query[Body]):
    principal: Principal
    limit: int | None = None
    cursor: str | None = None
    done: bool | None = None
    kind: str | None = None
    project_id: uuid.UUID | None = None
