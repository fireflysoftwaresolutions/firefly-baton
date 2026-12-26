"""The handoffs context's commands and queries on pyfly's CQRS buses, shared by REST and MCP (R11.3).

Each message carries the caller's ``Principal`` first; its handler opens the unit of work and answers the contract's
``Handoff`` body (``application.bodies``), or ``HandoffPage`` for the list. A dismissal answers nothing (204).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from pyfly.cqrs import Command, Query

from baton_server.handoffs.application.services import HandoffFilter, HandoffSpec
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.principal import Principal

type Body = dict[str, Any]


@dataclass(frozen=True)
class CreateHandoff(Command[Body]):
    """createHandoff: carried claims follow its window (R35.5); ``accept_now`` accepts it at once (R35.10)."""

    principal: Principal
    spec: HandoffSpec


@dataclass(frozen=True)
class AcknowledgeHandoff(Command[Body]):
    principal: Principal
    handoff_id: uuid.UUID


@dataclass(frozen=True)
class AcceptHandoff(Command[Body]):
    """acceptHandoff: ``session_id`` is ``HandoffAccept.session``, the session that receives every carried claim."""

    principal: Principal
    handoff_id: uuid.UUID
    session_id: uuid.UUID | None = None
    park: bool = False


@dataclass(frozen=True)
class DeclineHandoff(Command[Body]):
    principal: Principal
    handoff_id: uuid.UUID
    reason: str


@dataclass(frozen=True)
class WithdrawHandoff(Command[Body]):
    principal: Principal
    handoff_id: uuid.UUID


@dataclass(frozen=True)
class DismissHandoff(Command[None]):
    principal: Principal
    handoff_id: uuid.UUID


@dataclass(frozen=True)
class GetHandoff(Query[Body]):
    principal: Principal
    handoff_id: uuid.UUID
    access_reason: str | None = None
    """``X-Baton-Access-Reason``: why a console admin or auditor reads another member's handoff (D135)."""
    moment: AsOf | None = None
    """Read the handoff as of a past moment (``as_of``, ADR 0036); None reads the present."""


@dataclass(frozen=True)
class ListHandoffs(Query[Body]):
    principal: Principal
    filter: HandoffFilter = field(default_factory=HandoffFilter)
    moment: AsOf | None = None
