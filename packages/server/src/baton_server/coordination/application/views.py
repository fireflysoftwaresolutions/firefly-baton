"""What coordination answers: claims with their holders, queues and texts, built for a whole answer in batch reads.

``ClaimViews`` turns claims into views the web adapter renders as the contract's bodies (and MCP renders the same
way): the holder as ``HolderSummary`` (member, agent, device and session through ``References``, one read per
answer), the queue of each claim (one read per scope), work item claims by their human id, and the text form of
a conflict answer for agents (R6.2: at most 600 characters, 3 claims and the count of the rest, free text framed).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pyfly.container import service

from baton_protocol.ids import encode
from baton_server.coordination.application.claims import VIEWER_REFUSAL, CheckResult, ClaimResult, LostToken
from baton_server.coordination.application.ports import ClaimHistory, ClaimReader, Items, Projects
from baton_server.coordination.application.visibility import readable, readable_projects
from baton_server.coordination.domain.claims import Claim, ClaimEnforcement, ClaimState, LeaseClass, ResourceKind
from baton_server.coordination.domain.policy import Enforcement
from baton_server.coordination.domain.resources import Overlap
from baton_server.coordination.domain.scope import Outcome, PathAnswer
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.principal import OrgRole, Principal
from baton_server.shared.kernel.references import ReferenceBook, References
from baton_server.shared.kernel.text import frame, sanitize_inline

TEXT_LIMIT = 600
CHECK_TEXT_LIMIT = 1200
REASON_LIMIT = 500
OPTIONS = ("wait", "request_handoff", "pick_other_work")
OUTCOMES = {
    Outcome.GRANT: "granted",
    Outcome.RENEWED: "renewed",
    Outcome.COVERED: "covered",
    Outcome.UPGRADE: "upgraded",
    Outcome.QUEUE: "waiting",
    Outcome.DENY: "denied",
    Outcome.WARN: "advised",
}


@dataclass(frozen=True, slots=True)
class ClaimView:
    """A claim as one reader sees it at ``now``."""

    claim: Claim
    holder: Mapping[str, Any]
    reason_author: Mapping[str, Any] | None
    queue_length: int
    queue_position: int | None
    item_human_id: str | None
    now: dt.datetime
    show_parked_from: bool


@dataclass(frozen=True, slots=True)
class ConflictView:
    view: ClaimView
    overlap: Overlap = Overlap.CERTAIN


@dataclass(frozen=True, slots=True)
class OutcomeView:
    outcome: str
    claim: ClaimView
    conflicts: tuple[ConflictView, ...]
    listed: tuple[ConflictView, ...]
    options: tuple[str, ...]
    would_be_position: int | None
    text: str


@dataclass(frozen=True, slots=True)
class LostView:
    claim_id: uuid.UUID
    reason: str
    at: dt.datetime
    new_holder: Mapping[str, Any] | None
    free: bool


@dataclass(frozen=True, slots=True)
class PathResultView:
    path: str | None
    status: str
    conflicts: tuple[ConflictView, ...]
    granted: tuple[uuid.UUID, int] | None
    resource: Claim | None = None


@dataclass(frozen=True, slots=True)
class CheckView:
    results: tuple[PathResultView, ...]
    lost: tuple[LostView, ...]
    decision: str
    enforcement: str
    text: str


def _clock(moment: dt.datetime | None) -> str:
    return moment.astimezone(dt.UTC).strftime("%H:%M UTC") if moment is not None else "unknown"


def _ordinal(position: int) -> str:
    suffix = "th" if 10 <= position % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(position % 10, "th")
    return f"{position}{suffix}"


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def resource_label(claim: Claim) -> str:
    """The resource as agents read it: the first pattern of a path claim, else its key."""
    if claim.kind is ResourceKind.PATH and claim.patterns:
        return sanitize_inline(claim.patterns[0].text, 80)
    return sanitize_inline(claim.resource_key(), 80)


_QUEUED = (ClaimState.GRANTED, ClaimState.WAITING)


def _overlapping_waiters(claim: Claim, waiting: Sequence[Claim]) -> list[Claim]:
    return [waiter for waiter in waiting if waiter.id != claim.id and waiter.overlaps(claim)]


def queue_length(claim: Claim, waiting: Sequence[Claim]) -> int:
    """How many claims wait for ``claim``'s resources: the waiting claims of its scope that overlap it, itself
    counted when it waits; 0 for a claim that neither holds nor waits. ``waiting`` is its scope's waiting claims."""
    if claim.state not in _QUEUED:
        return 0
    overlapping = len(_overlapping_waiters(claim, waiting))
    return overlapping if claim.state is ClaimState.GRANTED else overlapping + 1


