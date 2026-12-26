"""The coordination context's published interface: claims, checks, locks, and the handoff, session start and
session end effects other contexts need (overview, "Context map": customer and supplier through
``coordination.api``). ``CoordinationApi`` is a pyfly ``@service``; its methods run in the caller's unit of work,
except those whose documentation says to call them outside any unit: they open their own.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Awaitable, Callable, Collection, Coroutine, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pyfly.container import Provider, service
from pyfly.data.transaction import Isolation, TransactionTemplate
from pyfly.logging import get_logger

from baton_protocol.paths import covers
from baton_server.coordination.application.bodies import claim_body, conflict_body
from baton_server.coordination.application.claims import (
    VIEWER_REFUSAL,
    Acceptance,
    AdoptingSession,
    Adoption,
    CheckResult,
    ClaimResult,
    ClaimService,
    ClaimSpec,
    HeldToken,
    LockRenewals,
    LostToken,
    MemberHandover,
)
from baton_server.coordination.application.ports import (
    ClaimCounts,
    ClaimFilter,
    ClaimHistory,
    ClaimReader,
    HandoffReceivers,
    MemberClaims,
    SessionHolder,
    SessionLeases,
)
from baton_server.coordination.application.views import (
    ClaimViews,
    ConflictView,
    WaitingQueue,
    queue_length,
    require_history,
    waiting_by_scope,
)
from baton_server.coordination.application.visibility import readable
from baton_server.coordination.domain.claims import (
    Claim,
    ClaimEnforcement,
    ClaimState,
    Holder,
    LeaseClass,
    LockCause,
    Mode,
    ResourceKind,
)
from baton_server.coordination.domain.events import ItemLockExpiring, ItemLockRenewed
from baton_server.coordination.domain.policy import (
    MAX_PATHS_PER_CHECK,
    MAX_PATTERNS,
    MAX_WAITERS,
    CoordinationPolicy,
    Enforcement,
)
from baton_server.coordination.domain.scope import Outcome, PathAnswer, PathCheck, branch_key_of
from baton_server.coordination.domain.targets import SessionTarget
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.retryable import retry_transient

__all__ = [
    "MAX_PATHS_PER_CHECK",
    "MAX_PATTERNS",
    "MAX_WAITERS",
    "VIEWER_REFUSAL",
    "Acceptance",
    "AdoptingSession",
    "Adoption",
    "CheckResult",
    "Claim",
    "ClaimEnforcement",
    "ClaimFilter",
    "ClaimResult",
    "ClaimSpec",
    "ClaimState",
    "CoordinationApi",
    "CoordinationPolicy",
    "Enforcement",
    "HandoffReceivers",
    "HeldToken",
    "Holder",
    "ItemLockExpiring",
    "ItemLockRenewed",
    "ItemLockView",
    "LeaseClass",
    "LockCause",
    "LostToken",
    "Mode",
    "Outcome",
    "PathAnswer",
    "PathCheck",
    "ResourceKind",
    "SessionHolder",
    "SessionLeases",
    "SessionTarget",
    "claim_body",
]

_log = get_logger(__name__)
EVERY_BRANCH = "**"
"""The stored branch key of a claim on every branch."""


@dataclass(frozen=True, slots=True)
class BriefingClaims:
    """The briefing's claims (``CoordinationApi.briefing_claims``): others' as ``Conflict`` bodies, the member's own
    elsewhere as ``Claim`` bodies, each list with how many there are."""

    others: list[dict[str, Any]]
    others_total: int
    own: list[dict[str, Any]]
    own_total: int


@dataclass(frozen=True, slots=True)
class ItemLockView:
    claim_id: uuid.UUID
    item_id: uuid.UUID
    holder_member_id: uuid.UUID
    linked_branch: str | None
    lease_end: dt.datetime
    seconds_remaining: int
    last_renewed_at: dt.datetime | None
    """When the lock was last renewed; None until its first renewal."""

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
            claim.last_renewed_at,
        )


@service
class CoordinationApi:
    def __init__(
        self,
        claims: ClaimService,
        reader: ClaimReader,
        clock: DatabaseClock,
        views: Provider[ClaimViews] | None = None,
        counts: ClaimCounts | None = None,
        history: ClaimHistory | None = None,
        member_claims: MemberClaims | None = None,
    ) -> None:
        """``views`` is looked up when a read renders claims: the claim views depend, through the references, on
        execution, which depends on this api, so the container builds this one first. ``history`` answers the
        claims of a past read (a handoff read ``as_of``)."""
        self.claims = claims
        self._reader = reader
        self._clock = clock
        self._views = views
        self._counts = counts
        self._history = history
        self._member_claims = member_claims

    async def claims_held(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, int]:
        """The team view's ``now.claims_held`` of each member (R31.6), in one read: 0 for a member holding none."""
        if self._counts is None:
            raise RuntimeError("coordination was built without the team view's claim counts")
        wanted = list(dict.fromkeys(member_ids))
        found = await self._counts.held_by_members(org_id, wanted)
        return {member: found.get(member, 0) for member in wanted}

    # Work item locks (R24)
    async def lock_item(
        self, principal: Principal, *, item_id: uuid.UUID, project_id: uuid.UUID, branch: str | None
    ) -> ItemLockView:
        """Raises ``Conflict(ITEM_LOCKED)`` with the holder when another member holds it."""
        result = await self.claims.lock_item(principal, item_id=item_id, project_id=project_id, branch=branch)
        return ItemLockView.of(result.claim, result.decided_at or await self._clock.now())

    async def release_item_lock(self, principal: Principal, *, item_id: uuid.UUID, reason: str) -> bool:
        return await self.claims.release_item_lock(principal, item_id=item_id, reason=reason)

    async def item_locks(
        self, org_id: uuid.UUID, item_ids: Sequence[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, ItemLockView]:
        """The live lock of each item; as of ``moment``, the locks live at its commit time, each as it stood then,
        its time remaining counted from then."""
        now = moment.committed_at if moment is not None else await self._clock.now()
        return {
            item_id: ItemLockView.of(claim, now)
            for item_id, claim in (await self.claims.item_locks(org_id, item_ids, moment=moment)).items()
        }

    async def member_locks(
        self, principal: Principal, member_ids: Sequence[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, list[dict[str, Any]]]:
        """The live work item locks of each member, as the contract's ``Claim`` bodies (presence, R27.2); as of
        ``moment``, the locks live at its commit time, each as it stood then."""
        now = moment.committed_at if moment is not None else await self._clock.now()
        held = await self._reader.member_locks(principal.org_id, member_ids, moment=moment)
        locks = [claim for claim in held if claim.live(now)]
        found: dict[uuid.UUID, list[dict[str, Any]]] = {member: [] for member in member_ids}
        for view in await self._require_views().views(principal, locks, now=now, moment=moment):
            if view.claim.holder.member_id is not None:
                found.setdefault(view.claim.holder.member_id, []).append(claim_body(view))
        return found

    # Reads for briefings, presence and team views (knowledge, execution)
    async def briefing_claims(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        source_id: uuid.UUID | None,
        branch: str | None,
        besides_session: uuid.UUID | None,
        limit: int,
    ) -> BriefingClaims:
        """The briefing's claims, at most ``limit`` of each list with how many there are, rendered together, so the
        waiting claims of their scopes are read once:

        - others' live claims in ``source_id`` (none without one) whose branch scope covers ``branch`` (every branch
          when None), as the contract's ``Conflict`` bodies (R29.4): a narrow count on each branch key, then one
          limited read of the newest, never the source's every claim (data-model.md "Briefing"). Only the claims of
          ``project_id``, the reader's session's project: a source several projects share holds others' claims of
          projects the reader may not see, which are neither listed nor counted (D185);
        - the caller's member's own live claims in the project that ``besides_session`` does not hold (their other
          sessions' and connector claims, and those parked for them; work item locks aside), as the contract's
          ``Claim`` bodies (R41.6): one read of the newest with the count."""
        others: list[Claim] = []
        others_total = 0
        if source_id is not None:
            others, others_total = await self._others(principal, source_id, project_id, branch, besides_session, limit)
        own, own_total = await self._own(principal, project_id, besides_session, limit)
        views = await self._require_views().views(principal, [*others, *own])
        return BriefingClaims(
            others=[conflict_body(ConflictView(view)) for view in views[: len(others)]],
            others_total=others_total,
            own=[claim_body(view) for view in views[len(others) :]],
            own_total=own_total,
        )

    async def _others(
        self,
        principal: Principal,
        source_id: uuid.UUID,
        project_id: uuid.UUID,
        branch: str | None,
        besides_session: uuid.UUID | None,
        limit: int,
    ) -> tuple[list[Claim], int]:
        """Besides the briefed session's claims, which the reader's own session need not be: the briefing is read
        with a device or another session's credentials too."""
        counts = await self._reader.others_by_branch(
            principal.org_id, source_id, besides_session=besides_session, project_id=project_id
        )
        branch_keys: list[str] | None = None
        if branch is not None:
            wanted = _branch_key(branch)
            branch_keys = [
                key
                for key in counts
                if key in (EVERY_BRANCH, "/".join(wanted)) or ("*" in key and covers(tuple(key.split("/")), wanted))
            ]
        total = sum(count for key, count in counts.items() if branch_keys is None or key in branch_keys)
        if total == 0:
            return [], 0
        found = await self._reader.others_in_source(
            principal.org_id,
            source_id,
            besides_session=besides_session,
            branch_keys=branch_keys,
            limit=limit,
            project_id=project_id,
        )
        return found, total

    async def _own(
        self, principal: Principal, project_id: uuid.UUID, besides_session: uuid.UUID | None, limit: int
    ) -> tuple[list[Claim], int]:
        if self._member_claims is None:
            raise RuntimeError("coordination was built without the members' own claims")
        if principal.member_id is None:
            return [], 0
        return await self._member_claims.of_member_in_project(
            principal.org_id, principal.member_id, project_id, besides_session=besides_session, limit=limit
        )

    async def claims_of_sessions(
        self,
        principal: Principal,
        session_ids: Sequence[uuid.UUID],
        *,
        limit: int | None = None,
        moment: AsOf | None = None,
    ) -> Mapping[uuid.UUID, list[dict[str, Any]]]:
        """The live claims of each session, as the contract's ``Claim`` bodies (reportWho), from one read; with
        ``limit``, each session's newest ``limit`` (``CountSessionClaims`` counts them all). As of ``moment``, the
        claims live then, each as it stood then."""
        found: dict[uuid.UUID, list[dict[str, Any]]] = {session: [] for session in session_ids}
        ids = list(dict.fromkeys(session_ids))
        claims = await self._reader.live_of_sessions(principal.org_id, ids, limit=limit, moment=moment)
        for view in await self._require_views().views(principal, claims, moment=moment):
            if view.claim.holder.session_id is not None:
                found.setdefault(view.claim.holder.session_id, []).append(claim_body(view))
        return found

    async def queue_lengths(self, principal: Principal, claims: Sequence[Claim]) -> dict[uuid.UUID, int]:
        """Each claim's ``queue_length`` counting only the waiters the reader may see (D185), from one read of the
        waiting claims of their scopes: what the hook's conflict answers report for the claims in the way."""
        waiting = await waiting_by_scope(self._reader, principal.org_id, claims)
        pool = [waiter for queue in waiting.values() for waiter in queue]
        visible = await self.claims.readable_projects(principal, pool, shown=claims)
        queues = {scope: WaitingQueue(readable(queue, visible)) for scope, queue in waiting.items()}
        return {claim.id: queue_length(claim, queues.get(claim.scope, WaitingQueue(()))) for claim in claims}

    async def active_claim_count(self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None) -> int:
        """How many live claims the project holds (the note's generated part), counted in SQL; as of ``moment``, how
        many were live then."""
        return await self._reader.live_count(org_id, project_id, moment=moment)

    def _require_views(self) -> ClaimViews:
        if self._views is None:
            raise RuntimeError("coordination's api was built without its claim views")
        return self._views.get()

    # Session lifecycle (execution)
    async def lock_scopes_of_sessions(self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID]) -> frozenset[str]:
        """A revocation locks the scopes of all its sessions' claims, in order, before any session row (D513);
        returns the scopes it locked."""
        return await self.claims.lock_scopes_of_sessions(org_id, session_ids)

    async def confirm_scopes_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], locked: Collection[str]
    ) -> None:
        """Under the revocation's session row locks: a scope the sessions gained since ``locked`` was read makes the
        unit start again, so its retry locks it before the rows (D513)."""
        await self.claims.confirm_scopes_of_sessions(org_id, session_ids, locked)

    async def end_session(
        self,
        org_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        reason: str,
        attribution: Attribution,
        first_batch: Callable[[dt.datetime], Awaitable[None]] | None = None,
        device_id: uuid.UUID | None = None,
        token_id: uuid.UUID | None = None,
    ) -> tuple[int, int]:
        """P13; a revocation names its device or token, and the session's carried claims end too."""
        return await self.claims.end_session(
            org_id,
            session_id,
            reason=reason,
            attribution=attribution,
            first_batch=first_batch,
            device_id=device_id,
            token_id=token_id,
        )

    async def adopt_parked(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        project_id: uuid.UUID,
        session: AdoptingSession,
        *,
        attribution: Attribution,
        start: Callable[[dt.datetime], Awaitable[None]] | None = None,
    ) -> Adoption:
        """P16: call it inside the session start unit with ``start`` inserting or resuming the session row (it runs
        after the park key and the scope locks, at the decision time), or after a return from stale without."""
        return await self.claims.adopt_parked(
            org_id, member_id, project_id, session, attribution=attribution, start=start
        )

    async def adopt_parked_in_batches(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        project_id: uuid.UUID,
        session: AdoptingSession,
        *,
        attribution: Attribution,
        on_batch: Callable[[Adoption], Awaitable[None]] | None = None,
    ) -> Adoption:
        """P16 outside a session start: after a start that left scopes for later, or for a session back from stale.
        Call it outside any unit: each batch of at most 50 scopes runs in a ``READ COMMITTED`` unit of its own, bound
        to the organization and the member, until none is left or a batch finds nothing to move. ``on_batch`` runs
        inside the unit of each batch that moved claims (a session notice). Returns what every batch adopted and
        lapsed."""
        adopted: list[Claim] = []
        lapsed: list[Claim] = []
        settings = TransactionSettings(org_id, member_id, f"adopt-{session.id.hex[:24]}")

        async def batch() -> Adoption:
            found = await self.claims.adopt_parked(org_id, member_id, project_id, session, attribution=attribution)
            if on_batch is not None and (found.claims or found.lapsed):
                await on_batch(found)
            return found

        while True:
            with bind_transaction_settings(settings):
                found = await TransactionTemplate(isolation=Isolation.READ_COMMITTED).execute(batch)
            adopted.extend(found.claims)
            lapsed.extend(found.lapsed)
            if found.remaining == 0 or not (found.claims or found.lapsed):
                return Adoption(tuple(adopted), tuple(lapsed), found.remaining)

    async def renew_connector_claims(
        self, org_id: uuid.UUID, session_id: uuid.UUID, attribution: Attribution | None = None
    ) -> int:
        """Every call of a connector session renews its connector claims at half-life (ADR 0040). Call it outside any
        unit, once the call's own unit committed, with the caller's transaction settings: the claims are renewed in
        one ``READ COMMITTED`` unit of their own, inside their scope locks, retried on a transient failure."""

        async def renew() -> int:
            return await self.claims.renew_connector_claims(
                org_id, session_id, attribution or Attribution.system(org_id)
            )

        async def attempt() -> int:
            return await TransactionTemplate(isolation=Isolation.READ_COMMITTED).execute(renew)

        return await retry_transient(attempt)()

    async def connector_lease_end(self, org_id: uuid.UUID, session_id: uuid.UUID) -> dt.datetime | None:
        """The latest lease end of the session's live connector claims (its stale timeout counts from it)."""
        return await self.claims.connector_lease_end(org_id, session_id)

    async def renew_locks_of_session(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        branch: str | None,
        worked: Mapping[uuid.UUID, LockCause],
        activity_items: Mapping[uuid.UUID, uuid.UUID] | None = None,
    ) -> int:
        """P4 after a live session's heartbeat or call commits (R24.2): the holder's locks of the items the session
        works on. Call it outside any unit, with the caller's transaction settings (an authenticated request's, or
        bound): the locks are chosen in one read-only unit, then each is renewed in a ``READ COMMITTED`` unit of its
        own inside its ``item:`` scope lock, retried on a transient failure, so a renewal never holds one scope
        lock while it waits for another. A lock whose renewal still fails leaves the others to their own units; the
        first such failure is raised once every lock had its turn. Returns the locks renewed."""

        async def choose() -> LockRenewals:
            return await self.claims.locks_to_renew(
                principal, project_id=project_id, branch=branch, worked=worked, activity_items=activity_items
            )

        chosen = await TransactionTemplate(read_only=True).execute(choose)
        renewed = 0
        failure: Exception | None = None
        for lock, cause in chosen.locks:

            async def renew(lock: Claim = lock, cause: LockCause = cause) -> bool:
                return await self.claims.renew_lock(
                    principal, lock, cause, lock_time=chosen.lock_time, renew_before=chosen.renew_before
                )

            async def attempt(renew: Callable[[], Coroutine[Any, Any, bool]] = renew) -> bool:
                return await TransactionTemplate(isolation=Isolation.READ_COMMITTED).execute(renew)

            try:
                renewed += int(await retry_transient(attempt)())
            except Exception as error:
                if failure is None:
                    failure = error  # raised below, once every other lock had its unit
                else:
                    _log.exception("work item lock renewal failed", org_id=str(principal.org_id), claim_id=str(lock.id))
        if failure is not None:
            raise failure
        return renewed

    async def renew_lock_by_action(
        self, principal: Principal, *, item_id: uuid.UUID, cause: LockCause = LockCause.ACTION
    ) -> bool:
        """Call in the transaction of any write of the item (a comment, a state change, a result, a check, a claim
        on one of its parts, a watched save): renews the lock when the writer holds it (P4, D149 as changed)."""
        return await self.claims.renew_lock_by_action(principal, item_id=item_id, cause=cause)

    async def renew_item_lock(self, principal: Principal, *, item_id: uuid.UUID) -> Claim:
        """``renewItemLock``: the holder, or their agent, renews the item's lock (409 claim-no-longer-held once it
        ran out)."""
        return await self.claims.renew_item_lock(principal, item_id=item_id)

    async def extend_by_move(
        self, principal: Principal, *, source_id: uuid.UUID, moves: Sequence[tuple[str, str]]
    ) -> list[uuid.UUID]:
        return await self.claims.extend_by_move(principal, source_id=source_id, moves=moves)

    # Handoffs (P10)
    async def lock_scopes_of_claims(
        self,
        org_id: uuid.UUID,
        claim_ids: Collection[uuid.UUID],
        *,
        park: tuple[uuid.UUID, uuid.UUID] | None = None,
    ) -> frozenset[str]:
        """A proposal locks the park key of ``park`` (member, project) when it is accepted at once, then the scopes
        of the claims it carries, before it writes any row; returns the scopes it locked."""
        return await self.claims.lock_scopes_of_claims(org_id, claim_ids, park=park)

    async def carry(
        self, principal: Principal, claim_ids: Sequence[uuid.UUID], handoff_id: uuid.UUID, expires_at: dt.datetime
    ) -> list[Claim]:
        return await self.claims.carry(principal, claim_ids, handoff_id, expires_at)

    async def accept(
        self,
        org_id: uuid.UUID,
        claim_ids: Sequence[uuid.UUID],
        handoff_id: uuid.UUID,
        *,
        member_id: uuid.UUID,
        project_id: uuid.UUID,
        calling_session_id: uuid.UUID | None,
        named_session_id: uuid.UUID | None,
        sender_session_id: uuid.UUID | None,
        attribution: Attribution,
        lock_handoff: Callable[[dt.datetime], Awaitable[None]] | None = None,
        park: bool = False,
    ) -> Acceptance:
        """P10 accept: the park key, the scopes, ``lock_handoff`` at the decision time, then the transfers; ``park``
        reserves every claim for the member's later session (ADR 0046)."""
        return await self.claims.accept(
            org_id,
            claim_ids,
            handoff_id,
            member_id=member_id,
            project_id=project_id,
            calling_session_id=calling_session_id,
            named_session_id=named_session_id,
            sender_session_id=sender_session_id,
            attribution=attribution,
            lock_handoff=lock_handoff,
            park=park,
        )

    async def member_claim_ids(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> list[uuid.UUID]:
        """The live claims a member's removal hands over (``hand_over_member`` carries exactly these)."""
        return await self.claims.member_claim_ids(org_id, member_id, project_ids)

    async def hand_over_member(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        receiver_id: uuid.UUID,
        handoff_id: uuid.UUID,
        *,
        project_ids: Collection[uuid.UUID] | None,
        expires_at: dt.datetime,
        attribution: Attribution,
    ) -> MemberHandover:
        """A member's removal (R59.4, UC-22): their claims in the projects go to the receiver as the accepted
        handoff ``handoff_id`` (stored by the caller), their waiting requests are withdrawn."""
        return await self.claims.hand_over_member(
            org_id,
            member_id,
            receiver_id,
            handoff_id,
            project_ids=project_ids,
            expires_at=expires_at,
            attribution=attribution,
        )

    async def return_to_sender(
        self,
        org_id: uuid.UUID,
        claim_ids: Sequence[uuid.UUID],
        handoff_id: uuid.UUID,
        *,
        expired: bool,
        attribution: Attribution,
    ) -> list[Claim]:
        """R35.7: each carried claim back to the sender's session with a new token when that session is live at the
        decision time (an item lock to the sender's member), else released, or expired when ``expired``."""
        return await self.claims.return_to_sender(
            org_id, claim_ids, handoff_id, expired=expired, attribution=attribution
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
        resources: Sequence[ClaimSpec] = (),
    ) -> CheckResult:
        """``resources``: resources that are not paths, each checked on its scope's live claims (a synced file's
        document, R43.5)."""
        return await self.claims.check(
            principal,
            source_id=source_id,
            branch=branch,
            paths=paths,
            held_tokens=held_tokens,
            auto_claim=auto_claim,
            mode=mode,
            resources=resources,
        )

    # Reads
    async def claim_bodies(
        self, principal: Principal, claim_ids: Sequence[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, dict[str, Any]]:
        """The contract's ``Claim`` bodies of these claims in any state (a handoff's carried claims) that the reader
        may see, as they stood at ``moment`` when one is given, with one batch read of the references they name;
        unknown ids and claims of projects the reader may not see are absent."""
        wanted = list(dict.fromkeys(claim_ids))
        if moment is None:
            batch = await self._reader.many(principal.org_id, wanted)
            found = [batch[claim_id] for claim_id in wanted if claim_id in batch]
        else:
            past = await require_history(self._history).many(principal.org_id, wanted, moment=moment)
            found = [past[claim_id] for claim_id in wanted if claim_id in past]
        if not found:
            return {}
        views = self._require_views()
        claims = readable(found, await views.readable_projects(principal, found))
        rendered = await views.views(principal, claims, moment=moment) if claims else []
        return {view.claim.id: claim_body(view) for view in rendered}

    async def claim_projects(self, org_id: uuid.UUID, claim_ids: Sequence[uuid.UUID]) -> frozenset[uuid.UUID]:
        """The projects these claims belong to (claims of no project add none; unknown ids are skipped)."""
        claims = await self._reader.many(org_id, list(claim_ids))
        return frozenset(claim.project_id for claim in claims.values() if claim.project_id is not None)

    async def claim_project_ids(
        self, org_id: uuid.UUID, claim_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, uuid.UUID | None]:
        """Each claim's project (None for a claim of no project), in one read of the claims in any state; unknown
        ids are absent: the ledger files the edge of a handoff that carries a claim under its project (D463)."""
        claims = await self._reader.many(org_id, list(claim_ids)) if claim_ids else {}
        return {claim_id: claim.project_id for claim_id, claim in claims.items()}

    async def claim(self, org_id: uuid.UUID, claim_id: uuid.UUID) -> Claim:
        claim = await self._reader.get(org_id, claim_id)
        if claim is None:
            raise NotFound("claim")
        return claim

    async def reached_claim(self, principal: Principal, claim_id: uuid.UUID) -> Claim:
        """The claim when the caller reaches it as release, renew and carry do; 404 ``not-found`` otherwise, the
        answer of an id that names no claim, so a refusal never tells that another session's claim exists."""
        return await self.claims.reached(principal, claim_id)

    async def claims_of(self, org_id: uuid.UUID, claim_filter: ClaimFilter, page: PageRequest) -> Page[Claim]:
        return await self._reader.list(org_id, claim_filter, page)


def _branch_key(branch: str) -> tuple[str, ...]:
    """A session's branch as the key the claims' branch patterns compare with, as the overlap notices compare it."""
    return branch_key_of(branch)
