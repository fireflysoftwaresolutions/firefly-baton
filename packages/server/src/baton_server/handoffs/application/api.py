"""The handoffs context's published interface (layout.md rule 3), in the caller's unit of work: what a session's
briefing shows of handoffs (R29.4, R35.4, R35.8) as the contract's ``Handoff`` bodies, the acknowledgement a
briefing shown to the receiver records (the state machine's "briefing shown"), and the one handoff of the open work
of a member who can no longer work in some projects, built in that change's unit from identity's
``TeamMemberRemoved``, ``TeamMemberLowered`` and ``MemberDeactivated`` and portfolio's ``ProjectTeamChanged`` and
``ProjectWorkRightLost`` (R59.4, D146, D200, D201, UC-22)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Sequence
from typing import Any

from pyfly.container import service
from pyfly.context.events import app_event_listener

from baton_server.coordination.domain.events import CarriedClaimsReleased
from baton_server.handoffs.application.bodies import HandoffBodies
from baton_server.handoffs.application.services import HandoffService
from baton_server.handoffs.domain.events import HandoffAccepted
from baton_server.handoffs.domain.handoffs import Handoff
from baton_server.identity.domain.events import MemberDeactivated, TeamMemberLowered, TeamMemberRemoved
from baton_server.journal.application.api import AsOf
from baton_server.portfolio.domain.events import ProjectTeamChanged, ProjectWorkRightLost
from baton_server.shared.kernel.principal import Principal, Scope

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
        *,
        moment: AsOf | None = None,
    ) -> list[Handoff]:
        """The handoffs of a period for the standup (R31.2), newest first: every member's for an admin in the
        console, else the caller's own member's (``HandoffService.since``); as of ``moment``, as they stood then."""
        return await self._handoffs.since(principal, since, project_ids, member_id, moment=moment)

    async def acknowledge_shown(self, principal: Principal, handoff_ids: Sequence[uuid.UUID]) -> None:
        """A briefing showed these pending handoffs to their receiver: each proposed one becomes acknowledged. A token
        that may not act on handoffs (no ``handoffs`` scope) acknowledges none, so its session start goes on."""
        if not principal.has_scope(Scope.HANDOFFS):
            return
        for handoff_id in dict.fromkeys(handoff_ids):
            await self._handoffs.acknowledge(principal, handoff_id)

    @app_event_listener
    async def on_carried_claims_released(self, fact: CarriedClaimsReleased) -> None:
        """A revoked device or token released claims a pending handoff carried (D323), in the revocation's unit with
        their scopes still locked: the handoff loses them and journals it, and its receivers hear which (D340)."""
        await self._handoffs.release_claims(
            fact.org_id,
            fact.handoff_id,
            list(zip(fact.claim_ids, fact.resources, strict=True)),
            reason=fact.reason,
            device_id=fact.device_id,
            token_id=fact.token_id,
            lost=fact.lost,
        )

    @app_event_listener
    async def on_team_member_removed(self, fact: TeamMemberRemoved) -> None:
        """A member left a team: their open work in its projects, where they keep no other role, moves to
        ``work_to`` as the handoff the removal journaled."""
        await self._handoffs.hand_over_removed(
            fact.org_id,
            member_id=fact.member_id,
            receiver_id=fact.work_to,
            handoff_id=fact.handoff_id,
            project_ids=fact.project_ids,
            end_sessions=False,
        )

    @app_event_listener
    async def on_team_member_lowered(self, fact: TeamMemberLowered) -> None:
        """A lead or member became a viewer of a team (D200): their open work in its projects, where they keep no
        right to work, moves to ``work_to`` as the handoff the change journaled; moving any needs its reason."""
        await self._handoffs.hand_over_removed(
            fact.org_id,
            member_id=fact.member_id,
            receiver_id=fact.work_to,
            handoff_id=fact.handoff_id,
            project_ids=fact.project_ids,
            end_sessions=False,
            reason_given=fact.reason_given,
        )

    @app_event_listener
    async def on_project_work_right_lost(self, fact: ProjectWorkRightLost) -> None:
        """A grant was revoked or lowered to viewer and left the member no right to work in the project (D201): their
        open work there moves to ``work_to`` as the handoff the grant change journaled, as a removal's does."""
        await self._handoffs.hand_over_removed(
            fact.org_id,
            member_id=fact.member_id,
            receiver_id=fact.work_to,
            handoff_id=fact.handoff_id,
            project_ids=(fact.project_id,),
            end_sessions=False,
        )

    @app_event_listener
    async def on_project_team_changed(self, fact: ProjectTeamChanged) -> None:
        """A project moved to another team (R58.3, D146): each person who holds no role in it any more hands their
        open work there to ``work_to``, as the handoff the move journaled for them."""
        for member_id, handoff_id in fact.leaving:
            await self._handoffs.hand_over_removed(
                fact.org_id,
                member_id=member_id,
                receiver_id=fact.work_to,
                handoff_id=handoff_id,
                project_ids=(fact.project_id,),
                end_sessions=False,
            )

    @app_event_listener
    async def on_member_deactivated(self, fact: MemberDeactivated) -> None:
        """A member was deactivated: all their open work moves to the successor as the handoff the deactivation
        journaled, then their sessions end."""
        await self._handoffs.hand_over_removed(
            fact.org_id,
            member_id=fact.member_id,
            receiver_id=fact.successor_id,
            handoff_id=fact.handoff_id,
            project_ids=None,
            end_sessions=True,
            receiver_field="/successor",
        )
