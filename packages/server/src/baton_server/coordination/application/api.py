"""The coordination context's published interface: claims, checks, locks and the handoff and session-end effects
other contexts need (overview, "Context map": customer and supplier through ``coordination.api``)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass

from baton_server.coordination.application.claims import (
    CheckResult,
    ClaimResult,
    ClaimService,
    ClaimSpec,
    HeldToken,
    LostToken,
)
from baton_server.coordination.application.ports import ClaimFilter, ClaimReader, SessionLeases
from baton_server.coordination.domain.claims import Claim, ClaimState, Holder, LeaseClass, Mode, ResourceKind
from baton_server.coordination.domain.policy import CoordinationPolicy, Enforcement
from baton_server.coordination.domain.scope import Outcome, PathAnswer, PathCheck
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal

__all__ = [
    "CheckResult",
    "Claim",
    "ClaimFilter",
    "ClaimResult",
    "ClaimSpec",
    "ClaimState",
    "CoordinationApi",
    "CoordinationPolicy",
    "Enforcement",
    "HeldToken",
    "Holder",
    "ItemLockView",
    "LeaseClass",
    "LostToken",
    "Mode",
    "Outcome",
    "PathAnswer",
    "PathCheck",
    "ResourceKind",
    "SessionLeases",
]


@dataclass(frozen=True, slots=True)
class ItemLockView:
    claim_id: uuid.UUID
    item_id: uuid.UUID
    holder_member_id: uuid.UUID
    linked_branch: str | None
    lease_end: dt.datetime
    seconds_remaining: int

    @classmethod
    def of(cls, claim: Claim, now: dt.datetime) -> ItemLockView:
        if claim.item_id is None or claim.holder.member_id is None or claim.lease_end is None:
            raise ValueError("an item lock names its item, member and lease end")
        return cls(
            claim.id,
            claim.item_id,
            claim.holder.member_id,
            claim.linked_branch,
            claim.lease_end,
            claim.seconds_remaining(now),
        )


class CoordinationApi:
    def __init__(self, claims: ClaimService, reader: ClaimReader, clock: DatabaseClock) -> None:
        self.claims = claims
        self._reader = reader
        self._clock = clock

    # Work item locks (R24)
    async def lock_item(
        self, principal: Principal, *, item_id: uuid.UUID, project_id: uuid.UUID, branch: str | None
    ) -> ItemLockView:
        """Raises ``Conflict(ITEM_LOCKED)`` with the holder when another member holds it."""
        result = await self.claims.lock_item(principal, item_id=item_id, project_id=project_id, branch=branch)
        return ItemLockView.of(result.claim, result.decided_at or await self._clock.now())

    async def release_item_lock(self, principal: Principal, *, item_id: uuid.UUID, reason: str) -> bool:
        return await self.claims.release_item_lock(principal, item_id=item_id, reason=reason)

    async def item_locks(self, org_id: uuid.UUID, item_ids: Sequence[uuid.UUID]) -> Mapping[uuid.UUID, ItemLockView]:
        now = await self._clock.now()
        return {
            item_id: ItemLockView.of(claim, now)
            for item_id, claim in (await self.claims.item_locks(org_id, item_ids)).items()
        }

    # Session lifecycle (execution)
    async def end_session(
        self,
        org_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        reason: str,
        attribution: Attribution,
        first_batch: Callable[[dt.datetime], Awaitable[None]] | None = None,
    ) -> tuple[int, int]:
        return await self.claims.end_session(
            org_id, session_id, reason=reason, attribution=attribution, first_batch=first_batch
        )

    async def renew_locks_on_branch(self, principal: Principal, *, project_id: uuid.UUID, branch: str) -> int:
        return await self.claims.renew_locks_on_branch(principal, project_id=project_id, branch=branch)

    async def extend_by_move(
        self, principal: Principal, *, source_id: uuid.UUID, moves: Sequence[tuple[str, str]]
    ) -> list[uuid.UUID]:
        return await self.claims.extend_by_move(principal, source_id=source_id, moves=moves)

    # Handoffs (P10)
    async def carry(
        self, principal: Principal, claim_ids: Sequence[uuid.UUID], handoff_id: uuid.UUID, expires_at: dt.datetime
    ) -> list[Claim]:
        return await self.claims.carry(principal, claim_ids, handoff_id, expires_at)

    async def accept(
        self, principal: Principal, claim_ids: Sequence[uuid.UUID], handoff_id: uuid.UUID, *, receiver: Holder
    ) -> list[Claim]:
        return await self.claims.accept(
            principal, claim_ids, handoff_id, receiver=receiver, attribution=principal.attribution()
        )

    async def return_to_sender(
        self,
        org_id: uuid.UUID,
        claim_ids: Sequence[uuid.UUID],
        handoff_id: uuid.UUID,
        *,
        sender_live: bool,
        expired: bool,
        attribution: Attribution,
    ) -> list[Claim]:
        return await self.claims.return_to_sender(
            org_id, claim_ids, handoff_id, sender_live=sender_live, expired=expired, attribution=attribution
        )

    async def policy_for(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> CoordinationPolicy:
        """The project's effective coordination policy (organization defaults when there is no project)."""
        return await self.claims.policy_for(org_id, project_id)

    async def check(
        self,
        principal: Principal,
        *,
        source_id: uuid.UUID,
        branch: str | None,
        paths: Sequence[str],
        held_tokens: Sequence[HeldToken] = (),
        auto_claim: bool = False,
        mode: Mode | None = None,
    ) -> CheckResult:
        return await self.claims.check(
            principal,
            source_id=source_id,
            branch=branch,
            paths=paths,
            held_tokens=held_tokens,
            auto_claim=auto_claim,
            mode=mode,
        )

    # Reads
    async def claim(self, org_id: uuid.UUID, claim_id: uuid.UUID) -> Claim:
        claim = await self._reader.get(org_id, claim_id)
        if claim is None:
            raise NotFound("claim")
        return claim

    async def claims_of(self, org_id: uuid.UUID, claim_filter: ClaimFilter, page: PageRequest) -> Page[Claim]:
        return await self._reader.list(org_id, claim_filter, page)
