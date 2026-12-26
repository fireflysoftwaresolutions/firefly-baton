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
from baton_server.coordination.application.ports import (
    ClaimHistory,
    ClaimReader,
    HandoffReceivers,
    Items,
    Projects,
    SourceInfo,
)
from baton_server.coordination.application.visibility import readable, readable_projects
from baton_server.coordination.domain.claims import Claim, ClaimEnforcement, ClaimState, LeaseClass, ResourceKind
from baton_server.coordination.domain.policy import Enforcement
from baton_server.coordination.domain.resources import Overlap
from baton_server.coordination.domain.scope import Outcome, PathAnswer
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.attribution import Attribution, TrustLevel, agent_name
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.principal import OrgRole, Principal
from baton_server.shared.kernel.references import ReferenceBook, References
from baton_server.shared.kernel.text import frame, sanitize_inline

TEXT_LIMIT = 600
CHECK_TEXT_LIMIT = 1200
REASON_LIMIT = 500
OPTIONS = ("wait", "request_handoff", "pick_other_work")
SOURCED = (ResourceKind.PATH, ResourceKind.DOC, ResourceKind.DOC_PART, ResourceKind.DATASET)
"""The kinds whose claims name a source: a path's git or folder source, a document's library, a dataset's dataset
source (``Claim.source``)."""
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
    source: SourceInfo | None = None
    """``Claim.source``: the claimed resource's source while the claim's project binds it (read now)."""
    parked_project: Mapping[str, str] | None = None
    """``Conflict.parked_project``: a parked claim's project, ``{id, name}``, whose next session of the receiver
    takes it (D413); None for any other claim, or when the project's name is not known."""
    carried_by: Mapping[str, str | None] | None = None
    """``Conflict.carried_by``: the pending handoff that carries the claim and its receiver's name,
    ``{handoff, receiver}``; None for a claim no handoff carries."""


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


def _bound_source(claim: Claim, sources: Mapping[uuid.UUID, SourceInfo]) -> SourceInfo | None:
    """The claim's source when its kind names one, it has a name, and the claim's project binds it now."""
    if claim.kind not in SOURCED or claim.source_id is None or claim.project_id is None:
        return None
    info = sources.get(claim.source_id)
    if info is None or info.name is None or claim.project_id not in info.project_ids:
        return None
    return info


def resource_label(claim: Claim) -> str:
    """The resource as agents read it: the first pattern of a path claim, else its key."""
    return sanitize_inline(claim.resource_text(), 80)


_QUEUED = (ClaimState.GRANTED, ClaimState.WAITING)


class WaitingQueue:
    """A scope's waiting claims in queue order, grouped by what an overlap test reads of them (``Claim.overlap_key``):
    a claim is tested once against each group, so 200 identical root-like waiters cost one test, not 200.

    The path groups are indexed by their patterns' prefix keys, as :class:`CheckIndex` indexes a check's candidates:
    a path both patterns cover starts with both literal prefixes, so two patterns overlap only when one prefix is an
    ancestor of the other or equal to it. A path claim is tested only against the groups on its prefixes' lines;
    a synced folder's path claims, compared in their library's key space (D75), and every other kind are tested
    against every claim, and are tested by every claim."""

    def __init__(self, waiting: Sequence[Claim]) -> None:
        self._waiting = tuple(waiting)
        groups: dict[tuple[object, ...], list[int]] = {}
        for order, waiter in enumerate(self._waiting):
            groups.setdefault(waiter.overlap_key(), []).append(order)
        self._groups = [(self._waiting[orders[0]], orders) for orders in groups.values()]
        self._always: list[int] = []
        self._at: dict[str, list[int]] = {}
        """Prefix key → the path groups with a pattern of exactly that prefix."""
        self._under: dict[str, list[int]] = {}
        """Prefix key → the path groups with a pattern whose prefix is that key or lies under it."""
        for index, (first, _) in enumerate(self._groups):
            prefixes = _indexed_prefixes(first)
            if prefixes is None:
                self._always.append(index)
                continue
            for prefix in prefixes:
                self._at.setdefault(prefix, []).append(index)
                for ancestor in _prefix_line(prefix):
                    self._under.setdefault(ancestor, []).append(index)

    def overlapping(self, claim: Claim) -> list[Claim]:
        """The waiters that overlap ``claim``, in queue order; ``claim`` itself is not in its own queue."""
        found = sorted(order for index in self._candidates(claim) for order in self._tested(self._groups[index], claim))
        return [self._waiting[order] for order in found if self._waiting[order].id != claim.id]

    def _candidates(self, claim: Claim) -> Iterable[int]:
        prefixes = _indexed_prefixes(claim)
        if prefixes is None:
            return range(len(self._groups))
        picked = set(self._always)
        for prefix in prefixes:
            for ancestor in _prefix_line(prefix):
                picked.update(self._at.get(ancestor, ()))
            picked.update(self._under.get(prefix, ()))
        return picked

    @staticmethod
    def _tested(group: tuple[Claim, list[int]], claim: Claim) -> list[int]:
        first, orders = group
        return orders if first.overlaps(claim) else []


