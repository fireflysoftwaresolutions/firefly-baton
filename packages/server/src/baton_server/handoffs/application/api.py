"""The handoffs context's published interface (layout.md rule 3), in the caller's unit of work: what a session's
briefing shows of handoffs (R29.4, R35.4, R35.8) as the contract's ``Handoff`` bodies, and the acknowledgement a
briefing shown to the receiver records (the state machine's "briefing shown")."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Sequence
from typing import Any

from pyfly.container import service

from baton_server.handoffs.application.bodies import HandoffBodies
from baton_server.handoffs.application.services import HandoffService
from baton_server.handoffs.domain.events import HandoffAccepted
from baton_server.handoffs.domain.handoffs import Handoff
from baton_server.shared.kernel.principal import Principal

__all__ = ["Handoff", "HandoffAccepted", "HandoffsApi"]


@service
class HandoffsApi:
    def __init__(self, handoffs: HandoffService, bodies: HandoffBodies) -> None:
        self._handoffs = handoffs
        self._bodies = bodies

    async def pending(
        self, principal: Principal, project_id: uuid.UUID | None, *, limit: int = 5
    ) -> tuple[list[dict[str, Any]], bool]:
        """The pending handoffs the caller (or one of its teams) receives in the project, newest first: at most
        ``limit`` bodies, and whether there are more (the briefing's first line names the first one)."""
        found = await self._handoffs.pending_for(principal, project_id, limit + 1)
        return await self._bodies.handoffs(principal, found[:limit]), len(found) > limit

    async def accepted(self, principal: Principal, project_id: uuid.UUID, *, limit: int = 5) -> list[dict[str, Any]]:
        """Handoffs the caller accepted in the project within 7 days and has not dismissed (R35.8)."""
        return await self._bodies.handoffs(principal, await self._handoffs.accepted_for(principal, project_id, limit))

    async def since(
        self,
        principal: Principal,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        member_id: uuid.UUID | None = None,
    ) -> list[Handoff]:
        """The handoffs of a period for the standup (R31.2), newest first: every member's for an admin in the
        console, else the caller's own member's (``HandoffService.since``)."""
        return await self._handoffs.since(principal, since, project_ids, member_id)

    async def acknowledge_shown(self, principal: Principal, handoff_ids: Sequence[uuid.UUID]) -> None:
        """A briefing showed these pending handoffs to their receiver: each proposed one becomes acknowledged."""
        for handoff_id in dict.fromkeys(handoff_ids):
            await self._handoffs.acknowledge(principal, handoff_id)
