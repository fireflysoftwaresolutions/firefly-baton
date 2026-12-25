"""Claim use cases: the procedures P1 to P16 of docs/architecture/claims.md on open claim scopes.

``ClaimService`` is a pyfly ``@service``; its methods run inside the unit of work the calling handler opened (a CQRS
handler's ``@transactional``, the sweeper's job, or another context's command through ``CoordinationApi``). Every
procedure that changes a granted or waiting claim takes the park key first when it needs one, then opens its scopes
(``ClaimScopes.open``: the advisory locks in ascending key order, then the decision time), clears due claims of its
candidates (P7) and promotes waiters (P8) before it decides, appends one journal entry per fact, and publishes holder
notices as facts in the same transaction.
"""

from __future__ import annotations

import datetime as dt
import time
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final, Literal

from pyfly.container import service
from pyfly.data.transaction import Isolation, TransactionTemplate, after_commit, is_transaction_active

from baton_protocol.ids import encode
from baton_protocol.paths import (
    InvalidPathError,
    InvalidPatternError,
    InvalidResourceError,
    ancestor_keys,
    document_authority,
    normalize_document_uri,
    parse_pattern,
    path_key,
    validate_named_resource,
    validate_wire_path,
)
from baton_protocol.problems import ProblemType
from baton_server.coordination.application.ports import (
    ClaimFilter,
    ClaimReader,
    ClaimScope,
    ClaimScopes,
    PathProject,
    Projects,
    SessionLeases,
    SourceInfo,
)
from baton_server.coordination.application.visibility import readable_projects
from baton_server.coordination.domain.claims import (
    Claim,
    ClaimEnforcement,
    ClaimPattern,
    ClaimState,
    Holder,
    LeaseClass,
    LockCause,
    Mode,
    ResourceKind,
)
from baton_server.coordination.domain.events import (
    EVERY_BRANCH_KEY,
    CarriedClaimsReleased,
    ClaimGranted,
    HolderNotice,
    ItemLockChanged,
    ItemLockExpired,
    ItemLockExpiring,
    ItemLockRenewed,
)
from baton_server.coordination.domain.policy import (
    BREAK_REASON,
    DEFAULT_WAIT,
    LOCK_EXPIRING_NOTICE,
    MAX_HOLD_WARNING,
    MAX_PATHS_PER_CHECK,
    MAX_PATTERNS,
    MAX_WAIT,
    MIN_WAIT,
    RENEW_MARGIN,
    CoordinationPolicy,
    Enforcement,
)
from baton_server.coordination.domain.resources import parse_dataset, parse_part
from baton_server.coordination.domain.scope import (
    Outcome,
    PathAnswer,
    PathCheck,
    RequestDecision,
    auto_mode_for,
    check_paths,
    check_resource,
    decide_request,
    due,
    lease_class_of,
    promotions,
    scope_of,
)
from baton_server.coordination.domain.targets import (
    Targets,
    adoptable,
    documents_source,
    is_connector_host,
    resolve_targets,
)
from baton_server.journal.application.api import AsOf, Journal
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict, DomainError, Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft, PathMention, TextField
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import MAX_LIMIT, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, ProjectRole, Scope
from baton_server.shared.kernel.text import sanitize_inline
from baton_server.shared.observability.metrics import BatonMetrics
from baton_server.shared.persistence.retryable import SerializationFailure

SESSION_END_BATCH = 50
ADOPTION_BATCH = 50
SCOPE_REREADS = 3
"""How many times a revocation reads its sessions' scopes again to lock the ones a claim added meanwhile, before it
takes any session row; a scope added after the last read restarts the unit."""


CLAIM_REASON_LIMIT = 500  # ClaimRequest.reason, contracts/openapi.yaml


@dataclass(frozen=True, slots=True)
class PartSpec:
    """A ``PartSelector`` as the contract gives it (fields by scheme)."""

    scheme: str
    id: str | None = None
    path: tuple[str, ...] | None = None
    sheet: str | None = None
    range: str | None = None
    pages: str | None = None
    quote: Mapping[str, Any] | None = None
    label: str | None = None


