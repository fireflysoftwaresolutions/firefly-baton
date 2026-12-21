"""The decision procedures inside one claim scope (claims.md P1, P2, P6, P7, P8).

Each function decides on the scope's candidate claims at the procedure's decision time and returns what to do; the
application applies it (drawing fencing tokens in order, writing rows, journaling). Nothing here reads a clock or
the database, so the procedures are tested directly, including the mutual-exclusion property.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from baton_protocol.paths import Pattern, covers
from baton_server.coordination.domain.claims import (
    Claim,
    ClaimState,
    Holder,
    LeaseClass,
    Mode,
    ResourceKind,
    compatible,
)
from baton_server.coordination.domain.policy import MAX_WAITERS, CoordinationPolicy, Enforcement
from baton_server.coordination.domain.resources import Overlap


class Outcome(StrEnum):
    GRANT = "granted"
    RENEWED = "renewed"
    COVERED = "covered"
    UPGRADE = "upgraded"
    WARN = "warned"
    QUEUE = "waiting"
    DENY = "denied"


@dataclass(frozen=True, slots=True)
class RequestDecision:
    outcome: Outcome
    conflicts: tuple[Claim, ...] = ()
    listed: tuple[Claim, ...] = ()
    existing: Claim | None = None
    position: int | None = None
    blocked_by: tuple[Claim, ...] = ()
    deny_reason: str | None = None
    possible: tuple[Claim, ...] = ()
    """Claims of others that possibly overlap the request (parts named by different schemes): listed with
    ``overlap: possible``, never a conflict (ADR 0031)."""


def due(candidates: Iterable[Claim], now: dt.datetime) -> list[tuple[Claim, str]]:
    """P7: granted claims past their effective end, waiters past their wait time or whose session is not live."""
    found: list[tuple[Claim, str]] = []
    for claim in candidates:
        reason = claim.due_reason(now)
        if reason is not None:
            found.append((claim, reason))
    return found


def _active(candidates: Iterable[Claim], now: dt.datetime) -> tuple[list[Claim], list[Claim]]:
    granted = [claim for claim in candidates if claim.live(now)]
    waiting = sorted(
        (claim for claim in candidates if claim.state is ClaimState.WAITING and claim.due_reason(now) is None),
        key=lambda claim: (claim.queued_at or claim.requested_at, claim.id),
    )
    return granted, waiting


def decide_request(
    request: Claim,
    candidates: Sequence[Claim],
    *,
    now: dt.datetime,
    policy: CoordinationPolicy,
    wait: bool,
) -> RequestDecision:
    """P1 steps 4 to 11 on candidates already cleared of due claims (step 3)."""
    granted, waiting = _active(candidates, now)
    mine = [claim for claim in granted if claim.same_holder(request.holder)]
    for claim in mine:
        if claim.same_resource(request) and claim.mode is request.mode:
            return RequestDecision(Outcome.RENEWED, existing=claim)
    for claim in mine:
        if claim.mode.strength >= request.mode.strength and claim.covers_claim(request):
            return RequestDecision(Outcome.COVERED, existing=claim)
    if request.mode is Mode.EXCLUSIVE:
        for claim in mine:
            if claim.mode is Mode.SHARED and claim.same_resource(request) and upgrade_allowed(claim, granted, waiting):
                return RequestDecision(Outcome.UPGRADE, existing=claim)
    others = [claim for claim in granted if not claim.same_holder(request.holder) and claim.overlaps(request)]
    conflicts = tuple(claim for claim in others if not compatible(request.mode, claim.mode))
    listed = tuple(claim for claim in others if compatible(request.mode, claim.mode))
    possible = tuple(
        claim
        for claim in granted
        if not claim.same_holder(request.holder) and claim.overlap_with(request) is Overlap.POSSIBLE
    )
    blockers = tuple(
        claim
        for claim in waiting
        if not claim.same_holder(request.holder)
        and claim.overlaps(request)
        and not compatible(request.mode, claim.mode)
    )
    if not conflicts and not blockers:
        return RequestDecision(Outcome.GRANT, listed=listed, possible=possible)
    if request.auto and policy.enforcement is Enforcement.ADVISE:
        return RequestDecision(Outcome.WARN, conflicts=conflicts or blockers, listed=listed, possible=possible)
    overlapping_waiters = [claim for claim in waiting if claim.overlaps(request)]
    if wait and len(overlapping_waiters) < MAX_WAITERS:
        return RequestDecision(
            Outcome.QUEUE,
            conflicts=conflicts,
            listed=listed,
            position=len(blockers) + 1,
            blocked_by=conflicts + blockers,
            possible=possible,
        )
    reason = "queue_full" if wait else "conflict"
    return RequestDecision(
        Outcome.DENY, conflicts=conflicts or blockers, listed=listed, deny_reason=reason, possible=possible
    )


def upgrade_allowed(claim: Claim, granted: Sequence[Claim], waiting: Sequence[Claim]) -> bool:
    """P6: the shared claim is the only live shared-or-exclusive claim overlapping it, and no earlier waiter
    conflicts with an exclusive request (intent claims ignored)."""
    for other in granted:
        if other.id != claim.id and other.mode is not Mode.INTENT and other.overlaps(claim):
            return False
    return not any(
        waiter.overlaps(claim) and not waiter.same_holder(claim.holder) and waiter.mode is not Mode.INTENT
        for waiter in waiting
    )


def blocked(waiter: Claim, candidates: Sequence[Claim], earlier: Sequence[Claim], now: dt.datetime) -> bool:
    """P8 for one waiter: a live granted claim of another holder among the waiter's own conflict candidates, or an
    earlier waiter still waiting, conflicts with it (no overtaking, R7.1); all its patterns must be free (R7.5)."""
    held = (claim for claim in candidates if claim.id != waiter.id and claim.live(now))
    return any(waiter.conflicts_with(claim) for claim in held) or any(waiter.conflicts_with(other) for other in earlier)


def promotions(candidates: Sequence[Claim], now: dt.datetime) -> list[Claim]:
    """P8: waiters to grant, in order; a waiter that stays blocks later waiters it conflicts with (no overtaking)."""
    granted, waiting = _active(candidates, now)
    held = list(granted)
    still_waiting: list[Claim] = []
    chosen: list[Claim] = []
    for waiter in waiting:
        blocked = any(waiter.conflicts_with(claim) for claim in held) or any(
            waiter.conflicts_with(earlier) for earlier in still_waiting
        )
        if blocked:
            still_waiting.append(waiter)
            continue
        chosen.append(waiter)
        held.append(waiter)
    return chosen


class PathAnswer(StrEnum):
    OK = "ok"
    HELD = "held"
    CONFLICT = "conflict"
    LISTED = "listed"
    EXEMPT = "exempt"


@dataclass(frozen=True, slots=True)
class PathCheck:
    """The answer for one checked path (``resource`` None) or one checked resource (its probe claim)."""

    path: str
    answer: PathAnswer
    claims: tuple[Claim, ...] = field(default=())
    resource: Claim | None = None


def branch_covered(claim: Claim, branch_key: tuple[str, ...] | None) -> bool:
    """A check names one concrete branch, which the claim's branch pattern must cover (no coverage closure)."""
    if claim.branch_scope is None or branch_key is None:
        return True
    return covers(claim.branch_scope.key, branch_key)