def _indexed_prefixes(claim: Claim) -> list[str] | None:
    """A plain path claim's distinct pattern prefix keys; None for a claim the index does not narrow: another kind, a
    synced folder's path claim or a path claim without patterns."""
    if claim.kind is not ResourceKind.PATH or not claim.patterns or claim.synced_library is not None:
        return None
    return list(dict.fromkeys(pattern.pattern.prefix_key for pattern in claim.patterns))


def _prefix_line(prefix: str) -> list[str]:
    """The prefix key and its ancestors up to the root (``""``): "src/api" → "", "src", "src/api"."""
    segments = prefix.split("/") if prefix else []
    return ["/".join(segments[:size]) for size in range(len(segments) + 1)]


def _length(claim: Claim, overlapping: int) -> int:
    if claim.state not in _QUEUED:
        return 0
    return overlapping if claim.state is ClaimState.GRANTED else overlapping + 1


def queue_length(claim: Claim, waiting: Sequence[Claim] | WaitingQueue) -> int:
    """How many claims wait for ``claim``'s resources: the waiting claims of its scope that overlap it, itself
    counted when it waits; 0 for a claim that neither holds nor waits. ``waiting`` is its scope's waiting claims (a
    :class:`WaitingQueue` built once when several claims of one scope are counted)."""
    if claim.state not in _QUEUED:
        return 0
    queue = waiting if isinstance(waiting, WaitingQueue) else WaitingQueue(waiting)
    return _length(claim, len(queue.overlapping(claim)))


async def waiting_by_scope(
    reader: ClaimReader,
    org_id: uuid.UUID,
    claims: Sequence[Claim],
    *,
    history: ClaimHistory | None = None,
    moment: AsOf | None = None,
) -> dict[str, list[Claim]]:
    """The waiting claims of the scopes of the held and waiting ``claims``, in queue order, in one read; as of
    ``moment`` through ``history`` when one is given. In the present, when every one is a plain path claim, only the
    waiters that can overlap one of them are read (:func:`near_prefixes`): a busy source's queue is mostly waiters of
    other files."""
    scopes = sorted({claim.scope for claim in claims if claim.state in _QUEUED})
    found: dict[str, list[Claim]] = {scope: [] for scope in scopes}
    if scopes:
        if moment is None:
            waiting = await reader.waiting_in_scopes(org_id, scopes, near=near_prefixes(claims))
        else:
            waiting = await require_history(history).waiting_in_scopes(org_id, scopes, moment=moment)
        for waiter in waiting:
            found.setdefault(waiter.scope, []).append(waiter)
    return found


