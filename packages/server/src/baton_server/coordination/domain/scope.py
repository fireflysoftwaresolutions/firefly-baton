"""The decision procedures inside one claim scope (claims.md P1, P2, P6, P7, P8).

Each function decides on the scope's candidate claims at the procedure's decision time and returns what to do; the
application applies it (drawing fencing tokens in order, writing rows, journaling). Nothing here reads a clock or
the database, so the procedures are tested directly, including the mutual-exclusion property.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from baton_protocol.paths import InvalidPatternError, Pattern, ancestor_keys, covers, parse_pattern, path_key
from baton_server.coordination.domain.claims import (
    Claim,
    ClaimPattern,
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
    others = [claim for claim in granted if not claim.same_holder(request.holder) and claim.overlaps(request)]
    listed = tuple(claim for claim in others if compatible(request.mode, claim.mode))
    for claim in mine:
        if claim.same_resource(request) and claim.mode is request.mode:  # compatible claims shown to both (R5.8)
            return RequestDecision(Outcome.RENEWED, existing=claim, listed=listed)
    for claim in mine:
        if claim.mode.strength >= request.mode.strength and claim.covers_claim(request):
            return RequestDecision(Outcome.COVERED, existing=claim, listed=listed)
    if request.mode is Mode.EXCLUSIVE:
        for claim in mine:
            if claim.mode is Mode.SHARED and claim.same_resource(request) and upgrade_allowed(claim, granted, waiting):
                return RequestDecision(Outcome.UPGRADE, existing=claim)
    conflicts = tuple(claim for claim in others if not compatible(request.mode, claim.mode))
    possible = tuple(
        claim
        for claim in granted
        if not claim.same_holder(request.holder) and claim.overlap_with(request) is Overlap.POSSIBLE
    )
    ahead = tuple(claim for claim in waiting if queued_behind(request, claim))
    blockers = tuple(claim for claim in ahead if not claim.same_holder(request.holder))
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
            position=len(ahead) + 1,
            blocked_by=conflicts + ahead,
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


def queued_behind(claim: Claim, earlier: Claim) -> bool:
    """The claim queues behind an earlier waiter that overlaps it in an incompatible mode, its own holder's included
    (no overtaking, R7.1): a request that waits anyway counts its holder's waiters in its position and ``blocked_by``
    and is promoted after them, but they alone never make it wait, since one holder's claims never conflict (R5.2,
    AC-206, D519)."""
    return earlier.id != claim.id and earlier.overlaps(claim) and not compatible(claim.mode, earlier.mode)


def promotions(
    candidates: Sequence[Claim], now: dt.datetime, *, staying: Collection[uuid.UUID] = frozenset()
) -> list[Claim]:
    """P8: waiters to grant, in order; a waiter that stays blocks later waiters that queue behind it (no
    overtaking, its own holder's later waiters included), and a granted one blocks those it conflicts with.
    ``staying``: waiters that stay whatever ``candidates`` hold, since nothing near them ended and their blockers
    were not read again; they still block the waiters behind them."""
    granted, waiting = _active(candidates, now)
    held = list(granted)
    still_waiting: list[Claim] = []
    chosen: list[Claim] = []
    for waiter in waiting:
        blocked = (
            waiter.id in staying
            or any(waiter.conflicts_with(claim) for claim in held)
            or any(queued_behind(waiter, earlier) for earlier in still_waiting)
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
    NOT_COORDINATED = "not_coordinated"
    """The path's source is bound to no project (R2.4): baton checks nothing there."""
    NO_CLAIM_REQUIRED = "no_claim_required"
    """The project's policy leaves the kind out of ``kinds_needing_claims`` (R8.5): no claim is checked or taken,
    though an explicit claim still claims it."""


@dataclass(frozen=True, slots=True)
class PathCheck:
    """The answer for one checked path (``resource`` None) or one checked resource (its probe claim)."""

    path: str
    answer: PathAnswer
    claims: tuple[Claim, ...] = field(default=())
    resource: Claim | None = None


def branch_key_of(branch: str) -> tuple[str, ...]:
    """A session's branch as the key the claims' branch patterns compare with; a branch git allows but the pattern
    rules refuse (``{``, ``}``) is compared as its literal, folded segments, never refused."""
    try:
        return parse_pattern(branch, branch=True).key
    except InvalidPatternError:
        return path_key(branch)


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
        return _exempt(path, path_key, live, caller=caller, mode=mode, own=own)
    covering = [claim for claim in live if any(p.pattern.covers_path(path_key) for p in claim.patterns)]
    return _decide(path, covering, caller=caller, mode=mode, own=own)


def _exempt(
    path: str,
    path_key: tuple[str, ...],
    live: Sequence[Claim],
    *,
    caller: Holder,
    mode: Mode,
    own: Callable[[Claim], bool] | None,
) -> PathCheck:
    """An exempt path, among claims already found live and on the check's branch: only another holder's exact claim
    on it, in a mode the caller's cannot share, conflicts (ADR 0006)."""
    exact = tuple(
        claim
        for claim in live
        if not claim.same_holder(caller)
        and not (own is not None and own(claim))
        and any(p.exempt_exact and p.pattern.key[:-1] == path_key for p in claim.patterns)
        and not compatible(mode, claim.mode)
    )
    return PathCheck(path, PathAnswer.CONFLICT if exact else PathAnswer.EXEMPT, exact)


def _decide(
    path: str,
    covering: Sequence[Claim],
    *,
    caller: Holder,
    mode: Mode,
    own: Callable[[Claim], bool] | None,
) -> PathCheck:
    """:func:`check_path` on the live claims of the check's branch that cover the path, in the candidates' order:
    holder and mode decide."""

    def mine(claim: Claim) -> bool:
        return claim.same_holder(caller) or (own is not None and own(claim))

    others = [claim for claim in covering if not mine(claim)]
    conflicts = tuple(claim for claim in others if not compatible(mode, claim.mode))
    if conflicts:
        return PathCheck(path, PathAnswer.CONFLICT, conflicts)
    if any(mine(claim) for claim in covering):
        return PathCheck(path, PathAnswer.HELD, tuple(claim for claim in covering if mine(claim)))
    if others:
        return PathCheck(path, PathAnswer.LISTED, tuple(others))
    return PathCheck(path, PathAnswer.OK)


class CheckIndex:
    """The candidates and exempt patterns of one check, indexed once by each pattern's prefix key (claims.md P2).

    A pattern covers a path only when its literal leading segments are the path's first segments, so its prefix key
    is one of the path's ancestor keys (the same keys the candidate query reads). Each path is tested only against the
    patterns filed under its ancestor keys, each distinct pattern once, since a pattern has one prefix: a pattern
    elsewhere costs the path nothing, even when its claim also has a root-level pattern (a root-level claim with a
    file of its own elsewhere), and the exempt list's files at the root are tested only for themselves. The live and
    branch tests, which do not depend on the path, are made once per claim here.

    Claims with the same patterns form one group (a source's many root-level claims share a few patterns), so a
    covering pattern adds its groups' claims at once: a free path costs a test per pattern on its line, not a visit
    per claim."""

    def __init__(
        self,
        candidates: Sequence[Claim],
        branch_key: tuple[str, ...] | None,
        now: dt.datetime,
        exempt: Sequence[Pattern] = (),
    ) -> None:
        self._claims = [
            claim
            for claim in candidates
            if claim.kind is ResourceKind.PATH and claim.live(now) and branch_covered(claim, branch_key)
        ]
        groups: dict[tuple[ClaimPattern, ...], int] = {}
        self._groups: list[list[int]] = []
        """Each distinct pattern list: the orders of its claims among the candidates."""
        self._patterns: dict[str, dict[tuple[str, ...], tuple[Pattern, list[int]]]] = {}
        """Prefix key → each distinct pattern key with that prefix: the pattern, and the groups that hold it."""
        for order, claim in enumerate(self._claims):
            index = groups.get(claim.patterns)
            if index is None:
                index = groups[claim.patterns] = len(self._groups)
                self._groups.append([])
                for claim_pattern in claim.patterns:
                    pattern = claim_pattern.pattern
                    filed = self._patterns.setdefault(pattern.prefix_key, {})
                    holders = filed.setdefault(pattern.key, (pattern, []))[1]
                    if not holders or holders[-1] != index:
                        holders.append(index)
            self._groups[index].append(order)
        self._exempt: dict[str, list[Pattern]] = {}
        """Prefix key → the exempt patterns with that prefix."""
        for pattern in exempt:
            self._exempt.setdefault(pattern.prefix_key, []).append(pattern)

    def exempt(self, path_key: tuple[str, ...], ancestors: Sequence[str]) -> bool:
        """Whether an exempt pattern covers the path (``ancestors`` its ancestor keys): only the exempt patterns
        filed under them are tested."""
        for ancestor in ancestors:
            filed = self._exempt.get(ancestor)
            if filed is not None and any(pattern.covers_path(path_key) for pattern in filed):
                return True
        return False

    def candidates(self, ancestors: Sequence[str]) -> list[Claim]:
        """The claims with a pattern that may cover the path whose ancestor keys are given, in the candidates' order,
        each once."""
        near: set[int] = set()
        for ancestor in ancestors:
            filed = self._patterns.get(ancestor)
            if filed is not None:
                for _, holders in filed.values():
                    near.update(holders)
        return self._in_order(near)

    def covering(self, path_key: tuple[str, ...], ancestors: Sequence[str]) -> list[Claim]:
        """The claims with a pattern that covers the path, in the candidates' order: each distinct pattern filed under
        one of the path's ancestor keys (``ancestors``) tested once."""
        found: set[int] = set()
        for ancestor in ancestors:
            filed = self._patterns.get(ancestor)
            if filed is not None:
                for pattern, holders in filed.values():
                    if pattern.covers_path(path_key):
                        found.update(holders)
        return self._in_order(found)

    def _in_order(self, groups: set[int]) -> list[Claim]:
        """The claims of ``groups``, in the candidates' order."""
        return [self._claims[order] for order in sorted(order for index in groups for order in self._groups[index])]


def check_paths(
    paths: Sequence[tuple[str, tuple[str, ...]]],
    branch_key: tuple[str, ...] | None,
    candidates: Sequence[Claim],
    *,
    caller: Holder,
    mode: Mode,
    exempt: Sequence[Pattern],
    now: dt.datetime,
    own: Callable[[Claim], bool] | None = None,
    shared: Sequence[Pattern] = (),
) -> list[PathCheck]:
    """P2 for each ``(path, key)`` of a check: :func:`check_path` on the candidates and exempt patterns
    :class:`CheckIndex` finds for the path, which answers what testing every candidate and every exempt pattern
    answers. The index decides each candidate's liveness and branch once for the check, and each path tests only the
    patterns filed under its ancestor keys, each distinct one once, walking only the claims whose patterns cover it.
    A path one of the ``shared`` patterns covers is checked in shared mode: it is shared by default, so the automatic
    claim the check stands for is shared (R8.7)."""
    index = CheckIndex(candidates, branch_key, now, exempt)
    found: list[PathCheck] = []
    for path, key in paths:
        ancestors = ancestor_keys(key)
        wanted = Mode.SHARED if any(pattern.covers_path(key) for pattern in shared) else mode
        if index.exempt(key, ancestors):
            found.append(_exempt(path, key, index.candidates(ancestors), caller=caller, mode=wanted, own=own))
        else:
            found.append(_decide(path, index.covering(key, ancestors), caller=caller, mode=wanted, own=own))
    return found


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