def check_path(
    path: str,
    path_key: tuple[str, ...],
    branch_key: tuple[str, ...] | None,
    candidates: Sequence[Claim],
    *,
    caller: Holder,
    mode: Mode,
    exempt: Sequence[Pattern],
    now: dt.datetime,
    own: Callable[[Claim], bool] | None = None,
) -> PathCheck:
    """P2 for one path: the exempt test first, then coverage, branch, holder and mode. ``own`` counts other claims
    as the caller's (the pull request check's claims of sessions on its branch, D46)."""
    live = [
        claim
        for claim in candidates
        if claim.kind is ResourceKind.PATH and claim.live(now) and branch_covered(claim, branch_key)
    ]
    if any(pattern.covers_path(path_key) for pattern in exempt):
        exact = tuple(
            claim
            for claim in live
            if not claim.same_holder(caller)
            and not (own is not None and own(claim))
            and any(p.exempt_exact and p.pattern.key[:-1] == path_key for p in claim.patterns)
            and not compatible(mode, claim.mode)
        )
        return PathCheck(path, PathAnswer.CONFLICT if exact else PathAnswer.EXEMPT, exact)

    def mine(claim: Claim) -> bool:
        return claim.same_holder(caller) or (own is not None and own(claim))

    covering = [claim for claim in live if any(p.pattern.covers_path(path_key) for p in claim.patterns)]
    others = [claim for claim in covering if not mine(claim)]
    conflicts = tuple(claim for claim in others if not compatible(mode, claim.mode))
    if conflicts:
        return PathCheck(path, PathAnswer.CONFLICT, conflicts)
    if any(mine(claim) for claim in covering):
        return PathCheck(path, PathAnswer.HELD, tuple(claim for claim in covering if mine(claim)))
    if others:
        return PathCheck(path, PathAnswer.LISTED, tuple(others))
    return PathCheck(path, PathAnswer.OK)