@dataclass(frozen=True, slots=True)
class DatasetSpec:
    namespace: str
    name: str
    partition: tuple[Mapping[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class ClaimSpec:
    """A claim request as the API, MCP, hooks and git hooks give it (P1 input)."""

    kind: ResourceKind
    mode: Mode = Mode.EXCLUSIVE
    source_id: uuid.UUID | None = None
    patterns: tuple[str, ...] = ()
    branch_scope: str = "**"
    doc_uri: str | None = None
    document: str | None = None
    part: PartSpec | None = None
    dataset: DatasetSpec | None = None
    named_kind: str | None = None
    named_name: str | None = None
    item_id: uuid.UUID | None = None
    activity_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    reason: str | None = None
    wait: bool = False
    wait_time: dt.timedelta | None = None
    auto: bool = False
    created_via: str = "api"
    linked_branch: str | None = None
    session_id: uuid.UUID | None = None
    """The session the claim is for, when the caller's token is not bound to one (it must be the member's)."""
    lane_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class ClaimResult:
    outcome: Outcome
    claim: Claim
    conflicts: tuple[Claim, ...] = ()
    listed: tuple[Claim, ...] = ()
    position: int | None = None
    decided_at: dt.datetime | None = None
    possible: tuple[Claim, ...] = ()


@dataclass(frozen=True, slots=True)
class HeldToken:
    claim_id: uuid.UUID
    fencing_token: int


@dataclass(frozen=True, slots=True)
class LostToken:
    claim_id: uuid.UUID
    reason: str
    successor: Claim | None
    at: dt.datetime | None = None
    what: str | None = None
    """What the ended claim covered, as people read it (``Claim.resource_text``); None for a token the caller never
    held, whose claim is not named to it."""
    patterns: tuple[str, ...] = ()
    """The ended claim's patterns as ``Claim.patterns`` holds them; empty for a claim on a resource, and for a token
    the caller never held."""


@dataclass(frozen=True, slots=True)
class CheckResult:
    paths: tuple[PathCheck, ...]
    lost: tuple[LostToken, ...] = ()
    claimed: tuple[ClaimResult, ...] = ()
    checked_at: dt.datetime | None = None
    enforcement: Enforcement = Enforcement.ADVISE
    viewer_refused: bool = False
    """An auto-claim of a viewer of the project (D200, ADR 0048): it claimed nothing and answers as a refused claim
    does, denied where the policy enforces and warned where it advises (``VIEWER_REFUSAL``)."""
    sources: Mapping[uuid.UUID, SourceInfo] = field(default_factory=dict[uuid.UUID, SourceInfo], compare=False)
    """The sources the check read with its paths' bindings: the views of the claims it met name them as read."""


VIEWER_REFUSAL = "You view this project, so you cannot claim in it."
WHOLE_SOURCE = {"folder": "folder", "git": "repository"}
"""How a root claim names the source by its kind; any other kind reads "source"."""


def root_claim_refusal(source_kind: str, project_name: str | None) -> str:
    """``root-claim-needs-maintainer``'s detail: maintainers and organization admins may claim a source's root in a
    project that enforces claims (R8.9), so the refusal says who may, why, and what to do instead."""
    whole = WHOLE_SOURCE.get(source_kind, "source")
    project = sanitize_inline(project_name, 80) if project_name else "this project"
    return (
        f"Claiming the whole {whole} needs a maintainer of {project} or an admin, because {project} stops conflicting "
        "edits. Claim the part you work on, or ask a maintainer."
    )


def archived_refusal(project_name: str | None) -> str:
    """``archived-project``'s detail: an archived project is read-only and accepts no claims (R21.5), and the
    refusal names it."""
    project = sanitize_inline(project_name, 80) if project_name else "The project"
    return f"{project} is archived: it accepts no claims."


@dataclass(frozen=True, slots=True)
class Acceptance:
    """What an accept did to the carried claims (claims.md P10 step 5)."""

    claims: tuple[Claim, ...]
    accepting_session_id: uuid.UUID | None
    parked: tuple[Claim, ...] = ()
    parked_until: dt.datetime | None = None


@dataclass(frozen=True, slots=True)
class MemberHandover:
    """What a member's removal did to their claims (R59.4, UC-22): the receiver's new claims (``parked`` among
    them), the session that got the most, when the parked ones lapse, and the waiting requests withdrawn."""

    claims: tuple[Claim, ...]
    parked: tuple[Claim, ...] = ()
    parked_until: dt.datetime | None = None
    accepting_session_id: uuid.UUID | None = None
    withdrawn: tuple[Claim, ...] = ()


@dataclass(frozen=True, slots=True)
class AdoptingSession:
    """A session of the member in the project that adopts parked claims (P16): new, resumed or back from stale."""

    id: uuid.UUID
    host_kind: str
    source_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class Adoption:
    claims: tuple[Claim, ...]
    lapsed: tuple[Claim, ...] = ()
    remaining: int = 0


@dataclass(frozen=True, slots=True)
class LockRenewals:
    """The work item locks a live session's heartbeat or call renews (P4), each with its cause, and the policy's lock
    time and the threshold they were chosen with: a lock is renewed only while its lease ends before
    ``renew_before``."""

    locks: tuple[tuple[Claim, LockCause], ...]
    lock_time: dt.timedelta
    renew_before: dt.datetime

    @classmethod
    def nothing(cls) -> LockRenewals:
        """No lock to renew: a threshold no lease ends before."""
        return cls((), dt.timedelta(0), dt.datetime.min.replace(tzinfo=dt.UTC))


@dataclass(slots=True)
class _Work:
    """What one transaction did in its scopes: facts to journal per chain, notices to publish."""

    org_id: uuid.UUID
    events: dict[uuid.UUID | None, list[EntryDraft]] = field(default_factory=dict[uuid.UUID | None, list[EntryDraft]])
    notices: list[object] = field(default_factory=list[object])

    def add(self, project_id: uuid.UUID | None, event: EntryDraft) -> None:
        self.events.setdefault(project_id, []).append(event)

    def end(self, claim: Claim, event: EntryDraft, *, successor_id: uuid.UUID | None = None) -> None:
        """A claim's end or move: its entry, and for a work item lock the fact work journals as ``item.lock_changed``
        in this transaction (D329), with the successor when the lock moved."""
        self.add(claim.project_id, event)
        cause = _LOCK_CAUSES.get(event.type)
        if cause is not None and claim.kind is ResourceKind.ITEM and claim.item_id is not None:
            self.notices.append(
                ItemLockChanged(
                    self.org_id,
                    claim.item_id,
                    claim.id,
                    cause,
                    claim.holder.member_id,
                    successor_id,
                    claim.project_id,
                )
            )


_LOCK_CAUSES = {
    "claim.expired": "expired",
    "claim.broken": "broken",
    "claim.released": "released",
    "claim.transferred": "transferred",
}
"""The causes of ``ItemLockChanged`` by the entry that ended or moved the lock."""


_NAMES_ITS_RESOURCE = frozenset({"broken", "granted_from_queue", "lease_warning", "max_hold_warning", "lapsed"})
"""The holder notices whose text names the claim's resource: who broke which claim (P9), what a waiter now holds
(AC-51), and which claim runs out or lapsed, which the inbox names (AC-194, AC-270)."""


def holder_of(principal: Principal) -> Holder:
    return Holder(principal.session_id, principal.member_id, principal.service_account_id, principal.lane_id)


def _in_holder_session(principal: Principal, claim: Claim, agent_id: uuid.UUID | None = None) -> Attribution:
    """The caller's attribution, in the session the claim is for when the caller's token is bound to none: a device
    token claiming for one of its member's sessions (checked when the holder was chosen), so the session's journal
    holds the claim's entries, naming the agent that session runs (``agent_id``)."""
    attribution = principal.attribution()
    if principal.session_id is None and claim.holder.session_id is not None:
        return replace(attribution, session_id=claim.holder.session_id, agent_id=agent_id or attribution.agent_id)
    return attribution


def _reaches_its_members_sessions(principal: Principal, claim: Claim) -> bool:
    """Whether a caller of a session-bound claim's member reaches it beyond its own session (release, renew, carry).
    The console does: its principal always names its sign-in's own session, so the session does not tell (D615,
    D654). A token bound to a session stays bound to it. A token bound to none does (the device CLI, an admin
    token), except a delegated one, which reaches only the claims its own service account holds, never the person's
    laptop session's."""
    if principal.console_session_id is not None:
        return True
    if principal.session_id is not None:
        return False
    return principal.service_account_id is None or principal.service_account_id == claim.holder.service_account_id


def _connector_session(principal: Principal) -> bool:
    """A session through the connector (claude.ai, Claude Desktop chat, Cowork, ChatGPT): no device record."""
    return principal.session_id is not None and principal.device_label is DeviceLabel.CONNECTOR


_REVOCATION_REASONS = frozenset({"device_lost", "token_revoked"})


def _revocation(reason: str, device_id: uuid.UUID | None, token_id: uuid.UUID | None) -> str | None:
    """The ``ended_reason`` a revocation gives the claims a session held, or None for any other end: a device revoked
    for either reason ends them ``device_lost``, a token ``token_revoked`` (ADR 0052 decision 1)."""
    if device_id is not None:
        return "device_lost"
    if token_id is not None:
        return "token_revoked"
    return reason if reason in _REVOCATION_REASONS else None


def _carried_released(
    org_id: uuid.UUID,
    handoff_id: uuid.UUID,
    claims: Sequence[Claim],
    reason: str,
    *,
    device_id: uuid.UUID | None,
    lost: bool,
    token_id: uuid.UUID | None = None,
) -> CarriedClaimsReleased:
    """What one pending handoff lost to a revocation, for the handoff and its receivers (D323, D340)."""
    return CarriedClaimsReleased(
        org_id,
        handoff_id,
        tuple(claim.id for claim in claims),
        tuple(claim.resource_text() for claim in claims),
        reason,
        claims[0].project_id,
        device_id=device_id if reason == "device_lost" else None,
        lost=lost,
        token_id=token_id if reason == "token_revoked" else None,
    )


def _returns_to_holder(claim: Claim, now: dt.datetime) -> bool:
    """A carried claim goes back to its sender (R35.7): a work item lock always (items stay with the sender's
    member); a session-bound claim when its session, loaded with it, is live at ``now``: not ended or stale and its
    lease runs past ``now``. A connector session that went stale for presence still holds its connector claims
    (ADR 0040)."""
    if claim.lease_class is LeaseClass.MEMBER:
        return claim.holder.member_id is not None
    if claim.holder.session_id is None or claim.lease_class not in (LeaseClass.SESSION, LeaseClass.CONNECTOR):
        return False
    if claim.session_state == "ended":
        return False
    if claim.lease_class is LeaseClass.CONNECTOR and claim.session_state == "stale":
        return True
    return claim.session_live and claim.session_lease_end is not None and claim.session_lease_end > now


MEETING_EVERY_SECONDS: Final = 300.0
"""A session meets one claim at most once every 5 minutes in the journal (``claim.met``, D830)."""


class MeetingThrottle:
    """The meetings this replica journaled, by claim and meeting session, forgotten 5 minutes after: hooks check on
    every edit intent, and an agent that keeps meeting a claim writes one entry for it every 5 minutes."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._last: dict[tuple[uuid.UUID, uuid.UUID], float] = {}

    def due(self, claim_id: uuid.UUID, session_id: uuid.UUID) -> bool:
        """Whether this meeting is journaled now; a due one counts as journaled from now on."""
        now = self._clock()
        self._last = {key: at for key, at in self._last.items() if now - at < MEETING_EVERY_SECONDS}
        if (claim_id, session_id) in self._last:
            return False
        self._last[(claim_id, session_id)] = now
        return True


@service
class ClaimService:
    def __init__(
        self,
        scopes: ClaimScopes,
        reader: ClaimReader,
        leases: SessionLeases,
        projects: Projects,
        journal: Journal,
        facts: FactPublisher,
        clock: DatabaseClock,
        metrics: BatonMetrics | None = None,
    ) -> None:
        self._scopes = scopes
        self._reader = reader
        self._leases = leases
        self._projects = projects
        self._journal = journal
        self._facts = facts
        self._clock = clock
        self._metrics = metrics
        self.meetings = MeetingThrottle()

    # -- shared steps ----------------------------------------------------------------------------------------------
    async def _flush(self, work: _Work, attribution: Attribution) -> None:
        for project_id, events in work.events.items():
            chain = ChainRef.project(project_id) if project_id is not None else ChainRef.organization(work.org_id)
            await self._journal.record(work.org_id, chain, events, attribution, project_id=project_id)
        for notice in work.notices:
            if isinstance(notice, ItemLockChanged):  # who ended the lock, as its entry says (ADR 0051)
                notice = replace(notice, attribution=attribution)
            await self._facts.publish(notice)

    async def policy_for(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> CoordinationPolicy:
        return await self._policy(org_id, project_id)

    async def _policy(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> CoordinationPolicy:
        if project_id is None:
            return CoordinationPolicy()
        project = await self._projects.project(org_id, project_id)
        return project.policy if project is not None else CoordinationPolicy()

    def _notice(
        self,
        work: _Work,
        claim: Claim,
        kind: str,
        *,
        ends_at: dt.datetime | None = None,
        reason: str | None = None,
        by: uuid.UUID | None = None,
    ) -> None:
        work.notices.append(
            HolderNotice(
                work.org_id,
                claim.holder.session_id,
                claim.holder.member_id,
                claim.id,
                kind,
                claim.project_id,
                ends_at,
                reason,
                by,
                claim.resource_text() if kind in _NAMES_ITS_RESOURCE else None,
            )
        )

    @staticmethod
    def _granted(work: _Work, claim: Claim) -> None:
        """A new grant of a member's claim on a source, at once or from the queue, for execution to tell the other
        members' sessions live on its place (R10.3); a claim with no source or no member tells nobody."""
        if claim.source_id is None or claim.project_id is None or claim.holder.member_id is None:
            return
        branch = claim.branch_scope.key if claim.branch_scope is not None else EVERY_BRANCH_KEY
        work.notices.append(
            ClaimGranted(
                work.org_id,
                claim.id,
                claim.project_id,
                claim.source_id,
                claim.holder.member_id,
                claim.resource_text(),
                branch,
            )
        )

    async def _insert(self, scope: ClaimScope, claim: Claim) -> None:
        await scope.insert(claim)
        claim.stored = True

    async def _clear_and_promote(
        self,
        scope: ClaimScope,
        candidates: list[Claim],
        work: _Work,
        *,
        ended: Sequence[Claim] = (),
        anchor: Claim | None = None,
    ) -> int:
        """P7 and P8: expire what is due among ``candidates`` (conditionally, inside the scope lock), then promote
        the scope's waiters that a claim ended here (``ended`` or just expired) may have freed; returns how many it
        expired. ``anchor`` names the scope's queue when ``candidates`` may be empty."""
        expired = await self._expire_due(scope, candidates, work)
        freed = [*ended, *expired]
        target = anchor or next(iter(candidates), None) or next(iter(freed), None)
        if freed and target is not None:
            await self._promote(scope, target, work, freed)
        return len(expired)

    async def _expire_due(self, scope: ClaimScope, candidates: list[Claim], work: _Work) -> list[Claim]:
        """P7 for the due claims among ``candidates``; returns the ones that ended. A claim whose handoff's window
        ended goes back to its sender's live session instead (R35.7), whichever of the sweeper, a grant in the scope
        or the handoff's expiry reaches it first, so a live sender never loses it to the race; its successor is
        added to ``candidates``, so what is decided next in the scope sees it."""
        now = scope.decided_at
        found: list[tuple[Claim, str]] = []
        for claim, reason in due(candidates, now):
            if claim.carried_by_handoff_id is not None and _returns_to_holder(claim, now):
                await self._send_back(scope, claim, now, work, candidates)
                continue
            found.append((claim, reason))
        for claim, reason in found:
            work.end(claim, claim.expire(now=now, reason=reason))
            await scope.update(claim)
            self._notice(work, claim, "lapsed" if claim.lease_class is LeaseClass.PARKED else "expired")
            if claim.kind is ResourceKind.ITEM and claim.item_id is not None and claim.holder.member_id is not None:
                work.notices.append(ItemLockExpired(work.org_id, claim.item_id, claim.id, claim.holder.member_id))
        return [claim for claim, _ in found]

    async def _promote(self, scope: ClaimScope, anchor: Claim, work: _Work, freed: Sequence[Claim]) -> None:
        """P8: every waiting claim of the scope in queue order, decided by the domain's ``promotions``. A waiter that
        overlaps a claim ended in this transaction is decided on a fresh read of its own conflict candidates, the due
        ones expired first, never on the candidates of the request or claim that ended; any other waiter is still
        blocked by what blocked it, so it stays without a read. A waiter that stays blocks the later waiters it
        conflicts with (no overtaking), and a waiter granted here blocks those it conflicts with."""
        now = scope.decided_at
        ended = list(freed)
        waiters: list[Claim] = []
        held: dict[uuid.UUID, Claim] = {}
        staying: set[uuid.UUID] = set()
        for waiter in await self._reader.queue(work.org_id, anchor):
            if waiter.state is not ClaimState.WAITING:
                continue
            if expired := await self._expire_due(scope, [waiter], work):
                ended.extend(expired)
                continue
            waiters.append(waiter)
            if not any(waiter.overlaps(claim) for claim in ended):
                staying.add(waiter.id)
                continue
            candidates = await self._candidates(scope, waiter)
            others = [claim for claim in candidates if claim.id != waiter.id]
            ended.extend(await self._expire_due(scope, others, work))
            candidates.extend(claim for claim in others if claim not in candidates)  # a claim sent back (R35.7)
            held.update((claim.id, claim) for claim in candidates if claim.state is not ClaimState.WAITING)
        for waiter in promotions([*held.values(), *waiters], now, staying=staying):
            policy = await self._policy(work.org_id, waiter.project_id)
            token = await scope.next_fencing_token()
            work.add(
                waiter.project_id,
                waiter.grant(
                    token=token,
                    now=now,
                    max_hold=policy.max_hold,
                    lock_time=policy.lock_time,
                    via="queue",
                    connector_lease=policy.connector_claim_lease,
                ),
            )
            await scope.update(waiter)
            if waiter.lease_class in (LeaseClass.SESSION, LeaseClass.CONNECTOR) and waiter.holder.session_id:
                await self._extend(work.org_id, waiter.holder.session_id, policy.lease_time, now, [waiter])
            self._notice(work, waiter, "granted_from_queue")
            self._granted(work, waiter)

    async def _extend(
        self,
        org_id: uuid.UUID,
        session_id: uuid.UUID,
        lease_time: dt.timedelta,
        now: dt.datetime,
        claims: Sequence[Claim],
    ) -> dt.datetime:
        """Extend a session's lease and carry the new end into the claims this transaction still decides with, so
        a claim granted a moment ago (a promoted waiter) is live for the decisions that follow it."""
        lease_end = await self._leases.extend(org_id, session_id, lease_time, now)
        for claim in claims:
            if (
                claim.lease_class in (LeaseClass.SESSION, LeaseClass.CONNECTOR)
                and claim.holder.session_id == session_id
            ):
                claim.session_lease_end = lease_end
        return lease_end

    async def _open_one(self, org_id: uuid.UUID, scope: str) -> ClaimScope:
        return (await self._scopes.open(org_id, [scope]))[scope]

    async def _locked_claim(self, principal: Principal, claim_id: uuid.UUID) -> tuple[ClaimScope, Claim, list[Claim]]:
        """The claim read again inside its scope lock, with its own conflict candidates (as a request reads them):
        what a release, withdrawal or break expires before it promotes, never every claim of the scope, which in a
        busy repository is thousands of rows read and mapped inside the lock for each renew or release. Promotion
        reads each waiter's own candidates again (P8)."""
        found = await self._reader.get(principal.org_id, claim_id)
        if found is None or not await self._visible(principal, found):
            raise NotFound("claim")
        scope = await self._open_one(principal.org_id, found.scope)
        candidates = await self._candidates(scope, found)
        current = next((claim for claim in candidates if claim.id == claim_id), None)
        if current is None:
            current = await self._reader.get(principal.org_id, claim_id)
            if current is None:
                raise NotFound("claim")
        return scope, current, candidates

    async def readable_projects(
        self, principal: Principal, claims: Sequence[Claim], *, shown: Sequence[Claim] = ()
    ) -> frozenset[uuid.UUID]:
        """The projects of ``claims`` the reader may see (``visibility.readable_projects`` on this service's
        portfolio)."""
        return await readable_projects(self._projects, principal, claims, shown=shown)

    async def _visible(self, principal: Principal, claim: Claim) -> bool:
        if claim.project_id is None:
            return True
        return (
            principal.can_see_project(claim.project_id)
            and await self._projects.role_of(principal, claim.project_id) is not None
        )

    def _token_rejected(self, principal: Principal, claim: Claim, presented: int, operation: str) -> DomainError:
        """409 ``claim-no-longer-held``, and ``claim.token_rejected`` journaled after the rollback (R4.8)."""
        error = Conflict(
            ProblemType.CLAIM_NO_LONGER_HELD,
            "The claim is no longer held with this token.",
            extensions={
                "claim_state": claim.state.value,
                "successor_claim": encode("clm", claim.successor_claim_id) if claim.successor_claim_id else None,
            },
        )
        event = claim.event(
            "claim.token_rejected",
            {"presented_token": presented, "current_state": claim.state.value, "operation": operation},
            writes=False,
        )

        async def record() -> None:
            await self._journal.record(
                principal.org_id,
                ChainRef.project(claim.project_id) if claim.project_id else ChainRef.organization(principal.org_id),
                [event],
                principal.attribution(),
                project_id=claim.project_id,
            )

        return error.recording(record)

    # -- P1 --------------------------------------------------------------------------------------------------------
    async def build(
        self, principal: Principal, spec: ClaimSpec, *, probe: bool = False
    ) -> tuple[Claim, PathProject | None]:
        """P1 step 1: validate and normalize the request outside the decision. A ``probe`` is the resource of a
        read-only check: it needs neither the claims scope nor a session."""
        holder = await self._holder(principal, spec)
        # The work scope locks work items (R24.1); every other claim needs the claims scope.
        allowed = principal.has_scope(Scope.CLAIMS) or (
            spec.kind is ResourceKind.ITEM and principal.has_scope(Scope.WORK)
        )
        if not probe and not allowed:
            raise Forbidden("The claims scope is required.", slug=ProblemType.INSUFFICIENT_SCOPE)
        now = await self._clock.now()
        claim = Claim(
            org_id=principal.org_id,
            id=uuid7(),
            kind=spec.kind,
            scope="",
            lease_class=LeaseClass.SESSION,
            holder=holder,
            mode=spec.mode,
            state=ClaimState.WAITING,
            requested_at=now,
            project_id=spec.project_id,
            auto=spec.auto,
            created_via=spec.created_via,
            linked_branch=spec.linked_branch,
            reason=TextField("reason", spec.reason, principal.member_id) if spec.reason else None,
            stored=False,
        )
        if claim.project_id is None and holder.session_id is not None and spec.kind is not ResourceKind.PATH:
            # Only a path claim names its project, through its source's binding; any other resource belongs to the
            # project its session works in, so a project with no source holds its sessions' claims (R41.6).
            claim.project_id = await self._leases.project_of(principal.org_id, holder.session_id)
        project: PathProject | None = None
        if spec.kind is ResourceKind.PATH:
            project = await self._build_path(principal, spec, claim)
        elif spec.kind in (ResourceKind.DOC, ResourceKind.DOC_PART):
            self._build_document(spec, claim)
            await self._place_document(principal, spec, claim)
        elif spec.kind is ResourceKind.DATASET:
            if spec.dataset is None:
                raise ValidationFailed("A dataset claim names its dataset.", errors=[("/resource/dataset", "missing")])
            try:
                dataset = parse_dataset(spec.dataset.namespace, spec.dataset.name, spec.dataset.partition)
            except InvalidResourceError as error:
                slug = ProblemType.CREDENTIALS_IN_ADDRESS if error.reason == "credentials-in-address" else None
                raise ValidationFailed(error.detail, errors=[("/resource/dataset", error.reason)], slug=slug) from error
            claim.dataset_namespace, claim.dataset_name, claim.partition = (
                dataset.namespace,
                dataset.name,
                dataset.partition,
            )
            claim.enforcement = ClaimEnforcement.ADVISORY
            if claim.project_id is not None:  # its source, found by its address in the project's bindings (D271)
                claim.source_id = await self._projects.dataset_source(
                    principal.org_id, claim.project_id, dataset.namespace, dataset.name
                )
        elif spec.kind is ResourceKind.NAMED:
            try:
                claim.named_key = validate_named_resource(spec.named_kind or "", spec.named_name or "")
            except InvalidResourceError as error:
                raise ValidationFailed(error.detail, errors=[("/resource/named", error.reason)]) from error
        elif spec.kind is ResourceKind.ITEM:
            if spec.item_id is None:
                raise ValidationFailed("An item lock names its item.", errors=[("/resource/item", "missing")])
            claim.item_id = spec.item_id
            claim.mode = Mode.EXCLUSIVE
        else:
            if spec.activity_id is None:
                raise ValidationFailed(
                    "An activity claim names its activity.", errors=[("/resource/activity", "missing")]
                )
            claim.activity_id = spec.activity_id
        claim.lease_class = lease_class_of(
            claim.kind, git_path=claim.is_git_path, connector_session=_connector_session(principal)
        )
        if probe:
            pass
        elif claim.lease_class is LeaseClass.MEMBER:
            if principal.member_id is None:
                raise Forbidden("A work item lock is held by a member.")
        elif holder.session_id is None:
            raise ValidationFailed("A claim is held by a session; start one first.", slug=ProblemType.SESSION_REQUIRED)
        if claim.project_id is not None:
            role = await self._projects.role_of(principal, claim.project_id)
            if not principal.can_see_project(claim.project_id) or role is None:
                raise NotFound("project")
            if not probe and role is ProjectRole.VIEWER:
                raise Forbidden(VIEWER_REFUSAL)
            if project is None:
                project = await self._projects.project(principal.org_id, claim.project_id)
                if project is not None and project.archived:
                    raise Forbidden(archived_refusal(project.name), slug=ProblemType.ARCHIVED_PROJECT)
        wait_time = spec.wait_time or DEFAULT_WAIT
        if spec.wait and not MIN_WAIT <= wait_time <= MAX_WAIT:
            raise ValidationFailed("wait_time is 1 minute to 8 hours.", errors=[("/wait_minutes", "out of range")])
        claim.scope = scope_of(claim)
        if claim.synced_library is not None and project is not None:
            claim.scope = await self._library_scope(principal, project, claim)
        return claim, project

    async def _holder(self, principal: Principal, spec: ClaimSpec) -> Holder:
        """The caller, or the session the request names when its token is bound to none (one of its member's)."""
        if spec.session_id is None or spec.session_id == principal.session_id:
            holder = holder_of(principal)
            return Holder(
                holder.session_id, holder.member_id, holder.service_account_id, spec.lane_id or holder.lane_id
            )
        await self._named_session(principal, spec.session_id)
        return Holder(spec.session_id, principal.member_id, principal.service_account_id, spec.lane_id)

    async def in_session(self, principal: Principal, session_id: uuid.UUID | None) -> Principal:
        """The caller acting in the session a check names, by the same rule as a claim's holder (D315): the token's
        own session, or, from a token bound to none, a session of the caller's own member that has not ended."""
        if session_id is None or session_id == principal.session_id:
            return principal
        await self._named_session(principal, session_id)
        return replace(principal, session_id=session_id)

    async def _named_session(self, principal: Principal, session_id: uuid.UUID) -> None:
        """A session other than the token's: only from a token bound to none, and only a live one of its member;
        another member's session and an ended one answer as unknown. A delegated token names only a session its own
        service account opened (D677): the person's laptop session answers as unknown too, so a request or a check
        that names it neither reaches that session's claims nor moves its lease."""
        if principal.session_id is not None:
            raise Forbidden("A token bound to a session claims and checks for that session only.")
        holder = await self._leases.holder_of(principal.org_id, session_id)
        if holder is None or holder.member_id is None or holder.member_id != principal.member_id:
            raise NotFound("session")
        if principal.service_account_id is not None and holder.service_account_id != principal.service_account_id:
            raise NotFound("session")

    async def _build_path(self, principal: Principal, spec: ClaimSpec, claim: Claim) -> PathProject:
        if spec.source_id is None or not spec.patterns:
            raise ValidationFailed(
                "A path claim names a source and 1 to 100 patterns.", errors=[("/resource/patterns", "empty")]
            )
        if len(spec.patterns) > MAX_PATTERNS:
            raise ValidationFailed("At most 100 patterns per claim.", slug=ProblemType.TOO_MANY_PATTERNS)
        try:
            probe = parse_pattern(spec.patterns[0])
        except InvalidPatternError as error:
            raise ValidationFailed(
                error.detail, errors=[("/resource/patterns/0", error.reason)], slug=ProblemType.INVALID_PATTERN
            ) from error
        project = await self._projects.project_of_path(principal.org_id, spec.source_id, probe.prefix_key or "")
        if project is None:
            raise ValidationFailed("The source is bound to no project.", errors=[("/resource/source", "unknown")])
        policy = project.policy
        exempt = policy.exempt()
        patterns: list[ClaimPattern] = []
        for index, text in enumerate(spec.patterns):
            try:
                pattern = parse_pattern(text, case_sensitive=policy.case_sensitive)
            except InvalidPatternError as error:
                raise ValidationFailed(
                    error.detail,
                    errors=[(f"/resource/patterns/{index}", error.reason)],
                    slug=ProblemType.INVALID_PATTERN,
                ) from error
            exempt_exact = pattern.is_literal and any(p.covers_path(pattern.key[:-1]) for p in exempt)
            if spec.auto and exempt_exact:
                raise ValidationFailed(
                    "An exempt path is never claimed automatically.",
                    errors=[(f"/resource/patterns/{index}", "exempt")],
                )
            patterns.append(ClaimPattern(pattern, exempt_exact=exempt_exact))
        if len(spec.patterns) > 1:
            # each pattern lies in its own project's binding (D949): a claim holds the paths of one project only, and
            # the answer is the same whether or not the caller may see the other project
            prefixes = [parse_pattern(text).prefix_key or "" for text in spec.patterns]
            found = await self._projects.projects_of_paths(principal.org_id, spec.source_id, prefixes)
            for index, prefix in enumerate(prefixes):
                own = found.get(prefix)
                if own is None or own.project_id != project.project_id:
                    raise ValidationFailed(
                        "Each pattern of a claim lies in the claim's project; claim another project's paths apart.",
                        errors=[(f"/resource/patterns/{index}", "another project")],
                    )
        folder = project.source_kind != "git"
        try:
            branch = parse_pattern(
                "**" if folder else spec.branch_scope, case_sensitive=policy.case_sensitive, branch=True
            )
        except InvalidPatternError as error:
            raise ValidationFailed(
                error.detail, errors=[("/resource/branches", error.reason)], slug=ProblemType.INVALID_PATTERN
            ) from error
        claim.source_id = spec.source_id
        claim.patterns = tuple(patterns)
        claim.branch_scope = branch
        claim.project_id = project.project_id
        claim.enforcement = ClaimEnforcement.ADVISORY if folder else ClaimEnforcement.ENFORCED
        if folder and project.base_uri is not None:
            home = await self._projects.document_home(principal.org_id, project.project_id, uri=project.base_uri)
            claim.doc_uri = home.uri_key if home is not None else normalize_document_uri(project.base_uri)
        if project.archived:
            named = await self._projects.project(principal.org_id, project.project_id)
            name = named.name if named is not None else None
            raise Forbidden(archived_refusal(name), slug=ProblemType.ARCHIVED_PROJECT)
        if policy.enforcement is Enforcement.ENFORCE and any(p.pattern.root_like for p in patterns):
            role = await self._projects.role_of(principal, project.project_id)
            if role is not ProjectRole.MAINTAINER and principal.org_role is not OrgRole.ADMIN:
                named = await self._projects.project(principal.org_id, project.project_id)
                raise Forbidden(
                    root_claim_refusal(project.source_kind, named.name if named is not None else None),
                    slug=ProblemType.ROOT_CLAIM_NEEDS_MAINTAINER,
                )
        return project

    @staticmethod
    def _build_document(spec: ClaimSpec, claim: Claim) -> None:
        if spec.document is not None:
            claim.doc_uri = spec.document
        else:
            try:
                claim.doc_uri = normalize_document_uri(spec.doc_uri or "")
            except InvalidResourceError as error:
                slug = ProblemType.CREDENTIALS_IN_ADDRESS if "credentials" in error.detail else None
                raise ValidationFailed(error.detail, errors=[("/resource/uri", error.reason)], slug=slug) from error
        if spec.kind is ResourceKind.DOC_PART:
            if spec.part is None:
                raise ValidationFailed("A part claim names its part.", errors=[("/resource/part", "missing")])
            part = spec.part
            try:
                selector = parse_part(
                    part.scheme,
                    id=part.id,
                    path=part.path,
                    sheet=part.sheet,
                    range=part.range,
                    pages=part.pages,
                    quote=part.quote,
                    label=part.label,
                )
            except InvalidResourceError as error:
                raise ValidationFailed(
                    error.detail, errors=[("/resource/part", error.reason)], slug=ProblemType.INVALID_PATTERN
                ) from error
            claim.part_scheme, claim.part_value, claim.part_label = (
                selector.scheme.value,
                selector.value,
                selector.label,
            )
        claim.enforcement = ClaimEnforcement.ADVISORY

    async def _library_scope(self, principal: Principal, project: PathProject, claim: Claim) -> str:
        """The scope a synced folder's path claim locks: its library's (``doc:<source uuid>`` for a library that is
        a documents source of the project, else the scope of the library's address), so a file and the document it
        syncs meet in one scope lock (ADR 0031 decision 5, D75)."""
        home = (
            await self._projects.document_home(principal.org_id, project.project_id, uri=project.base_uri)
            if project.base_uri is not None
            else None
        )
        if home is not None:
            return f"doc:{home.source_id}"
        return f"doc:{document_authority(claim.synced_library or '')}"

    async def _candidates(self, scope: ClaimScope, request: Claim) -> list[Claim]:
        """The scope's claims that could matter to ``request``. In a library's scope, where a synced folder's paths and
        the library's documents meet (D75), a path request sees every claim of the scope, and the documents named
        by a provider id get their key in the library to compare with."""
        if not scope.scope.startswith("doc:"):
            return await scope.candidates(request)
        found = await scope.candidates(None if request.kind is ResourceKind.PATH else request)
        if request.kind is ResourceKind.PATH or any(claim.kind is ResourceKind.PATH for claim in found):
            await self._library_keys(request.org_id, [request, *found])
        return found

    async def _library_keys(self, org_id: uuid.UUID, claims: Sequence[Claim]) -> None:
        """Each document claim named by a provider id learns its URI key from its library's alias, once per id."""
        homes: dict[tuple[uuid.UUID, str], str | None] = {}
        for claim in claims:
            name = claim.doc_uri
            if claim.kind not in (ResourceKind.DOC, ResourceKind.DOC_PART) or claim.library_key is not None:
                continue
            if name is None or "://" in name or claim.project_id is None:
                continue
            wanted = (claim.project_id, name)
            if wanted not in homes:
                home = await self._projects.document_home(org_id, claim.project_id, provider_id=name)
                homes[wanted] = home.uri_key if home is not None else None
            claim.library_key = homes[wanted]

    async def _place_document(self, principal: Principal, spec: ClaimSpec, claim: Claim) -> None:
        """Inside a registered library of the claim's project (ADR 0031 decisions 2 and 5), a document is compared
        under its provider id when the library knows one, else under its key in the library (its path casefolded in
        a case-insensitive library), and every claim of the library locks the library's one scope. A document named
        by an address its key folds keeps that address, as the person sent it, for people to read."""
        if claim.project_id is None or claim.doc_uri is None:
            return
        if spec.document is not None:
            home = await self._projects.document_home(principal.org_id, claim.project_id, provider_id=claim.doc_uri)
        else:
            home = await self._projects.document_home(principal.org_id, claim.project_id, uri=claim.doc_uri)
        if home is None:
            return
        sent = claim.doc_uri
        claim.source_id = home.source_id
        claim.doc_uri = home.provider_id or (sent if spec.document is not None else home.uri_key)
        claim.library_key = home.uri_key
        if spec.document is None and home.provider_id is None and sent != home.uri_key:
            claim.doc_display_uri = sent

    def _measured(self, operation: Literal["check", "claim"], paths: int, started: float) -> None:
        """NFR-14's check latency: one claim check or claim request, from every surface that sends it."""
        if self._metrics is not None:
            self._metrics.claim_checked(operation, paths, time.perf_counter() - started)

    async def request(self, principal: Principal, spec: ClaimSpec) -> ClaimResult:
        """P1 inside the open unit of work: lock, clear and promote, decide, write, journal; timed in the check
        latency metric."""
        started = time.perf_counter()
        try:
            return await self._request(principal, spec)
        finally:
            self._measured("claim", len(spec.patterns), started)

    async def _request(self, principal: Principal, spec: ClaimSpec) -> ClaimResult:
        claim, project = await self.build(principal, spec)
        policy = project.policy if project is not None else await self._policy(principal.org_id, claim.project_id)
        scope = await self._open_one(principal.org_id, claim.scope)
        work = _Work(principal.org_id)
        result = await self._request_in_scope(scope, claim, spec, policy, work)
        await self._flush(work, _in_holder_session(principal, claim, await self._named_agent(principal, claim)))
        return result

    async def _named_agent(self, principal: Principal, claim: Claim) -> uuid.UUID | None:
        """The agent of the session a claim from a token bound to no session names, read as the holder was."""
        if principal.session_id is not None or claim.holder.session_id is None:
            return None
        holder = await self._leases.holder_of(principal.org_id, claim.holder.session_id)
        return holder.agent_id if holder is not None else None

    async def _request_in_scope(
        self, scope: ClaimScope, claim: Claim, spec: ClaimSpec, policy: CoordinationPolicy, work: _Work
    ) -> ClaimResult:
        candidates = await self._candidates(scope, claim)
        if expired := await self._expire_due(scope, candidates, work):
            # A claim this grant stepped over ended here: its waiters go first (P1 step 3, P8), then the request
            # is decided on what the scope holds now.
            await self._promote(scope, claim, work, expired)
            candidates = await self._candidates(scope, claim)
        decision = decide_request(claim, candidates, now=scope.decided_at, policy=policy, wait=spec.wait)
        return await self._apply(scope, claim, spec, policy, decision, work)

    async def _store_reason(self, org_id: uuid.UUID, claim: Claim) -> None:
        """A new claim row's reason becomes one stored text before the row and its entry are written, so the row
        names it (``reason_text_id``), every later read loads it (a conflict answer frames it, R6.3) and the grant
        entry references the same text instead of storing a copy."""
        reason = claim.reason
        if reason is None or reason.text_id is not None:
            return
        claim.reason = await self._journal.store_text(
            org_id, "reason", reason.text, author_member_id=reason.author_member_id, limit=CLAIM_REASON_LIMIT
        )

    async def _apply(
        self,
        scope: ClaimScope,
        claim: Claim,
        spec: ClaimSpec,
        policy: CoordinationPolicy,
        decision: RequestDecision,
        work: _Work,
    ) -> ClaimResult:
        now = scope.decided_at
        session_id = claim.holder.session_id
        listed = tuple(other.id for other in decision.listed)
        if decision.outcome in (Outcome.RENEWED, Outcome.COVERED):
            existing = decision.existing
            assert existing is not None  # noqa: S101 - set for these outcomes by decide_request
            if existing.lease_class in (LeaseClass.SESSION, LeaseClass.CONNECTOR) and session_id is not None:
                await self._extend(work.org_id, session_id, policy.lease_time, now, [existing])
            return ClaimResult(
                decision.outcome, existing, listed=decision.listed, decided_at=now, possible=decision.possible
            )
        if decision.outcome is Outcome.UPGRADE:
            existing = decision.existing
            assert existing is not None  # noqa: S101 - set for an upgrade by decide_request
            work.add(existing.project_id, existing.upgrade(token=await scope.next_fencing_token()))
            await scope.update(existing)
            if session_id is not None:
                await self._extend(work.org_id, session_id, policy.lease_time, now, [existing])
            return ClaimResult(Outcome.UPGRADE, existing, decided_at=now)
        if decision.outcome in (Outcome.GRANT, Outcome.WARN):
            if decision.outcome is Outcome.WARN:
                claim.mode = Mode.INTENT
            await self._store_reason(work.org_id, claim)
            token = await scope.next_fencing_token()
            via = "advise_intent" if decision.outcome is Outcome.WARN else "request"
            event = claim.grant(
                token=token,
                now=now,
                max_hold=policy.max_hold,
                lock_time=policy.lock_time,
                via=via,
                listed=listed,
                connector_lease=policy.connector_claim_lease,
            )
            work.add(claim.project_id, _with_paths(event, claim, "claimed"))
            await self._insert(scope, claim)
            self._granted(work, claim)
            if claim.lease_class in (LeaseClass.SESSION, LeaseClass.CONNECTOR) and session_id is not None:
                await self._extend(work.org_id, session_id, policy.lease_time, now, [claim])
            if decision.outcome is Outcome.WARN and claim.patterns:
                work.add(
                    claim.project_id,
                    EntryDraft(
                        "edit.inside_foreign_claim",
                        "session",
                        session_id or claim.id,
                        {
                            "path": claim.patterns[0].text,
                            "claims": [other.id for other in decision.conflicts],
                            "level": "advise",
                            "decision": "warned",
                        },
                    ),
                )
            return ClaimResult(
                decision.outcome, claim, decision.conflicts, decision.listed, decided_at=now, possible=decision.possible
            )
        if decision.outcome is Outcome.QUEUE:
            wait_until = now + (spec.wait_time or DEFAULT_WAIT)
            await self._store_reason(work.org_id, claim)
            work.add(
                claim.project_id,
                claim.queue(
                    now=now,
                    wait_until=wait_until,
                    position=decision.position or 1,
                    blocked_by=[other.id for other in decision.blocked_by],
                ),
            )
            await self._insert(scope, claim)
            return ClaimResult(
                Outcome.QUEUE, claim, decision.conflicts, decision.listed, decision.position, now, decision.possible
            )
        reason = decision.deny_reason or "conflict"
        await self._store_reason(work.org_id, claim)
        work.add(
            claim.project_id, claim.deny(now=now, reason=reason, conflicts=[other.id for other in decision.conflicts])
        )
        await self._insert(scope, claim)
        return ClaimResult(
            Outcome.DENY, claim, decision.conflicts, decision.listed, decided_at=now, possible=decision.possible
        )

    # -- P2 --------------------------------------------------------------------------------------------------------
    async def check(
        self,
        principal: Principal,
        *,
        source_id: uuid.UUID | None,
        branch: str | None,
        paths: Sequence[str],
        mode: Mode | None = None,
        held_tokens: Sequence[HeldToken] = (),
        auto_claim: bool = False,
        reason: str | None = None,
        resources: Sequence[ClaimSpec] = (),
        own_branch: str | None = None,
    ) -> CheckResult:
        """Read-only unless ``auto_claim``: one candidate query, then the per-path test (no scope lock); resources
        that are not paths are checked on their scope's live claims. Another session's claim it meets is journaled
        after the check's unit, in one of its own (``claim.met``). Timed in the check latency metric by its number
        of paths and resources."""
        started = time.perf_counter()
        try:
            return await self._check(
                principal,
                source_id=source_id,
                branch=branch,
                paths=paths,
                mode=mode,
                held_tokens=held_tokens,
                auto_claim=auto_claim,
                reason=reason,
                resources=resources,
                own_branch=own_branch,
            )
        finally:
            self._measured("check", len(paths) + len(resources), started)

    async def _check(
        self,
        principal: Principal,
        *,
        source_id: uuid.UUID | None,
        branch: str | None,
        paths: Sequence[str],
        mode: Mode | None,
        held_tokens: Sequence[HeldToken],
        auto_claim: bool,
        reason: str | None,
        resources: Sequence[ClaimSpec],
        own_branch: str | None,
    ) -> CheckResult:
        if len(paths) > MAX_PATHS_PER_CHECK:
            raise ValidationFailed("At most 10,000 paths per check.", slug=ProblemType.TOO_MANY_PATHS)
        if auto_claim and not principal.has_scope(Scope.CLAIMS):
            raise Forbidden("auto_claim needs the claims scope.", slug=ProblemType.INSUFFICIENT_SCOPE)
        if own_branch is not None and (auto_claim or principal.session_id is not None):
            raise ValidationFailed(
                "own_branch is for a check without a session and without auto_claim.",
                errors=[("/own_branch", "only without session and auto_claim")],
            )
        now = await self._clock.now()
        for index, path in enumerate(paths):
            try:
                validate_wire_path(path)
            except InvalidPathError as error:
                raise ValidationFailed(
                    error.detail, errors=[(f"/paths/{index}", error.reason)], slug=ProblemType.INVALID_PATH
                ) from error
        caller = holder_of(principal)
        answers: list[PathCheck] = []
        enforcement = Enforcement.ADVISE
        claimed: list[ClaimResult] = []
        viewer_refused = False
        sources: Mapping[uuid.UUID, SourceInfo] = {}
        if paths:
            if source_id is None:
                raise ValidationFailed("A check of paths names its source.", errors=[("/source", "required")])
            path_answers, enforcement, claimed, viewer_refused, sources = await self._check_paths(
                principal, source_id, branch, paths, mode, auto_claim, reason, own_branch, now
            )
            answers.extend(path_answers)
        for spec in resources:
            probe, project = await self.build(principal, spec, probe=True)
            if project is not None and probe.kind.value not in project.policy.kinds_needing_claims:
                answers.append(PathCheck(probe.resource_key(), PathAnswer.NO_CLAIM_REQUIRED, resource=probe))
                continue
            candidates = await self._reader.scope_claims(principal.org_id, probe.scope, probe)
            answers.append(check_resource(probe, candidates, caller=caller, mode=mode or probe.mode, now=now))
        await self._journal_meetings(principal, answers)
        lost = await self._lost(principal, held_tokens, now)
        return CheckResult(tuple(answers), lost, tuple(claimed), now, enforcement, viewer_refused, sources)

    async def _journal_meetings(self, principal: Principal, answers: Sequence[PathCheck]) -> None:
        """``claim.met`` (contention, D830): each claim of another session that a check met in conflict, journaled
        as the checker, at most once per claim and session every 5 minutes on this replica, in a unit of its own once
        the check's unit commits: a check reads, and its unit may be read-only."""
        session_id = principal.session_id
        if session_id is None:
            return
        work = _Work(principal.org_id)
        for answer in answers:
            if answer.answer is not PathAnswer.CONFLICT:
                continue
            for claim in answer.claims:
                if claim.holder.session_id == session_id or not self.meetings.due(claim.id, session_id):
                    continue
                payload: dict[str, Any] = {"by_session": session_id}
                if answer.resource is None:
                    payload["path"] = answer.path
                work.add(claim.project_id, claim.event("claim.met", payload, writes=False))
        if not work.events:
            return
        attribution = principal.attribution()

        async def journal() -> None:
            await self._flush(work, attribution)

        async def unit() -> None:
            await TransactionTemplate(isolation=Isolation.READ_COMMITTED).execute(journal)

        if not is_transaction_active():  # as pyfly's after_commit runs a callback outside a unit: at once
            await journal()
            return
        await after_commit(unit)

    async def _check_paths(
        self,
        principal: Principal,
        source_id: uuid.UUID,
        branch: str | None,
        paths: Sequence[str],
        mode: Mode | None,
        auto_claim: bool,
        reason: str | None,
        own_branch: str | None,
        now: dt.datetime,
    ) -> tuple[list[PathCheck], Enforcement, list[ClaimResult], bool, Mapping[uuid.UUID, SourceInfo]]:
        """The answer per path, each under the policy of the project whose binding covers it (D949), the check's
        enforcement, what ``auto_claim`` claimed, whether a viewer's auto-claim claimed nothing because a viewer
        never claims (ADR 0048), and the source as read with its bindings. A path no binding covers, or in a project
        the caller may not see, answers
        not_coordinated and changes no other path's answer. Where paths conflict or a claim is refused, the projects
        of those paths decide the enforcement (enforce when one of them enforces); otherwise the first coordinated
        path's project does."""
        found, roles = await self._projects.projects_and_roles_of_paths(principal, source_id, paths)
        groups: dict[uuid.UUID, tuple[PathProject, list[str]]] = {}
        for path in dict.fromkeys(paths):
            project = found.get(path)
            if project is not None and principal.can_see_project(project.project_id) and project.project_id in roles:
                groups.setdefault(project.project_id, (project, []))[1].append(path)
        own = await self._own_branch(principal, source_id, own_branch)
        answered: dict[str, PathCheck] = {}
        claimed: list[ClaimResult] = []
        refused_any = False
        first: Enforcement | None = None
        contested: list[Enforcement] = []
        for project_id, (project, group) in groups.items():
            answers, taken, refused = await self._check_in_project(
                principal, source_id, branch, project, roles[project_id], group, mode, auto_claim, reason, own, now
            )
            answered.update((answer.path, answer) for answer in answers)
            claimed += taken
            refused_any = refused_any or refused
            first = first or project.policy.enforcement
            if refused or any(answer.answer is PathAnswer.CONFLICT for answer in answers):
                contested.append(project.policy.enforcement)
        checks = [answered.get(path) or PathCheck(path, PathAnswer.NOT_COORDINATED) for path in paths]
        if contested:
            final = Enforcement.ENFORCE if Enforcement.ENFORCE in contested else Enforcement.ADVISE
        else:
            final = first or Enforcement.ADVISE
        sources = {project.source.id: project.source for project in found.values() if project.source is not None}
        return checks, final, claimed, refused_any, sources

    async def _own_branch(
        self, principal: Principal, source_id: uuid.UUID, own_branch: str | None
    ) -> Callable[[Claim], bool] | None:
        """Whether a claim is held on the caller's own branch (a check without a session names it)."""
        if own_branch is None:
            return None
        sessions, members = await self._leases.on_branch(principal.org_id, source_id, own_branch)

        def on_own_branch(claim: Claim) -> bool:
            if claim.lease_class is LeaseClass.MEMBER:
                return claim.holder.member_id in members
            return claim.holder.session_id in sessions

        return on_own_branch

    async def _check_in_project(
        self,
        principal: Principal,
        source_id: uuid.UUID,
        branch: str | None,
        project: PathProject,
        role: ProjectRole,
        paths: Sequence[str],
        mode: Mode | None,
        auto_claim: bool,
        reason: str | None,
        own: Callable[[Claim], bool] | None,
        now: dt.datetime,
    ) -> tuple[list[PathCheck], list[ClaimResult], bool]:
        """The paths of one project, under its policy: one candidate read, the per-path test, then the automatic
        claims; and whether a viewer's auto-claim claimed nothing."""
        policy = project.policy
        if ResourceKind.PATH.value not in policy.kinds_needing_claims:
            return [PathCheck(path, PathAnswer.NO_CLAIM_REQUIRED) for path in paths], [], False
        keys = {path: path_key(path, case_sensitive=policy.case_sensitive) for path in paths}
        prefixes = sorted({ancestor for key in keys.values() for ancestor in ancestor_keys(key)})
        candidates = await self._reader.check_candidates(principal.org_id, source_id, prefixes)
        caller = holder_of(principal)
        branch_key = parse_pattern(branch, case_sensitive=policy.case_sensitive, branch=True).key if branch else None
        answers = check_paths(
            [(path, keys[path]) for path in paths],
            branch_key,
            candidates,
            caller=caller,
            mode=mode or policy.auto_mode,
            exempt=policy.exempt(),
            shared=policy.shared() if mode is None else (),
            now=now,
            own=own,
        )
        claimed: list[ClaimResult] = []
        viewer_refused = auto_claim and role is ProjectRole.VIEWER
        if auto_claim and not viewer_refused:
            for answer in answers:
                # Others' compatible claims do not stop the automatic claim: two sessions share a shared-by-default
                # file (R8.7), as two intent claims share one (R5.8). Where the project advises, an edit inside
                # another's claim is claimed too, and P1 grants it as an intent claim and journals it (R8.3).
                advised = answer.answer is PathAnswer.CONFLICT and policy.enforcement is Enforcement.ADVISE
                if answer.answer in (PathAnswer.OK, PathAnswer.LISTED) or advised:
                    spec = ClaimSpec(
                        kind=ResourceKind.PATH,
                        mode=auto_mode_for(keys[answer.path], policy),
                        source_id=source_id,
                        patterns=(answer.path,),
                        branch_scope="**",
                        auto=True,
                        created_via="hook",
                        reason=reason,
                    )
                    claimed.append(await self.request(principal, spec))
        return list(answers), claimed, viewer_refused

    async def _lost(self, principal: Principal, held: Sequence[HeldToken], now: dt.datetime) -> tuple[LostToken, ...]:
        """The caller's claims whose tokens it sent and that ended, with the reason, when, and the new holder of a
        transferred one (R4.9, R13.5). A presented token counts only for the caller's own claims (C-BE-13): any
        other id answers released, saying nothing about it; a claim the caller still holds is not lost."""
        lost: list[LostToken] = []
        caller = holder_of(principal)
        for item in held:
            claim = await self._reader.get(principal.org_id, item.claim_id)
            mine = claim is not None and (
                claim.same_holder(caller)
                or (caller.session_id is not None and claim.holder.session_id == caller.session_id)
            )
            if claim is None or not mine:
                lost.append(LostToken(item.claim_id, "released", None, now))
                continue
            if claim.live(now):
                continue
            successor = (
                await self._reader.get(principal.org_id, claim.successor_claim_id)
                if claim.successor_claim_id
                else await self._held_now(principal.org_id, claim, caller, now)
            )
            reason = {
                ClaimState.TRANSFERRED: "transferred",
                ClaimState.BROKEN: "broken",
                ClaimState.RELEASED: "released",
            }.get(claim.state, "expired")
            lost.append(
                LostToken(
                    claim.id,
                    reason,
                    successor,
                    claim.ended_at or now,
                    claim.resource_text(),
                    tuple(pattern.text for pattern in claim.patterns),
                )
            )
        return tuple(lost)

    async def _held_now(self, org_id: uuid.UUID, claim: Claim, caller: Holder, now: dt.datetime) -> Claim | None:
        """Who holds an ended claim's resource now when no claim succeeded it: the live claim of another holder that
        overlaps it, granted first (UC-6 1b). The caller's own claim, an automatic claim that took the resource back,
        leaves it free."""
        others = [
            other
            for other in await self._reader.scope_claims(org_id, claim.scope, claim)
            if other.id != claim.id and other.live(now) and not other.same_holder(caller) and other.overlaps(claim)
        ]
        return min(others, key=lambda other: (other.granted_at or now, other.id), default=None)

    # -- P3, P4, P5, P9 --------------------------------------------------------------------------------------------
    def _owns(self, principal: Principal, claim: Claim) -> bool:
        """The holder, or its member: a session-bound claim's member from the console or from outside any session
        (``_reaches_its_members_sessions``), and a parked claim's receiver from the console, the CLI or any of the
        receiver's sessions."""
        if claim.same_holder(holder_of(principal)):
            return True
        if claim.lease_class is LeaseClass.PARKED:
            return principal.member_id is not None and principal.member_id == claim.holder.member_id
        return (
            claim.lease_class in (LeaseClass.SESSION, LeaseClass.CONNECTOR)
            and principal.member_id is not None
            and principal.member_id == claim.holder.member_id
            and _reaches_its_members_sessions(principal, claim)
        )

    async def reached(self, principal: Principal, claim_id: uuid.UUID) -> Claim:
        """The claim, for a caller who reaches it as release, renew and carry do (``_owns``); to anyone else it is
        unknown, 404 as an id that names no claim, whatever its state or project (D699)."""
        claim = await self._reader.get(principal.org_id, claim_id)
        if claim is None or not self._owns(principal, claim):
            raise NotFound("claim")
        return claim

    async def release(
        self, principal: Principal, claim_id: uuid.UUID, token: int | None, *, system: bool = False
    ) -> Claim:
        """P3: the holder (or its member, or the system) with the current token; then promote waiters."""
        scope, claim, candidates = await self._locked_claim(principal, claim_id)
        if not system and not self._owns(principal, claim):
            raise NotFound("claim")
        if not system and (token is None or claim.fencing_token != token or not claim.live(scope.decided_at)):
            raise self._token_rejected(principal, claim, token or 0, "release")
        work = _Work(principal.org_id)
        work.end(claim, claim.release(now=scope.decided_at))
        await scope.update(claim)
        await self._clear_and_promote(scope, candidates, work, ended=[claim])
        await self._flush(work, principal.attribution())
        return claim

    async def renew(self, principal: Principal, claim_id: uuid.UUID, token: int) -> tuple[Claim, dt.datetime]:
        """P4 explicit renew: same as a heartbeat for the claim's session, plus ``claim.renewed``; never revives."""
        scope, claim, _ = await self._locked_claim(principal, claim_id)
        if not self._owns(principal, claim):
            raise NotFound("claim")
        now = scope.decided_at
        if claim.fencing_token != token or not claim.live(now):
            raise self._token_rejected(principal, claim, token, "renew")
        policy = await self._policy(principal.org_id, claim.project_id)
        work = _Work(principal.org_id)
        if claim.lease_class is LeaseClass.MEMBER:
            work.add(claim.project_id, claim.renew_lock(now=now, lock_time=policy.lock_time))
            await scope.update(claim)
        elif claim.lease_class is LeaseClass.CONNECTOR:
            assert claim.lease_end is not None  # noqa: S101 - a granted connector claim has its lease end
            claim.lease_end = max(claim.lease_end, now + policy.connector_claim_lease)
            claim.changed = True
            work.add(
                claim.project_id, claim.event("claim.renewed", {"lease_end": claim.effective_end(), "via": "request"})
            )
            await scope.update(claim)
        elif claim.lease_class is LeaseClass.SESSION and claim.holder.session_id is not None:
            claim.session_lease_end = await self._leases.extend(
                principal.org_id, claim.holder.session_id, policy.lease_time, now
            )
            work.add(
                claim.project_id,
                claim.event("claim.renewed", {"lease_end": claim.effective_end(), "via": "request"}, writes=False),
            )
        await self._flush(work, principal.attribution())
        return claim, claim.effective_end() or now

    async def renew_connector_claims(self, org_id: uuid.UUID, session_id: uuid.UUID, attribution: Attribution) -> int:
        """Any call of a connector session renews its connector claims that have less than half their lease left
        (ADR 0040), each inside its scope lock; returns how many were renewed."""
        held = await self._reader.list(
            org_id, ClaimFilter(session_id=session_id, states=(ClaimState.GRANTED,)), PageRequest(limit=500)
        )
        now = await self._clock.now()
        due_soon = [
            claim
            for claim in held.items
            if claim.lease_class is LeaseClass.CONNECTOR
            and claim.carried_by_handoff_id is None  # a carried claim follows its handoff's window (ADR 0042)
            and claim.live(now)
            and claim.lease_end is not None
            and claim.lease_end - now < (await self._policy(org_id, claim.project_id)).connector_claim_lease / 2
        ]
        if not due_soon:
            return 0
        scopes = await self._scopes.open(org_id, sorted({claim.scope for claim in due_soon}))
        wanted = {claim.id for claim in due_soon}
        work = _Work(org_id)
        renewed = 0
        for _, scope in sorted(scopes.items()):
            for claim in await scope.candidates():
                if claim.id not in wanted:
                    continue
                policy = await self._policy(org_id, claim.project_id)
                entry = claim.renew_connector(now=scope.decided_at, lease=policy.connector_claim_lease)
                if entry is None:
                    continue
                work.add(claim.project_id, entry)
                await scope.update(claim)
                renewed += 1
        await self._flush(work, attribution)
        return renewed

    async def connector_lease_end(self, org_id: uuid.UUID, session_id: uuid.UUID) -> dt.datetime | None:
        """The latest lease end of the session's live connector claims: its stale timeout counts from it (ADR 0040)."""
        held = await self._reader.list(
            org_id, ClaimFilter(session_id=session_id, states=(ClaimState.GRANTED,)), PageRequest(limit=500)
        )
        now = await self._clock.now()
        ends = [
            claim.lease_end
            for claim in held.items
            if claim.lease_class is LeaseClass.CONNECTOR and claim.live(now) and claim.lease_end is not None
        ]
        return max(ends) if ends else None

    async def withdraw(self, principal: Principal, claim_id: uuid.UUID) -> Claim:
        """P5: the waiting session, or its member as release and renew decide it (``_owns``): another session's token
        or a delegated token of the member reaches no waiting claim of the laptop session; later waiters it blocked
        may now be granted."""
        scope, claim, candidates = await self._locked_claim(principal, claim_id)
        if not self._owns(principal, claim):
            raise NotFound("claim")
        work = _Work(principal.org_id)
        work.add(claim.project_id, claim.withdraw(now=scope.decided_at))
        await scope.update(claim)
        await self._clear_and_promote(scope, candidates, work, ended=[claim])
        await self._flush(work, principal.attribution())
        return claim

    async def break_claim(
        self, principal: Principal, claim_id: uuid.UUID, *, reason: str, confirm_active: bool
    ) -> Claim:
        """P9: a maintainer of the claim's project or an admin, with a reason; a refusal is journaled separately."""
        found = await self._reader.get(principal.org_id, claim_id)
        if found is None or not await self._visible(principal, found):
            raise NotFound("claim")
        text = reason.strip()
        if not BREAK_REASON[0] <= len(text) <= BREAK_REASON[1]:
            raise ValidationFailed(
                "A break reason is 10 to 500 characters.",
                errors=[("/reason", "length")],
                slug=ProblemType.REASON_REQUIRED,
            )
        role = await self._projects.role_of(principal, found.project_id) if found.project_id else None
        if role is not ProjectRole.MAINTAINER and principal.org_role is not OrgRole.ADMIN:
            refusal = EntryDraft(
                "access.refused",
                "claim",
                found.id,
                {"operation": "breakClaim", "reason": "forbidden", "target_type": "claim"},
            )

            async def record() -> None:
                await self._journal.record(
                    principal.org_id, ChainRef.organization(principal.org_id), [refusal], principal.attribution()
                )

            raise Forbidden("Only a maintainer of the project or an admin breaks a claim.").recording(record)
        scope, claim, candidates = await self._locked_claim(principal, claim_id)
        now = scope.decided_at
        if not claim.live(now):
            raise Conflict(
                ProblemType.CLAIM_NO_LONGER_HELD,
                "The claim is no longer held.",
                extensions={"claim_state": claim.state.value},
            )
        active = claim.holder.session_id is not None and await self._leases.active(
            principal.org_id, claim.holder.session_id
        )
        if active and not confirm_active:
            raise Conflict(
                ProblemType.CONFIRMATION_REQUIRED, "The holder is active; confirm the break with confirm_active."
            )
        by = principal.member_id or principal.service_account_id or principal.org_id
        work = _Work(principal.org_id)
        work.end(
            claim,
            claim.break_(
                now=now, by=by, holder_was_active=active, reason=TextField("reason", text, principal.member_id)
            ),
        )
        await scope.update(claim)
        self._notice(work, claim, "broken", reason=text, by=principal.member_id)
        await self._clear_and_promote(scope, candidates, work, ended=[claim])
        await self._flush(work, principal.attribution())
        return claim

    # -- P7 sweeper ------------------------------------------------------------------------------------------------
    async def due_organizations(self) -> list[uuid.UUID]:
        return await self._reader.due_organizations()

    async def organizations(self) -> list[uuid.UUID]:
        return await self._reader.organizations()

    async def oldest_due(self, org_id: uuid.UUID) -> float:
        """Seconds the organization's oldest granted claim past its end has waited for the sweeper, by database time;
        0.0 when none is due (the expiry lag, ADR 0037)."""
        return await self._reader.oldest_due(org_id)

    async def due_scopes(self, org_id: uuid.UUID, limit: int) -> list[str]:
        return await self._reader.due_scopes(org_id, limit)

    async def sweep_scope(self, org_id: uuid.UUID, scope_name: str, attribution: Attribution) -> int:
        """One scope in its own transaction: lock, re-check ``live``, expire, promote (P7, P8); the entries written."""
        scope = await self._open_one(org_id, scope_name)
        candidates = await scope.candidates()
        work = _Work(org_id)
        await self._clear_and_promote(scope, candidates, work)
        await self._flush(work, attribution)
        return sum(len(events) for events in work.events.values())

    async def warn_ending(self, org_id: uuid.UUID, now: dt.datetime, tick: dt.timedelta) -> int:
        """The warning 10 minutes before a claim's maximum hold or connector lease ends (R4.6, R38.24), once: the
        job runs once per ``tick`` on one replica and warns the claims whose end falls in this tick's window. A parked
        claim's end is its maximum hold, set at the acceptance (R35.15): its receiver hears ``max_hold_warning``."""
        start = now + MAX_HOLD_WARNING
        claims = await self._reader.ending_between(org_id, start, start + tick)
        work = _Work(org_id)
        for claim in claims:
            if not claim.live(now):
                continue
            if claim.lease_class is LeaseClass.PARKED:
                self._notice(work, claim, "max_hold_warning", ends_at=claim.lease_end)
                continue
            hold_ends = claim.hold_until is not None and start <= claim.hold_until < start + tick
            kind = "max_hold_warning" if hold_ends else "lease_warning"
            self._notice(work, claim, kind, ends_at=claim.hold_until if hold_ends else claim.effective_end())
        for notice in work.notices:
            await self._facts.publish(notice)
        return len(work.notices)

    # -- P10 handoffs ----------------------------------------------------------------------------------------------
    async def lock_scopes_of_claims(
        self,
        org_id: uuid.UUID,
        claim_ids: Collection[uuid.UUID],
        *,
        park: tuple[uuid.UUID, uuid.UUID] | None = None,
    ) -> frozenset[str]:
        """A proposal's first locks, before it writes any row (the lock order of shared/persistence/locks.py): the
        park key of ``park`` (member, project) when the handoff is accepted at once, then the scopes of the claims it
        carries, read without a lock and locked in one call; returns the scopes it locked. The handoff row names the
        sending session, so inserting it first would hold that session's row while waiting for a scope that the
        session's end or revocation holds before it locks the row. A claim's scope never changes, so the carry that
        follows locks no new scope. Unknown ids lock nothing: the carry answers them 404."""
        if park is not None:
            await self._scopes.lock_park(org_id, *park)
        found = await self._reader.many(org_id, list(dict.fromkeys(claim_ids)))
        names = sorted({claim.scope for claim in found.values()})
        if names:
            await self._scopes.open(org_id, names)
        return frozenset(names)

    async def carry(
        self, principal: Principal, claim_ids: Sequence[uuid.UUID], handoff_id: uuid.UUID, expires_at: dt.datetime
    ) -> list[Claim]:
        """The sender's live claims, not carried by another pending handoff, follow the handoff's expiry (R35.11),
        each journaling ``claim.carried`` with its ``after`` ahead of the proposal's own entry. Each named claim in
        turn: one the sender does not reach (``_owns``) is unknown to it, 404 as an id that names no claim, whatever
        its state; then 409 ``claim-no-longer-held`` for one that is not live or is parked, and ``carried-elsewhere``
        for one another pending handoff carries (D699)."""
        found = [await self._reader.get(principal.org_id, claim_id) for claim_id in claim_ids]
        claims = [claim for claim in found if claim is not None]
        if len(claims) != len(claim_ids):
            raise NotFound("claim")
        scopes = await self._scopes.open(principal.org_id, sorted({claim.scope for claim in claims}))
        work = _Work(principal.org_id)
        carried: list[Claim] = []
        for claim_id in claim_ids:
            claim = await self._current(scopes, principal.org_id, claim_id)
            scope = scopes[claim.scope]
            if not self._owns(principal, claim):
                raise NotFound("claim")
            if not claim.live(scope.decided_at):
                raise Conflict(ProblemType.CLAIM_NO_LONGER_HELD, "Only live claims of the sender are handed off.")
            if claim.lease_class is LeaseClass.PARKED:
                raise Conflict(ProblemType.CLAIM_NO_LONGER_HELD, "A parked claim is adopted, not handed off again.")
            if claim.carried_by_handoff_id is not None and claim.carried_by_handoff_id != handoff_id:
                raise Conflict(ProblemType.CARRIED_ELSEWHERE, "The claim is carried by another pending handoff.")
            work.add(claim.project_id, claim.carry(handoff_id, expires_at))
            await scope.update(claim)
            carried.append(claim)
        await self._flush(work, principal.attribution())
        return carried

    async def _current(self, scopes: Mapping[str, ClaimScope], org_id: uuid.UUID, claim_id: uuid.UUID) -> Claim:
        found = await self._reader.get(org_id, claim_id)
        if found is None:
            raise NotFound("claim")
        for claim in await scopes[found.scope].candidates():
            if claim.id == claim_id:
                return claim
        return found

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
        why: str | None = None,
    ) -> Acceptance:
        """P10 accept (R35.6, D63, D65, D66, D93): the park key of (member, project), then every carried claim's
        scope; ``lock_handoff`` takes the handoff row at the decision time; the targets for git path claims and
        for the other claims; each carried claim ends transferred and its successor goes to its target with a new
        token, or parks for the member when the target is none, and every claim parks when ``park`` (ADR 0046).
        ``why`` is ``claim.transferred``'s reason (``member_removed``; none reads as accepted)."""
        await self._scopes.lock_park(org_id, member_id, project_id)
        batch = await self._reader.many(org_id, claim_ids)
        found = [batch[claim_id] for claim_id in dict.fromkeys(claim_ids) if claim_id in batch]
        scopes = await self._scopes.open(org_id, sorted({claim.scope for claim in found})) if found else {}
        now = next(iter(scopes.values())).decided_at if scopes else await self._clock.decision_time()
        if lock_handoff is not None:
            await lock_handoff(now)
        eligible = await self._leases.eligible(org_id, member_id, project_id, now, sender_session_id)
        targets = resolve_targets(
            eligible,
            calling=calling_session_id,
            named=named_session_id,
            park=park,
            documents_source=documents_source([claim for claim in found if claim.carried_by_handoff_id == handoff_id]),
        )
        hosts = {session.id: session.host_kind for session in eligible}
        work = _Work(org_id)
        moved: list[Claim] = []
        parked: list[Claim] = []
        for name in sorted(scopes):
            scope = scopes[name]
            candidates = await scope.candidates()
            for claim in sorted(candidates, key=lambda claim: claim.id):
                if claim.id not in claim_ids or claim.carried_by_handoff_id != handoff_id:
                    continue
                if claim.state is not ClaimState.GRANTED:
                    continue
                if claim.due_reason(now) is not None:
                    continue  # expired by the clearing below, never transferred
                successor = await self._successor_on_accept(
                    scope, claim, member_id, targets, hosts, handoff_id, work, candidates, why=why
                )
                (parked if successor.lease_class is LeaseClass.PARKED else moved).append(successor)
            await self._clear_and_promote(scope, candidates, work)
        if parked:
            self._notice(work, parked[0], "parked")
        await self._flush(work, attribution)
        session = targets.other if targets.other is not None else targets.git
        parked_until = max((claim.lease_end for claim in parked if claim.lease_end), default=None)
        return Acceptance(tuple(moved + parked), session, tuple(parked), parked_until)

    async def _successor_on_accept(
        self,
        scope: ClaimScope,
        claim: Claim,
        member_id: uuid.UUID,
        targets: Targets,
        hosts: Mapping[uuid.UUID, str],
        handoff_id: uuid.UUID,
        work: _Work,
        candidates: list[Claim],
        *,
        why: str | None = None,
    ) -> Claim:
        now = scope.decided_at
        policy = await self._policy(work.org_id, claim.project_id)
        target = targets.git if claim.is_git_path else targets.other
        if claim.lease_class is LeaseClass.MEMBER:
            successor = claim.successor_for(
                claim_id=uuid7(), holder=Holder(target, member_id), lease_class=LeaseClass.MEMBER, now=now
            )
        elif target is None:
            successor = claim.successor_for(
                claim_id=uuid7(), holder=Holder(None, member_id), lease_class=LeaseClass.PARKED, now=now
            )
        else:
            lease_class = (
                LeaseClass.CONNECTOR
                if not claim.is_git_path and is_connector_host(hosts.get(target, ""))
                else LeaseClass.SESSION
            )
            successor = claim.successor_for(
                claim_id=uuid7(), holder=Holder(target, member_id), lease_class=lease_class, now=now
            )
        work.end(
            claim,
            claim.transfer(now=now, to_claim=successor.id, handoff=handoff_id, why=why),
            successor_id=successor.id,
        )
        await scope.update(claim)
        token = await scope.next_fencing_token()
        if successor.lease_class is LeaseClass.PARKED:
            work.add(
                claim.project_id,
                successor.park(token=token, now=now, lease_end=now + policy.max_hold, handoff_id=handoff_id),
            )
        else:
            work.add(
                claim.project_id,
                successor.grant(
                    token=token,
                    now=now,
                    max_hold=policy.max_hold,
                    lock_time=policy.lock_time,
                    via="handoff",
                    connector_lease=policy.connector_claim_lease,
                ),
            )
        await self._insert(scope, successor)
        candidates.append(successor)
        if successor.lease_class in (LeaseClass.SESSION, LeaseClass.CONNECTOR) and target is not None:
            await self._extend(work.org_id, target, policy.lease_time, now, candidates)
        return successor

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
        """A member's removal (R59.4, UC-22, P13): their live claims in ``project_ids`` (every project when None) go
        to ``receiver_id`` as the accepted handoff ``handoff_id``, which the caller has stored with its expiry
        ``expires_at`` (what a carried claim's lease follows until the accept below). The receiver's park
        keys come first, then every scope, as in P10; the member's waiting requests are withdrawn
        (``member_removed``), their held and parked claims are carried and then accepted per project, each ending
        ``transferred`` with reason ``member_removed``. A claim carried by another pending handoff stays with it,
        and a claim of no project is left to the member's session end."""
        mine = await self._member_claims(org_id, member_id, project_ids)
        projects = sorted({claim.project_id for claim in mine if claim.project_id is not None})
        for project_id in projects:
            await self._scopes.lock_park(org_id, receiver_id, project_id)
        scopes = await self._scopes.open(org_id, sorted({claim.scope for claim in mine})) if mine else {}
        work = _Work(org_id)
        withdrawn: list[Claim] = []
        carried: dict[uuid.UUID, list[uuid.UUID]] = {}
        wanted = {claim.id for claim in mine}
        for name in sorted(scopes):
            scope = scopes[name]
            candidates = await scope.candidates()
            ended: list[Claim] = []
            for claim in sorted(candidates, key=lambda claim: claim.id):
                if claim.id not in wanted or claim.project_id is None:
                    continue
                if claim.state is ClaimState.WAITING:
                    work.add(claim.project_id, claim.withdraw(now=scope.decided_at, reason="member_removed"))
                    await scope.update(claim)
                    ended.append(claim)
                elif claim.carried_by_handoff_id is None and claim.live(scope.decided_at):
                    claim.carry(handoff_id, expires_at)  # its transfer below journals its after in this transaction
                    await scope.update(claim)
                    carried.setdefault(claim.project_id, []).append(claim.id)
            if ended:
                withdrawn.extend(ended)
                await self._clear_and_promote(scope, candidates, work, ended=ended)
        await self._flush(work, attribution)
        moved: list[Claim] = []
        parked: list[Claim] = []
        sessions: list[uuid.UUID] = []
        for project_id in projects:
            if project_id not in carried:
                continue
            acceptance = await self.accept(
                org_id,
                carried[project_id],
                handoff_id,
                member_id=receiver_id,
                project_id=project_id,
                calling_session_id=None,
                named_session_id=None,
                sender_session_id=None,
                attribution=attribution,
                why="member_removed",
            )
            parked.extend(acceptance.parked)
            moved.extend(claim for claim in acceptance.claims if claim.lease_class is not LeaseClass.PARKED)
            if acceptance.accepting_session_id is not None:
                sessions.append(acceptance.accepting_session_id)
        parked_until = max((claim.lease_end for claim in parked if claim.lease_end), default=None)
        return MemberHandover(
            claims=tuple(moved + parked),
            parked=tuple(parked),
            parked_until=parked_until,
            accepting_session_id=sessions[0] if sessions else None,
            withdrawn=tuple(withdrawn),
        )

    async def member_claim_ids(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> list[uuid.UUID]:
        """The claims ``hand_over_member`` carries: the member's live held and parked claims of a project in
        ``project_ids`` (every project when None) that no pending handoff carries, by id."""
        now = await self._clock.now()
        found = await self._member_claims(org_id, member_id, project_ids)
        return sorted(
            claim.id
            for claim in found
            if claim.state is ClaimState.GRANTED
            and claim.project_id is not None
            and claim.carried_by_handoff_id is None
            and claim.live(now)
        )

    async def _member_claims(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> list[Claim]:
        """The member's held, parked and waiting claims, page by page, in the projects asked for."""
        claim_filter = ClaimFilter(member_id=member_id, states=(ClaimState.GRANTED, ClaimState.WAITING))
        found: list[Claim] = []
        page = PageRequest(MAX_LIMIT)
        while True:
            batch = await self._reader.list(org_id, claim_filter, page)
            found.extend(claim for claim in batch.items if project_ids is None or claim.project_id in project_ids)
            if batch.next_cursor is None:
                return found
            page = PageRequest.of(MAX_LIMIT, batch.next_cursor)

    async def return_to_sender(
        self,
        org_id: uuid.UUID,
        claim_ids: Sequence[uuid.UUID],
        handoff_id: uuid.UUID,
        *,
        expired: bool,
        attribution: Attribution,
    ) -> list[Claim]:
        """R35.7: back to the sender's session with a new token when it is live at the decision time, else released
        (or expired at the window end); a work item lock always goes back to the sender's member. Whether the session
        is live is read with the carried claim inside its scope lock (the claim keeps its sender as holder while
        carried), never before the locks."""
        found = [claim for claim in [await self._reader.get(org_id, claim_id) for claim_id in claim_ids] if claim]
        scopes = await self._scopes.open(org_id, sorted({claim.scope for claim in found})) if found else {}
        work = _Work(org_id)
        returned: list[Claim] = []
        for name in sorted(scopes):
            scope = scopes[name]
            now = scope.decided_at
            candidates = await scope.candidates()
            ended: list[Claim] = []
            for claim in sorted(candidates, key=lambda claim: claim.id):
                if claim.id not in claim_ids or claim.state is not ClaimState.GRANTED:
                    continue
                if claim.carried_by_handoff_id != handoff_id:
                    continue
                if _returns_to_holder(claim, now):
                    returned.append(await self._send_back(scope, claim, now, work, candidates))
                elif expired:
                    work.end(claim, claim.expire(now=now, reason="handoff_window"))
                    await scope.update(claim)
                    ended.append(claim)
                else:
                    work.end(claim, claim.release(now=now, reason="returned"))
                    await scope.update(claim)
                    ended.append(claim)
            await self._clear_and_promote(scope, candidates, work, ended=ended)
        await self._flush(work, attribution)
        return returned

    async def _send_back(
        self, scope: ClaimScope, claim: Claim, now: dt.datetime, work: _Work, candidates: list[Claim]
    ) -> Claim:
        """R35.7: a carried claim ends transferred back to its sender (``returned``), and a new claim of the same
        holder, resource and mode is granted with a new token; its session's lease is extended as by a grant."""
        policy = await self._policy(work.org_id, claim.project_id)
        successor = claim.successor_for(claim_id=uuid7(), holder=claim.holder, lease_class=claim.lease_class, now=now)
        work.end(
            claim,
            claim.transfer(
                now=now, to_claim=successor.id, handoff=claim.carried_by_handoff_id, ended_reason="returned"
            ),
            successor_id=successor.id,
        )
        await scope.update(claim)
        work.add(
            claim.project_id,
            successor.grant(
                token=await scope.next_fencing_token(),
                now=now,
                max_hold=policy.max_hold,
                lock_time=policy.lock_time,
                via="return",
                connector_lease=policy.connector_claim_lease,
            ),
        )
        await self._insert(scope, successor)
        candidates.append(successor)
        if successor.holder.session_id is not None and successor.lease_class is not LeaseClass.MEMBER:
            await self._extend(work.org_id, successor.holder.session_id, policy.lease_time, now, candidates)
        return successor

    # -- P16 adoption ----------------------------------------------------------------------------------------------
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
        """P16 inside the session start transaction (``start`` inserts or resumes the session row after the locks,
        at the decision time) or after a return from stale (``start`` None): the park key, the parked claims the
        session keeps, at most 50 of their scopes, then each claim adopted with a new token and the hold set at the
        acceptance (D68), or expired when it lapsed."""
        await self._scopes.lock_park(org_id, member_id, project_id)
        parked = await self._reader.parked_of(org_id, member_id, project_id)
        kept = adoptable(parked, host_kind=session.host_kind, source_id=session.source_id)
        names = sorted({claim.scope for claim in kept})
        batch, rest = names[:ADOPTION_BATCH], names[ADOPTION_BATCH:]
        scopes = await self._scopes.open(org_id, batch) if batch else {}
        now = next(iter(scopes.values())).decided_at if scopes else await self._clock.decision_time()
        if start is not None:
            await start(now)
        wanted = {claim.id for claim in kept}
        work = _Work(org_id)
        adopted: list[Claim] = []
        lapsed: list[Claim] = []
        by_handoff: dict[uuid.UUID, tuple[list[uuid.UUID], list[uuid.UUID]]] = {}
        for name in batch:
            scope = scopes[name]
            candidates = await scope.candidates()
            for claim in sorted(candidates, key=lambda claim: claim.id):
                if claim.id not in wanted or claim.state is not ClaimState.GRANTED:
                    continue
                if claim.lease_class is not LeaseClass.PARKED:
                    continue  # another session adopted it first
                if claim.due_reason(now) is not None:
                    lapsed.append(claim)
                    continue  # the clearing below expires it (handoff_window) and grants its first waiter
                policy = await self._policy(org_id, claim.project_id)
                connector = not claim.is_git_path and is_connector_host(session.host_kind)
                successor = claim.successor_for(
                    claim_id=uuid7(),
                    holder=Holder(session.id, member_id),
                    lease_class=LeaseClass.CONNECTOR if connector else LeaseClass.SESSION,
                    now=now,
                )
                handoff = claim.parked_from_handoff_id
                work.add(
                    claim.project_id,
                    claim.transfer(now=now, to_claim=successor.id, handoff=handoff, why="adopted"),
                )
                await scope.update(claim)
                work.add(
                    claim.project_id,
                    successor.grant(
                        token=await scope.next_fencing_token(),
                        now=now,
                        max_hold=policy.max_hold,
                        lock_time=policy.lock_time,
                        via="adoption",
                        connector_lease=policy.connector_claim_lease,
                        hold_until=claim.lease_end,
                    ),
                )
                await self._insert(scope, successor)
                candidates.append(successor)
                adopted.append(successor)
                if handoff is not None:
                    old, new = by_handoff.setdefault(handoff, ([], []))
                    old.append(claim.id)
                    new.append(successor.id)
            await self._clear_and_promote(scope, candidates, work)
        for handoff, (old, new) in sorted(by_handoff.items()):
            work.add(
                project_id,
                EntryDraft(
                    "handoff.claims_adopted",
                    "handoff",
                    handoff,
                    {"session": session.id, "claims": old, "new_claims": new},
                ),
            )
        await self._flush(work, attribution)
        remaining = sum(1 for claim in kept if claim.scope in set(rest))
        return Adoption(tuple(adopted), tuple(lapsed), remaining)

    # -- P11 -------------------------------------------------------------------------------------------------------
    async def extend_by_move(
        self, principal: Principal, *, source_id: uuid.UUID, moves: Sequence[tuple[str, str]]
    ) -> list[uuid.UUID]:
        """EC-7: a move inside the holder's own live claim adds the new path to that claim (same token)."""
        extended: list[uuid.UUID] = []
        paths = [path for move in moves for path in move]
        projects = await self._projects.projects_of_paths(principal.org_id, source_id, paths) if paths else {}
        if not projects:
            return extended
        scope = await self._open_one(principal.org_id, f"path:{source_id}")
        candidates = await scope.candidates()
        caller = holder_of(principal)
        work = _Work(principal.org_id)
        now = scope.decided_at
        for moved_from, moved_to in moves:
            origin, destination = projects.get(moved_from), projects.get(moved_to)
            if origin is None or destination is None:
                continue  # no binding covers one of the two paths (D949)
            policy = origin.policy
            from_key = path_key(moved_from, case_sensitive=policy.case_sensitive)
            owner = next(
                (
                    claim
                    for claim in candidates
                    if claim.live(now)
                    and claim.same_holder(caller)
                    and claim.mode is not Mode.INTENT
                    and any(p.pattern.covers_path(from_key) for p in claim.patterns)
                ),
                None,
            )
            if owner is None or owner.project_id != destination.project_id:
                continue  # a claim never reaches into another project (D949)
            pattern = ClaimPattern(parse_pattern(moved_to, case_sensitive=policy.case_sensitive))
            probe = Claim(
                org_id=owner.org_id,
                id=owner.id,
                kind=owner.kind,
                scope=owner.scope,
                lease_class=owner.lease_class,
                holder=owner.holder,
                mode=owner.mode,
                state=ClaimState.WAITING,
                requested_at=now,
                source_id=owner.source_id,
                branch_scope=owner.branch_scope,
                patterns=(pattern,),
            )
            if any(probe.conflicts_with(other) for other in candidates if other.live(now)):
                continue
            work.add(owner.project_id, owner.extend(pattern=pattern, moved_from=moved_from))
            await scope.update(owner)
            extended.append(owner.id)
        await self._flush(work, principal.attribution())
        return extended

    # -- P13 -------------------------------------------------------------------------------------------------------
    async def lock_scopes_of_sessions(self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID]) -> frozenset[str]:
        """A revocation's first locks (D461, D513): the scopes of every claim the sessions hold, carried ones and
        waiting ones included, read without a lock and locked in ascending order (in batches past the per-call
        limit), before the revocation locks any session row; returns the scopes it locked.

        A claim of one of the sessions can commit while those locks are taken, in a scope not read yet: the scopes are
        read again once they are held, and the new ones locked too, still before any row (up to
        ``SCOPE_REREADS`` times; a scope taken after a higher one can deadlock with another revocation, which
        PostgreSQL detects and the unit retries). A claim can still commit after the last read, until the revocation
        holds the session rows: :meth:`confirm_scopes_of_sessions` reads the scopes again under the row locks. Once it
        passes, each session's end takes only scopes the revocation already holds."""
        locked: set[str] = set()
        names = await self._scopes_of_sessions(org_id, session_ids)
        for _ in range(SCOPE_REREADS):
            ordered = sorted(names - locked)
            if not ordered:
                break
            for start in range(0, len(ordered), SESSION_END_BATCH):
                await self._scopes.open(org_id, ordered[start : start + SESSION_END_BATCH])
            locked.update(ordered)
            names = await self._scopes_of_sessions(org_id, session_ids)
        return frozenset(locked)

    async def confirm_scopes_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], locked: Collection[str]
    ) -> None:
        """The sessions' scopes read again once the revocation holds the session rows ``FOR UPDATE``. A claim that
        comes to name one of those sessions (requested, transferred or adopted) checks its foreign key to the row and
        so waits for the revocation: the set read now is final. A scope missing from ``locked`` came from a claim that
        committed after the first read. Locking it now would take a scope after a row, against the lock order (D513),
        so the unit starts again (a serialization failure, retried like a deadlock) and its retry locks that scope
        before the rows. Locks nothing."""
        if not await self._scopes_of_sessions(org_id, session_ids) <= frozenset(locked):
            raise SerializationFailure()

    async def _scopes_of_sessions(self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID]) -> frozenset[str]:
        names: set[str] = set()
        for session_id in sorted(set(session_ids)):
            names.update(await self._reader.scopes_of_session(org_id, session_id, carried=True))
        return frozenset(names)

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
        """Release the session's granted claims (session-bound and connector) and waiting requests and promote
        waiters, scopes locked before the session row is touched; returns (claims released, waiting removed).

        A revocation ends the session because its device (``device_id``, revoked for either reason) or its token
        (``token_id``; neither for a revoked family of tokens, or a ``device_lost`` or ``token_revoked`` reason
        alone) was revoked (claims.md P13, ADR 0052 decision 1). It releases the claims a pending handoff carries
        too, each ``device_lost`` or ``token_revoked`` naming what was revoked and the handoff, never
        ``session_end``. After the last batch, with every scope of the session still locked, each handoff that lost
        claims is told once (``CarriedClaimsReleased``), so it locks its row after the scopes (P10's order), moves its
        version and journals them. A device reported lost ends its sessions ``device_lost`` and one revoked ends them
        ``token_revoked`` (execution's end reasons), so ``reason`` gives the receiver's notice its words."""
        revoked = _revocation(reason, device_id, token_id)
        scopes_of_session = sorted(
            await self._reader.scopes_of_session(org_id, session_id, carried=revoked is not None)
        )
        released = waiting = 0
        batches = [
            scopes_of_session[i : i + SESSION_END_BATCH] for i in range(0, len(scopes_of_session), SESSION_END_BATCH)
        ] or [[]]
        ended_reason = revoked or ("member_removed" if reason == "member_removed" else "session_end")
        left: dict[uuid.UUID, list[Claim]] = {}
        for index, batch in enumerate(batches):
            opened = await self._scopes.open(org_id, batch) if batch else {}
            decided = next(iter(opened.values())).decided_at if opened else await self._clock.decision_time()
            if index == 0:
                await self._leases.end(org_id, session_id, decided)
                if first_batch is not None:
                    await first_batch(decided)
            work = _Work(org_id)
            for name in batch:
                scope = opened[name]
                candidates = await scope.candidates()
                ended: list[Claim] = []
                for claim in candidates:
                    if claim.holder.session_id != session_id:
                        continue
                    if claim.lease_class not in (LeaseClass.SESSION, LeaseClass.CONNECTOR):
                        continue
                    if claim.state is ClaimState.GRANTED and (revoked or claim.carried_by_handoff_id is None):
                        handoff = claim.carried_by_handoff_id  # read inside the scope lock; the release clears it
                        if handoff is not None:
                            left.setdefault(handoff, []).append(claim)
                        work.add(
                            claim.project_id,
                            claim.release(
                                now=scope.decided_at,
                                reason=revoked or "session_end",
                                device=device_id if revoked == "device_lost" else None,
                                token=token_id if revoked == "token_revoked" else None,
                                handoff=handoff,
                            ),
                        )
                        await scope.update(claim)
                        ended.append(claim)
                        released += 1
                    elif claim.state is ClaimState.WAITING:
                        work.add(claim.project_id, claim.withdraw(now=scope.decided_at, reason=ended_reason))
                        await scope.update(claim)
                        ended.append(claim)
                        waiting += 1
                await self._clear_and_promote(scope, candidates, work, ended=ended)
            await self._flush(work, attribution)
        if revoked is not None and left:
            told = _Work(org_id)
            lost = device_id is not None and reason == "device_lost"
            for handoff, claims in sorted(left.items()):
                told.notices.append(
                    _carried_released(
                        org_id, handoff, claims, revoked, device_id=device_id, token_id=token_id, lost=lost
                    )
                )
            await self._flush(told, attribution)
        return released, waiting

    async def release_carried_of_device(
        self, org_id: uuid.UUID, device_id: uuid.UUID, *, lost: bool, attribution: Attribution
    ) -> int:
        """A revoked device's ended sessions keep no claim (R17.4, D323), not even one a pending handoff carries:
        each ends ``device_lost`` for either reason of the revocation, its entry naming the device and the handoff,
        and P8 runs in its scope. The handoff stays pending without it and its receivers hear which
        (``CarriedClaimsReleased``, D340); ``lost`` only chooses their words. The session end that execution runs for
        the device's live sessions releases everything they hold (P13), so whichever of the two runs first, each claim
        ends once and every count journals the same."""
        wanted = await self._reader.carried_of_device(org_id, device_id)
        if not wanted:
            return 0
        reason = "device_lost"  # either reason of device.revoked (events.md)
        scopes = await self._scopes.open(org_id, sorted(set(wanted.values())))
        work = _Work(org_id)
        released = 0
        by_handoff: dict[uuid.UUID, list[Claim]] = {}
        for name in sorted(scopes):
            scope = scopes[name]
            candidates = await scope.candidates()
            ended: list[Claim] = []
            for claim in candidates:
                if claim.id not in wanted or claim.state is not ClaimState.GRANTED:
                    continue  # read before the scope lock: ended or transferred since
                if claim.carried_by_handoff_id is None:
                    continue
                handoff = claim.carried_by_handoff_id  # the release clears it
                by_handoff.setdefault(handoff, []).append(claim)
                work.add(
                    claim.project_id,
                    claim.release(now=scope.decided_at, reason=reason, device=device_id, handoff=handoff),
                )
                await scope.update(claim)
                ended.append(claim)
                released += 1
            await self._clear_and_promote(scope, candidates, work, ended=ended)
        for handoff_id, claims in sorted(by_handoff.items()):
            work.notices.append(_carried_released(org_id, handoff_id, claims, reason, device_id=device_id, lost=lost))
        await self._flush(work, attribution)
        return released

    # -- P12 and P4 lock renewal -----------------------------------------------------------------------------------
    async def lock_item(
        self,
        principal: Principal,
        *,
        item_id: uuid.UUID,
        project_id: uuid.UUID,
        branch: str | None,
    ) -> ClaimResult:
        """The work item lock: an exclusive member-bound claim on ``item:<id>`` (R24.1)."""
        spec = ClaimSpec(
            kind=ResourceKind.ITEM, item_id=item_id, project_id=project_id, linked_branch=branch, created_via="api"
        )
        result = await self.request(principal, spec)
        if result.outcome is Outcome.DENY:
            holder = result.conflicts[0].holder if result.conflicts else None
            raise Conflict(
                ProblemType.ITEM_LOCKED,
                "Another member holds the lock of this item.",
                extensions={"holder": {"member": holder.member_id} if holder else None},
            )
        return result

    async def release_item_lock(self, principal: Principal, *, item_id: uuid.UUID, reason: str) -> bool:
        """Release on release, done, cancel and delegate (R24.5), whoever holds it: the work context decided who
        may close or delegate the item (its holder, a maintainer, a reported merge). No-op when nothing holds it."""
        locks = await self._reader.item_locks(principal.org_id, [item_id])
        mine = [claim for claim in locks if claim.state is ClaimState.GRANTED and await self._visible(principal, claim)]
        if not mine:
            return False
        scope = await self._open_one(principal.org_id, mine[0].scope)
        candidates = await scope.candidates()
        work = _Work(principal.org_id)
        ended: list[Claim] = []
        for claim in candidates:
            if claim.id == mine[0].id and claim.state is ClaimState.GRANTED:
                work.end(claim, claim.release(now=scope.decided_at, reason=reason))
                await scope.update(claim)
                ended.append(claim)
        await self._clear_and_promote(scope, candidates, work, ended=ended)
        await self._flush(work, principal.attribution())
        return True

    async def item_locks(
        self, org_id: uuid.UUID, item_ids: Sequence[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, Claim]:
        """The live lock of each item; as of ``moment``, the locks live at its commit time, each as it stood then."""
        now = moment.committed_at if moment is not None else await self._clock.now()
        return {
            claim.item_id: claim
            for claim in await self._reader.item_locks(org_id, item_ids, moment=moment)
            if claim.item_id and claim.live(now)
        }

    async def locks_to_renew(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        branch: str | None,
        worked: Mapping[uuid.UUID, LockCause],
        activity_items: Mapping[uuid.UUID, uuid.UUID] | None = None,
    ) -> LockRenewals:
        """The first half of P4 after a live session's heartbeat or call commits (R24.2), read in a unit of its own:
        the session's member's work item locks in the project for the items the session works on: ``worked`` (an
        activity it runs in the item, a step of the item's run), the items of the activities its own claims are on
        (``activity_items`` maps the session's activities to their items), and, when the work is code, the locks
        linked to its branch; only those that would gain more than five minutes. Each is then renewed by
        :meth:`renew_lock` in a unit of its own, never all in one transaction."""
        member = principal.member_id
        if member is None:
            return LockRenewals.nothing()
        causes = dict(worked)
        if principal.session_id is not None:
            held = await self._reader.list(
                principal.org_id,
                ClaimFilter(session_id=principal.session_id, states=(ClaimState.GRANTED,)),
                PageRequest(limit=500),
            )
            for claim in held.items:
                item = (activity_items or {}).get(claim.activity_id) if claim.activity_id is not None else None
                if item is not None:
                    causes.setdefault(item, LockCause.CLAIM)
        policy = await self._policy(principal.org_id, project_id)
        now = await self._clock.now()
        renew_before = now + policy.lock_time - RENEW_MARGIN
        locks = [
            (lock, causes[lock.item_id])
            for lock in await self._reader.item_locks(principal.org_id, sorted(causes))
            if lock.item_id is not None and _renewable(lock, member, project_id, renew_before)
        ]
        if branch is not None:
            chosen = {lock.id for lock, _ in locks}
            locks += [
                (lock, LockCause.BRANCH)
                for lock in await self._reader.locks_on_branch(
                    principal.org_id, member, project_id, branch, renew_before
                )
                if lock.id not in chosen
            ]
        return LockRenewals(tuple(locks), policy.lock_time, renew_before)

    async def renew_lock_by_action(self, principal: Principal, *, item_id: uuid.UUID, cause: LockCause) -> bool:
        """Any action of the holder on the item renews its lock in the action's transaction, with or without a
        session (a comment, a state change, a result or a check, a claim on one of its parts: ``action``; a save
        ``baton watch`` recorded: ``watch``). Someone else's action renews nothing (P4, D149 as changed)."""
        member = principal.member_id
        if member is None:
            return False
        locks = await self._reader.item_locks(principal.org_id, [item_id])
        lock = next((claim for claim in locks if claim.kind is ResourceKind.ITEM), None)
        if lock is None or lock.project_id is None:
            return False
        policy = await self._policy(principal.org_id, lock.project_id)
        renew_before = await self._clock.now() + policy.lock_time - RENEW_MARGIN
        if not _renewable(lock, member, lock.project_id, renew_before):
            return False
        return await self.renew_lock(principal, lock, cause, lock_time=policy.lock_time, renew_before=renew_before)

    async def renew_item_lock(self, principal: Principal, *, item_id: uuid.UUID) -> Claim:
        """``renewItemLock``: the holder, or their agent, renews the lock for the lock time from now, from the
        console, the CLI or a chat; a lock that ran out answers 409 ``claim-no-longer-held`` (D149 as changed)."""
        locks = await self._reader.item_locks(principal.org_id, [item_id])
        lock = next((claim for claim in locks if claim.kind is ResourceKind.ITEM), None)
        if lock is None:
            raise Conflict(ProblemType.CLAIM_NO_LONGER_HELD, "This item has no live lock to renew.")
        if principal.member_id is None or lock.holder.member_id != principal.member_id:
            raise Forbidden("Only the lock's holder, or their agent, renews it.")
        scope = await self._open_one(principal.org_id, lock.scope)
        current = next((claim for claim in await scope.candidates() if claim.id == lock.id), None)
        if current is None or not current.live(scope.decided_at):
            raise Conflict(ProblemType.CLAIM_NO_LONGER_HELD, "The lock ran out; start the item again to take it.")
        policy = await self._policy(principal.org_id, current.project_id)
        work = _Work(principal.org_id)
        work.add(
            current.project_id,
            current.renew_lock(now=scope.decided_at, lock_time=policy.lock_time, cause=LockCause.ACTION),
        )
        work.notices.append(
            ItemLockRenewed(principal.org_id, item_id, current.id, LockCause.ACTION.value, current.holder.member_id)
        )
        await scope.update(current)
        await self._flush(work, principal.attribution())
        return current

    async def renew_lock(
        self,
        principal: Principal,
        lock: Claim,
        cause: LockCause,
        *,
        lock_time: dt.timedelta,
        renew_before: dt.datetime,
    ) -> bool:
        """Renew one lock inside its ``item:`` scope lock, in the caller's unit, deciding again on the row the scope
        lock read: a lock that ended or no longer needs it since it was chosen is left as it is (P4)."""
        scope = await self._open_one(principal.org_id, lock.scope)
        current = next((claim for claim in await scope.candidates() if claim.id == lock.id), None)
        if current is None or not current.live(scope.decided_at):
            return False
        if current.lease_end is not None and current.lease_end >= renew_before:
            return False
        work = _Work(principal.org_id)
        work.add(current.project_id, current.renew_lock(now=scope.decided_at, lock_time=lock_time, cause=cause))
        if current.item_id is not None:
            work.notices.append(
                ItemLockRenewed(principal.org_id, current.item_id, current.id, cause.value, current.holder.member_id)
            )
        await scope.update(current)
        await self._flush(work, principal.attribution())
        return True

    async def warn_expiring_locks(self, org_id: uuid.UUID, now: dt.datetime, tick: dt.timedelta) -> int:
        """One hour before a work item lock runs out, its holder hears once (``ItemLockExpiring``, which work turns
        into an inbox notice of kind ``lock_expiring`` with the renew action): the job runs once per ``tick`` on one
        replica and tells the locks whose lease ends in this tick's window."""
        start = now + LOCK_EXPIRING_NOTICE
        told = 0
        for lock in await self._reader.locks_ending_between(org_id, start, start + tick):
            member = lock.holder.member_id
            if lock.item_id is None or member is None or not lock.live(now) or lock.lease_end is None:
                continue
            await self._facts.publish(
                ItemLockExpiring(org_id, lock.item_id, lock.id, member, lock.lease_end, lock.project_id)
            )
            told += 1
        return told

    async def remove_ended(self, org_id: uuid.UUID, *, cutoff: dt.datetime, limit: int) -> int:
        """One batch of the 30-day cleanup: terminal claims that ended before ``cutoff`` leave the state tables, and
        ``retention.state_removed`` journals the batch in the same unit, so ``as_of`` before it still finds them in
        the history (ADR 0036)."""
        rows = await self._scopes.delete_ended(org_id, cutoff=cutoff, limit=limit)
        if rows:
            entry = EntryDraft(
                "retention.state_removed", "org", org_id, {"table": "claims", "rows": rows, "cutoff": cutoff}
            )
            await self._journal.record(org_id, ChainRef.organization(org_id), [entry], Attribution.system(org_id))
        return rows


def _renewable(lock: Claim, member: uuid.UUID, project_id: uuid.UUID, renew_before: dt.datetime) -> bool:
    """A granted member-bound lock of ``member`` in the project that would gain from a renewal now."""
    return (
        lock.kind is ResourceKind.ITEM
        and lock.lease_class is LeaseClass.MEMBER
        and lock.state is ClaimState.GRANTED
        and lock.holder.member_id == member
        and lock.project_id == project_id
        and lock.lease_end is not None
        and lock.lease_end < renew_before
    )


def _with_paths(event: EntryDraft, claim: Claim, role: str) -> EntryDraft:
    if claim.source_id is None:
        return event
    mentions = tuple(
        PathMention(claim.source_id, pattern.text, pattern.pattern.pattern_key, role) for pattern in claim.patterns
    )
    return EntryDraft(
        event.type, event.subject_type, event.subject_id, event.payload, event.texts, event.type_version, mentions
    )