async def waiting_by_scope(
    reader: ClaimReader,
    org_id: uuid.UUID,
    claims: Sequence[Claim],
    *,
    history: ClaimHistory | None = None,
    moment: AsOf | None = None,
) -> dict[str, list[Claim]]:
    """The waiting claims of the scopes of the held and waiting ``claims``, in queue order, in one read; as of
    ``moment`` through ``history`` when one is given."""
    scopes = sorted({claim.scope for claim in claims if claim.state in _QUEUED})
    found: dict[str, list[Claim]] = {scope: [] for scope in scopes}
    if scopes:
        if moment is None:
            waiting = await reader.waiting_in_scopes(org_id, scopes)
        else:
            waiting = await require_history(history).waiting_in_scopes(org_id, scopes, moment=moment)
        for waiter in waiting:
            found.setdefault(waiter.scope, []).append(waiter)
    return found


def require_history(history: ClaimHistory | None) -> ClaimHistory:
    """The claims' history for an ``as_of`` read; 422 on ``/query/as_of`` while the server has none."""
    if history is None:
        raise ValidationFailed(
            "as_of is not answered for claims yet; read the present.", errors=[("/query/as_of", "not supported")]
        )
    return history


@service
class ClaimViews:
    def __init__(
        self,
        references: References,
        reader: ClaimReader,
        items: Items,
        clock: DatabaseClock,
        history: ClaimHistory | None = None,
        projects: Projects | None = None,
    ) -> None:
        """``projects`` decides which waiters a reader may count (D185); every application slice has it."""
        self._references = references
        self._reader = reader
        self._items = items
        self._clock = clock
        self._history = history
        self._projects = projects

    async def views(
        self,
        principal: Principal,
        claims: Sequence[Claim],
        *,
        now: dt.datetime | None = None,
        moment: AsOf | None = None,
    ) -> list[ClaimView]:
        """Views of ``claims`` for ``principal``: one reference read, one queue read per scope, one item read. As of
        ``moment``, the queues are read as they stood then and ``now`` defaults to its commit time."""
        if not claims:
            return []
        if now is None and moment is not None:
            now = moment.committed_at
        at = now or await self._clock.now()
        book = await self._book(principal.org_id, claims)
        queues = await self.readable_queues(principal, claims, moment=moment)
        humans = await self._items.human_ids(
            principal.org_id, [claim.item_id for claim in claims if claim.item_id is not None]
        )
        return [self._view(principal, claim, book, queues.get(claim.scope, []), humans, at) for claim in claims]

    async def readable_queues(
        self, principal: Principal, claims: Sequence[Claim], *, moment: AsOf | None = None
    ) -> dict[str, list[Claim]]:
        """The waiting claims of the scopes of ``claims`` that the reader may see: a scope of a source bound to
        several projects holds other projects' waiters, which are neither listed nor counted (D185)."""
        queues = await waiting_by_scope(self._reader, principal.org_id, claims, history=self._history, moment=moment)
        waiting = [waiter for queue in queues.values() for waiter in queue]
        visible = await readable_projects(self._projects, principal, waiting, shown=claims)
        return {scope: readable(queue, visible) for scope, queue in queues.items()}

    async def readable_projects(self, principal: Principal, claims: Sequence[Claim]) -> frozenset[uuid.UUID]:
        """The projects of ``claims`` the reader may see (``readable_projects`` with this slice's portfolio; a slice
        without one checks the token's project limit only)."""
        return await readable_projects(self._projects, principal, claims, shown=claims)

    async def queue_lengths(self, principal: Principal, claims: Sequence[Claim]) -> dict[uuid.UUID, int]:
        """Each claim's ``queue_length`` as the reader may count it (``queue_length`` over ``readable_queues``)."""
        queues = await self.readable_queues(principal, claims)
        return {claim.id: queue_length(claim, queues.get(claim.scope, [])) for claim in claims}

    async def view(
        self, principal: Principal, claim: Claim, *, now: dt.datetime | None = None, moment: AsOf | None = None
    ) -> ClaimView:
        return (await self.views(principal, [claim], now=now, moment=moment))[0]

    async def _book(self, org_id: uuid.UUID, claims: Iterable[Claim]) -> ReferenceBook:
        listed = list(claims)
        return await self._references.book(
            org_id,
            attributions=[_holder_attribution(claim) for claim in listed],
            members=[
                claim.reason.author_member_id
                for claim in listed
                if claim.reason is not None and claim.reason.author_member_id is not None
            ],
        )

    def _view(
        self,
        principal: Principal,
        claim: Claim,
        book: ReferenceBook,
        queue: Sequence[Claim],
        humans: Mapping[uuid.UUID, str],
        now: dt.datetime,
    ) -> ClaimView:
        overlapping = _overlapping_waiters(claim, queue)
        position: int | None = None
        if claim.state is ClaimState.WAITING:
            ahead = [
                waiter
                for waiter in overlapping
                if (waiter.queued_at or waiter.requested_at, waiter.id)
                < (claim.queued_at or claim.requested_at, claim.id)
            ]
            position = len(ahead) + 1
        author = claim.reason.author_member_id if claim.reason is not None else None
        receiver = claim.lease_class is LeaseClass.PARKED and claim.holder.member_id == principal.member_id
        return ClaimView(
            claim=claim,
            holder=self._holder(principal, claim, book, now),
            reason_author=book.member(author),
            queue_length=queue_length(claim, queue),
            queue_position=position,
            item_human_id=humans.get(claim.item_id) if claim.item_id is not None else None,
            now=now,
            show_parked_from=receiver or principal.org_role is OrgRole.ADMIN,
        )

    @staticmethod
    def _holder(principal: Principal, claim: Claim, book: ReferenceBook, now: dt.datetime) -> dict[str, Any]:
        """``HolderSummary``: a parked claim's holder is its receiver with no agent, device or session."""
        member = book.member(claim.holder.member_id)
        other_session = (
            claim.lease_class in (LeaseClass.SESSION, LeaseClass.CONNECTOR)
            and principal.member_id is not None
            and claim.holder.member_id == principal.member_id
            and claim.holder.session_id != principal.session_id
        )
        if claim.holder.session_id is None:
            return {"member": member, "your_other_session": False, "agent": None, "device": None, "session": None}
        body = book.attribution(_holder_attribution(claim), claim.granted_at or claim.requested_at or now)
        return {
            "member": member,
            "your_other_session": other_session,
            "agent": body.get("agent"),
            "device": body.get("device"),
            "session": body.get("session"),
        }

    # -- answers ---------------------------------------------------------------------------------------------------
    async def outcome(self, principal: Principal, result: ClaimResult) -> OutcomeView:
        others = [*result.conflicts, *result.listed, *result.possible]
        views = await self.views(principal, [result.claim, *others], now=result.decided_at)
        by_id = {view.claim.id: view for view in views}
        mine = by_id[result.claim.id]
        conflicts = tuple(ConflictView(by_id[claim.id]) for claim in result.conflicts)
        listed = tuple(ConflictView(by_id[claim.id]) for claim in result.listed) + tuple(
            ConflictView(by_id[claim.id], Overlap.POSSIBLE) for claim in result.possible
        )
        blocked = result.outcome in (Outcome.DENY, Outcome.QUEUE, Outcome.WARN)
        would_be = None
        if result.outcome is Outcome.DENY:
            would_be = max((view.view.queue_length for view in conflicts), default=0) + 1
        return OutcomeView(
            outcome=OUTCOMES[result.outcome],
            claim=mine,
            conflicts=conflicts,
            listed=listed,
            options=OPTIONS if blocked else (),
            would_be_position=would_be,
            text=self.text(result.outcome, mine, conflicts, listed, would_be or mine.queue_position or result.position),
        )

    def text(
        self,
        outcome: Outcome,
        mine: ClaimView,
        conflicts: Sequence[ConflictView],
        listed: Sequence[ConflictView],
        position: int | None,
    ) -> str:
        """The text form for agents (R6.2, claims.md "Conflict answers"); the server renders it, at most 600."""
        resource = resource_label(mine.claim)
        if not conflicts:
            end = mine.claim.effective_end()
            head = f"baton: {OUTCOMES[outcome]} {resource} ({mine.claim.mode.value}) until {_clock(end)}."
            if listed:
                names = ", ".join(_holder_name(view.view) for view in listed[:3])
                more = f" and {len(listed) - 3} more" if len(listed) > 3 else ""
                head += f" Also on it, compatible: {names}{more}."
            return _cut(head, TEXT_LIMIT)
        parts = [self._conflict_text(resource, view.view) for view in conflicts[:3]]
        if len(conflicts) > 3:
            parts.append(f"and {len(conflicts) - 3} more")
        first = conflicts[0].view
        name = _holder_name(first)
        options = (
            f" Options: wait (you would be {_ordinal(position or 1)}), ask {name} to hand it over "
            f"(baton handoff request {encode('clm', first.claim.id)}), or pick other work."
        )
        if outcome is Outcome.QUEUE:
            options = f" You are {_ordinal(position or 1)} in the queue until {_clock(mine.claim.wait_until)}."
        if outcome is Outcome.WARN:
            options = " Your edit is recorded inside a foreign claim; you hold an intent claim on it."
        body = " ".join(parts)
        return _cut(body, TEXT_LIMIT - len(options)) + options

    @staticmethod
    def _conflict_text(resource: str, view: ClaimView) -> str:
        claim = view.claim
        name = _holder_name(view)
        if claim.lease_class is LeaseClass.PARKED:
            return (
                f"baton: {resource} is reserved for {name}'s next session in this project after an accepted "
                f"handoff, until {_clock(claim.effective_end())}."
            )
        agent = view.holder.get("agent") or {}
        device = view.holder.get("device") or {}
        where = ""
        if agent or device:
            host = sanitize_inline(str(agent.get("host_kind", "an agent")), 40)
            on = sanitize_inline(str(device.get("name", "")), 40)
            where = f" ({host}{f' on {on}' if on else ''})"
        reason = ""
        if claim.reason is not None and claim.reason.text:
            author = view.reason_author or {}
            reason = " for " + frame(claim.reason.text, str(author.get("display_name", name)), None, 120)
        minutes = max(0, claim.seconds_remaining(view.now) // 60)
        return (
            f"baton: {resource} is held by {name}{where} since {_clock(claim.granted_at)}{reason}, "
            f"until {_clock(claim.effective_end())} (in {minutes} min)."
        )

    async def check(self, principal: Principal, result: CheckResult) -> CheckView:
        claims = [claim for answer in result.paths for claim in answer.claims]
        claims += [lost.successor for lost in result.lost if lost.successor is not None]
        views = {view.claim.id: view for view in await self.views(principal, claims, now=result.checked_at)}
        granted = {claimed.claim.patterns[0].text: claimed for claimed in result.claimed if claimed.claim.patterns}
        results: list[PathResultView] = []
        conflicting = False
        enforced_conflict = False
        for answer in result.paths:
            mine = granted.get(answer.path)
            conflicts: tuple[ConflictView, ...] = ()
            status = answer.answer.value
            if answer.answer in (PathAnswer.CONFLICT, PathAnswer.LISTED):
                conflicts = tuple(ConflictView(views[claim.id]) for claim in answer.claims)
            if answer.answer is PathAnswer.CONFLICT:
                conflicting = True
                enforced_conflict = enforced_conflict or any(
                    claim.enforcement is ClaimEnforcement.ENFORCED for claim in answer.claims
                )
            token = (
                (mine.claim.id, mine.claim.fencing_token or 0)
                if mine is not None and mine.claim.state is ClaimState.GRANTED
                else None
            )
            if answer.resource is not None:
                results.append(PathResultView(None, status, conflicts, None, answer.resource))
            else:
                results.append(PathResultView(answer.path, status, conflicts, token))
        lost = tuple(self._lost(item, views, result.checked_at) for item in result.lost)
        refused = result.viewer_refused
        if (enforced_conflict or refused) and result.enforcement is Enforcement.ENFORCE:
            decision = "deny"
        elif conflicting or lost or refused:
            decision = "warn"
        else:
            decision = "allow"
        text = self._check_text(results, lost)
        if refused:
            text = _cut(f"baton: {VIEWER_REFUSAL} {text}", CHECK_TEXT_LIMIT)
        return CheckView(tuple(results), lost, decision, result.enforcement.value, text)

    @staticmethod
    def _lost(item: LostToken, views: Mapping[uuid.UUID, ClaimView], now: dt.datetime | None) -> LostView:
        successor = views.get(item.successor.id) if item.successor is not None else None
        live = item.successor is not None and now is not None and item.successor.live(now)
        return LostView(
            item.claim_id,
            item.reason,
            item.at or now or dt.datetime.now(dt.UTC),
            successor.holder if successor else None,
            not live,
        )

    @staticmethod
    def _check_text(results: Sequence[PathResultView], lost: Sequence[LostView]) -> str:
        held = [result for result in results if result.status == PathAnswer.CONFLICT.value]
        if not held and not lost:
            return _cut(f"baton: {len(results)} path(s) checked, none held by others.", CHECK_TEXT_LIMIT)
        lines: list[str] = []
        for result in held[:3]:
            view = result.conflicts[0].view
            path = sanitize_inline(result.path or "", 80)
            lines.append(f"baton: {path} is held by {_holder_name(view)} until {_clock(view.claim.effective_end())}.")
        if len(held) > 3:
            lines.append(f"and {len(held) - 3} more paths held by others.")
        for item in lost[:3]:
            lines.append(f"baton: your claim {encode('clm', item.claim_id)} is no longer held ({item.reason}).")
        return _cut(" ".join(lines), CHECK_TEXT_LIMIT)


def _holder_attribution(claim: Claim) -> Attribution:
    return Attribution(
        org_id=claim.org_id,
        trust=TrustLevel.SYSTEM,
        member_id=claim.holder.member_id,
        session_id=claim.holder.session_id,
        lane_id=claim.holder.lane_id,
        service_account_id=claim.holder.service_account_id,
    )


def _holder_name(view: ClaimView) -> str:
    member = view.holder.get("member") or {}
    if view.holder.get("your_other_session"):
        return "your other session"
    return sanitize_inline(str(member.get("display_name", "another member")), 80)