def check_resource(
    probe: Claim, candidates: Sequence[Claim], *, caller: Holder, mode: Mode, now: dt.datetime
) -> PathCheck:
    """P2 for a resource that is not a path: the live claims of others on it, by overlap and mode; possible
    overlaps of parts are listed."""
    live = [claim for claim in candidates if claim.live(now)]
    mine = [claim for claim in live if claim.same_holder(caller) and claim.overlaps(probe)]
    others = [claim for claim in live if not claim.same_holder(caller)]
    conflicts = tuple(claim for claim in others if claim.overlaps(probe) and not compatible(mode, claim.mode))
    if conflicts:
        return PathCheck(probe.resource_key(), PathAnswer.CONFLICT, conflicts, probe)
    if mine:
        return PathCheck(probe.resource_key(), PathAnswer.HELD, tuple(mine), probe)
    listed = tuple(claim for claim in others if claim.overlap_with(probe) is not Overlap.NONE)
    if listed:
        return PathCheck(probe.resource_key(), PathAnswer.LISTED, listed, probe)
    return PathCheck(probe.resource_key(), PathAnswer.OK, (), probe)


def auto_mode_for(path_key: tuple[str, ...], policy: CoordinationPolicy) -> Mode:
    """Shared-by-default patterns make the automatic claim shared (R8.7)."""
    if any(pattern.covers_path(path_key) for pattern in policy.shared()):
        return Mode.SHARED
    return policy.auto_mode


def scope_of(claim: Claim) -> str:
    """claims.md "Scopes and lock keys": one per repository, registered document library (else per document host or
    provider), dataset namespace, name, item or activity."""
    if claim.kind is ResourceKind.PATH:
        return f"path:{claim.source_id}"
    if claim.kind in (ResourceKind.DOC, ResourceKind.DOC_PART):
        from baton_protocol.paths import document_authority

        if claim.source_id is not None:  # a registered library: one scope, so its aliases never cross scopes
            return f"doc:{claim.source_id}"
        uri = claim.doc_uri or ""
        if "://" not in uri:  # a provider id (gdrive:…, sharepoint:…): one scope per provider
            return f"doc:{uri.partition(':')[0]}"
        return f"doc:{document_authority(uri)}"
    if claim.kind is ResourceKind.DATASET:
        return f"dataset:{claim.dataset_namespace}"
    if claim.kind is ResourceKind.NAMED:
        return f"named:{claim.named_key}"
    if claim.kind is ResourceKind.ITEM:
        return f"item:{claim.item_id}"
    return f"activity:{claim.activity_id}"


def lease_class_of(kind: ResourceKind, *, git_path: bool, connector_session: bool) -> LeaseClass:
    """A work item lock is member-bound; a non-file claim of a connector session has the connector lease (ADR
    0040); every other claim follows its session."""
    if kind is ResourceKind.ITEM:
        return LeaseClass.MEMBER
    if connector_session and not git_path:
        return LeaseClass.CONNECTOR
    return LeaseClass.SESSION


def holder_ids(claims: Iterable[Claim]) -> list[uuid.UUID]:
    return [claim.id for claim in claims]