def near_prefixes(claims: Sequence[Claim]) -> dict[uuid.UUID, set[str]] | None:
    """Each source's pattern prefix keys of the held and waiting ``claims``, when every one is a plain path claim
    (one :class:`WaitingQueue` narrows by its prefixes); None when one is not, and every waiter of its scope counts."""
    near: dict[uuid.UUID, set[str]] = {}
    for claim in claims:
        if claim.state not in _QUEUED:
            continue
        prefixes = _indexed_prefixes(claim)
        if prefixes is None or claim.source_id is None:
            return None
        near.setdefault(claim.source_id, set()).update(prefixes)
    return near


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
        handoffs: HandoffReceivers | None = None,
    ) -> None:
        """``projects`` decides which waiters a reader may count (D185); every application slice has it.
        ``handoffs`` names the receivers of the handoffs that carry claims; without it a carried claim names only
        its handoff."""
        self._references = references
        self._reader = reader
        self._items = items
        self._clock = clock
        self._history = history
        self._projects = projects
        self._handoffs = handoffs

    async def views(
        self,
        principal: Principal,
        claims: Sequence[Claim],
        *,
        now: dt.datetime | None = None,
        moment: AsOf | None = None,
        sources: Mapping[uuid.UUID, SourceInfo] | None = None,
    ) -> list[ClaimView]:
        """Views of ``claims`` for ``principal``: one reference read, one queue read per scope, one item read. As of
        ``moment``, the queues are read as they stood then and ``now`` defaults to its commit time. ``sources`` are
        sources already read in this unit with their live bindings (a check's), named as given."""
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
        named = await self._sources(principal.org_id, claims, sources or {})
        parked_in = await self._parked_projects(principal, claims)
        carried = await self._carried(principal, claims)
        indexed = {scope: WaitingQueue(queue) for scope, queue in queues.items()}
        empty = WaitingQueue(())
        return [
            self._view(principal, claim, book, indexed.get(claim.scope, empty), humans, at, named, parked_in, carried)
            for claim in claims
        ]

    async def _carried(self, principal: Principal, claims: Sequence[Claim]) -> dict[uuid.UUID, dict[str, str | None]]:
        """``Conflict.carried_by`` of each claim a pending handoff carries, its receivers named in one read."""
        handoffs = {claim.carried_by_handoff_id for claim in claims if claim.carried_by_handoff_id is not None}
        if not handoffs:
            return {}
        names = await self._handoffs.receivers(principal, handoffs) if self._handoffs is not None else {}
        return {handoff: {"handoff": encode("hof", handoff), "receiver": names.get(handoff)} for handoff in handoffs}

    async def _parked_projects(self, principal: Principal, claims: Sequence[Claim]) -> dict[uuid.UUID, dict[str, str]]:
        """The project of each parked claim, ``{id, name}``, read once per project: what others read a parked claim
        by (D413). Only a project the reader may see is named (D185): in a source two projects share, a parked claim
        of the other project conflicts without its project's name. A project whose name the port does not give is
        left out."""
        if self._projects is None:
            return {}
        parked = [claim for claim in claims if claim.lease_class is LeaseClass.PARKED and claim.project_id is not None]
        if not parked:
            return {}
        visible = await readable_projects(self._projects, principal, parked, shown=claims)
        found: dict[uuid.UUID, dict[str, str]] = {}
        for project_id in dict.fromkeys(claim.project_id for claim in parked):
            if project_id is None or project_id not in visible:
                continue
            project = await self._projects.project(principal.org_id, project_id)
            if project is not None and project.name:
                found[project_id] = {"id": encode("prj", project_id), "name": project.name}
        return found

    async def _sources(
        self, org_id: uuid.UUID, claims: Sequence[Claim], known: Mapping[uuid.UUID, SourceInfo]
    ) -> dict[uuid.UUID, SourceInfo]:
        """Each source the claims name, read once with the projects its live bindings name now (or as ``known``
        gives it, read so in this unit): a claim names its source only while its project binds it, so a binding
        removed after the claim stops naming it, even as of a past moment (the claim row's source id alone is never
        enough)."""
        if self._projects is None:
            return {}
        wanted = dict.fromkeys(
            claim.source_id
            for claim in claims
            if claim.kind in SOURCED and claim.source_id is not None and claim.project_id is not None
        )
        found: dict[uuid.UUID, SourceInfo] = {}
        for source_id in wanted:
            if source_id is None:
                continue
            info = known.get(source_id) or await self._projects.source(org_id, source_id)
            if info is not None:
                found[source_id] = info
        return found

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
        readable_now = await self.readable_queues(principal, claims)
        queues = {scope: WaitingQueue(queue) for scope, queue in readable_now.items()}
        return {claim.id: queue_length(claim, queues.get(claim.scope, WaitingQueue(()))) for claim in claims}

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
        queue: WaitingQueue,
        humans: Mapping[uuid.UUID, str],
        now: dt.datetime,
        sources: Mapping[uuid.UUID, SourceInfo] | None = None,
        parked_in: Mapping[uuid.UUID, Mapping[str, str]] | None = None,
        carried: Mapping[uuid.UUID, Mapping[str, str | None]] | None = None,
    ) -> ClaimView:
        overlapping = queue.overlapping(claim) if claim.state in _QUEUED else []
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
        parked = claim.lease_class is LeaseClass.PARKED
        receiver = claim.lease_class is LeaseClass.PARKED and claim.holder.member_id == principal.member_id
        return ClaimView(
            claim=claim,
            holder=self._holder(principal, claim, book, now),
            reason_author=book.member(author),
            queue_length=_length(claim, len(overlapping)),
            queue_position=position,
            item_human_id=humans.get(claim.item_id) if claim.item_id is not None else None,
            now=now,
            show_parked_from=receiver or principal.org_role is OrgRole.ADMIN,
            source=_bound_source(claim, sources or {}),
            parked_project=(parked_in or {}).get(claim.project_id) if parked and claim.project_id else None,
            carried_by=(carried or {}).get(claim.carried_by_handoff_id) if claim.carried_by_handoff_id else None,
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
        if first.claim.lease_class is LeaseClass.PARKED or first.carried_by is not None:
            # Handed over already, or being handed over: it waits for its receiver (D413).
            options = f" Options: wait (you would be {_ordinal(position or 1)}) or pick other work."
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
            parked = parked_words(name, view.parked_project)
            return f"baton: {resource} is {parked}, until {_clock(claim.effective_end())}."
        if view.carried_by is not None:
            return f"baton: {resource} {carried_words(view.carried_by)}, until {_clock(claim.effective_end())}."
        agent = view.holder.get("agent") or {}
        device = view.holder.get("device") or {}
        where = ""
        if agent or device:
            host = sanitize_inline(agent_name(agent.get("host_kind"), agent.get("label")), 40)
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
        # One view per claim: a claim in the way of 1,000 paths is in each of their answers.
        found = {claim.id: claim for answer in result.paths for claim in answer.claims}
        found.update((lost.successor.id, lost.successor) for lost in result.lost if lost.successor is not None)
        claims = list(found.values())
        views = {
            view.claim.id: view
            for view in await self.views(principal, claims, now=result.checked_at, sources=result.sources)
        }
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
        # A cloud session only advises (R38.8, D30): its check warns where the project enforces, as its edit intents
        # do, and the answer keeps the project's enforcement, which the git hooks of its environment apply.
        advising = principal.trust is TrustLevel.CLOUD_REPORTED
        if (enforced_conflict or refused) and result.enforcement is Enforcement.ENFORCE and not advising:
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


def parked_words(name: str, project: Mapping[str, str] | None) -> str:
    """How others read a parked claim, in the glossary's word and with no pronoun, which baton does not know (D413):
    "parked for Ben Okafor's next session in Payments"; without the project's name, "…'s next session". ``name`` is
    already cleaned; the project's name is cleaned here."""
    where = f" in {sanitize_inline(str(project['name']), 80)}" if project and project.get("name") else ""
    return f"parked for {name}'s next session{where}"


def carried_words(carried_by: Mapping[str, str | None]) -> str:
    """How others read a claim a pending handoff carries: "waits in handoff hof_… to Ben Okafor", or without the
    receiver a reader may not see. The receiver's name is cleaned here."""
    receiver = carried_by.get("receiver")
    to = f" to {sanitize_inline(receiver, 80)}" if receiver else ""
    return f"waits in handoff {sanitize_inline(str(carried_by.get('handoff')), 40)}{to}"


def _holder_name(view: ClaimView) -> str:
    member = view.holder.get("member") or {}
    if view.holder.get("your_other_session"):
        return "your other session"
    return sanitize_inline(str(member.get("display_name", "another member")), 80)
