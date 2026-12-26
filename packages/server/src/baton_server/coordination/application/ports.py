"""Ports of the coordination context (layout.md: ``ClaimScope`` opened by ``ClaimScopes.open``, ``ClaimRepository``
reads, ``FencingSequence``). Only an open ``ClaimScope`` changes a claim: every state change runs on one, after its
advisory locks are held (ADR 0005)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from baton_server.coordination.domain.claims import Claim, ClaimState, ResourceKind
from baton_server.coordination.domain.claims_map import TouchedPath
from baton_server.coordination.domain.policy import CoordinationPolicy
from baton_server.coordination.domain.targets import SessionTarget
from baton_server.journal.application.api import AsOf
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole


class ClaimScope(Protocol):
    """One locked scope inside the open unit of work."""

    @property
    def scope(self) -> str: ...

    @property
    def decided_at(self) -> dt.datetime:
        """``clock_timestamp()`` read once, right after every scope lock of the transaction was held."""
        ...

    async def candidates(self, request: Claim | None = None) -> list[Claim]:
        """Granted and waiting claims of the scope that could matter to ``request`` (the check candidates plus the
        range under each of its prefixes, waiters included), or all of them when ``request`` is None, each with
        ``session_lease_end``, ``session_live`` and ``carried_until`` filled in."""
        ...

    async def insert(self, claim: Claim) -> None: ...

    async def update(self, claim: Claim) -> None:
        """Write the claim's state, mode, token, times, patterns and links; conditional on its previous state."""
        ...

    async def next_fencing_token(self) -> int:
        """``nextval('fencing_token_seq')``: one global, strictly growing sequence."""
        ...


class ClaimScopes(Protocol):
    async def open(self, org_id: uuid.UUID, scopes: Sequence[str]) -> Mapping[str, ClaimScope]:
        """``pg_advisory_xact_lock`` of each scope's key in ascending key order, then the decision time."""
        ...

    async def delete_ended(self, org_id: uuid.UUID, *, cutoff: dt.datetime, limit: int) -> int:
        """One batch of terminal claims whose ``ended_at`` is before ``cutoff``, oldest first, their patterns with
        them; answers the rows deleted, in the calling unit (the 30-day cleanup, data-model "Retention")."""
        ...

    async def lock_park(self, org_id: uuid.UUID, member_id: uuid.UUID, project_id: uuid.UUID) -> None:
        """The park key of (member, project), taken before any scope lock: a handoff accept that parks claims and a
        session start that adopts them serialize on it (claims.md P10 and P16 step 1)."""
        ...


@dataclass(frozen=True, slots=True)
class ClaimFilter:
    project_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    member_id: uuid.UUID | None = None
    kind: ResourceKind | None = None
    states: tuple[ClaimState, ...] = (ClaimState.GRANTED, ClaimState.WAITING)
    source_id: uuid.UUID | None = None
    item_ids: tuple[uuid.UUID, ...] = ()
    visible_projects: frozenset[uuid.UUID] | None = None
    """Only the claims of these projects and of no project (None: of any project): the reader's, filtered in the read
    so that a page and its cursor hold only claims the reader may see (D185)."""


class ClaimReader(Protocol):
    async def get(self, org_id: uuid.UUID, claim_id: uuid.UUID) -> Claim | None: ...
    async def many(self, org_id: uuid.UUID, claim_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Claim]:
        """Claims by id in any state, in one read where the adapter has it; unknown ids are absent."""
        found: dict[uuid.UUID, Claim] = {}
        for claim_id in dict.fromkeys(claim_ids):
            claim = await self.get(org_id, claim_id)
            if claim is not None:
                found[claim_id] = claim
        return found

    async def check_candidates(
        self, org_id: uuid.UUID, source_id: uuid.UUID, prefix_keys: Sequence[str]
    ) -> list[Claim]:
        """P2's one query: live granted claims of the source whose pattern prefix key is one of ``prefix_keys``."""
        ...

    async def list(self, org_id: uuid.UUID, claim_filter: ClaimFilter, page: PageRequest) -> Page[Claim]: ...
    async def others_in_source(
        self,
        org_id: uuid.UUID,
        source_id: uuid.UUID,
        *,
        besides_session: uuid.UUID | None,
        branch_keys: Sequence[str] | None,
        limit: int,
        project_id: uuid.UUID,
    ) -> list[Claim]:
        """The newest ``limit`` live granted claims of the source in ``project_id`` not held by ``besides_session``
        (claims of no session included), in ``list``'s order, whose stored branch key is one of ``branch_keys`` (any
        when None), in one limited read."""
        ...

    async def others_by_branch(
        self, org_id: uuid.UUID, source_id: uuid.UUID, *, besides_session: uuid.UUID | None, project_id: uuid.UUID
    ) -> dict[str, int]:
        """How many of the claims ``others_in_source`` reads there are on each stored branch key (a key with none is
        absent), counted without loading them."""
        ...

    async def live_count(self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None) -> int:
        """How many live granted claims the project holds; as of ``moment``, how many were live then."""
        ...

    async def live_of_sessions(
        self,
        org_id: uuid.UUID,
        session_ids: Sequence[uuid.UUID],
        *,
        limit: int | None = None,
        moment: AsOf | None = None,
    ) -> list[Claim]:
        """The live granted claims of the sessions, by session, then in ``list``'s order, in one read; with
        ``limit``, each session's newest ``limit`` only; as of ``moment``, those live at its commit time."""
        ...

    async def live_counts_of_sessions(
        self, org_id: uuid.UUID, session_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, int]:
        """How many live granted claims each session holds; a session holding none is absent."""
        ...

    async def any_of_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        """Whether the member holds or waits for a claim, or ever did, in any state and any project (ended claims
        stay until their cleanup): one existence read of the member's rows (``claims_member_ix``)."""
        ...

    async def scopes_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID, *, carried: bool = False) -> list[str]:
        """Scopes of the session's granted (not carried) and waiting claims; with ``carried``, of the granted claims
        a pending handoff carries too (a revocation releases them, claims.md P13)."""
        ...

    async def carried_of_device(self, org_id: uuid.UUID, device_id: uuid.UUID) -> dict[uuid.UUID, str]:
        """The granted session-bound and connector claims a handoff carries whose holder session ran on the device
        and has ended: each claim's id and its scope (D323). A live session's claims end in its own session end
        (P13); item locks are the member's (P12)."""
        ...

    async def queue(self, org_id: uuid.UUID, claim: Claim) -> list[Claim]:
        """Waiting claims of the claim's scope, in queue order."""
        ...

    async def waiting_in_scopes(
        self, org_id: uuid.UUID, scopes: Sequence[str], *, near: Mapping[uuid.UUID, Collection[str]] | None = None
    ) -> list[Claim]:
        """Waiting claims of every scope in ``scopes``, in queue order (``queued_at``, then id), in one read. With
        ``near`` (each source's pattern prefixes), at least every waiter that can overlap a plain path claim of one of
        those sources with one of its prefixes, and every waiter that is not a plain path claim."""
        ...

    async def granted_in_scope(
        self, org_id: uuid.UUID, scope: str, *, limit: int, after: tuple[dt.datetime, uuid.UUID] | None = None
    ) -> list[Claim]:
        """The granted claims of ``scope``, whatever their kind or source, oldest grant first (then id), after the
        claim ``after`` names (its grant time and id), at most ``limit``, in one read: what can block a waiting claim
        of that scope."""
        ...

    async def due_scopes(self, org_id: uuid.UUID, limit: int) -> list[str]:
        """The sweeper's queries of P7 (``FOR UPDATE SKIP LOCKED``), grouped by scope."""
        ...

    async def oldest_due(self, org_id: uuid.UUID) -> float:
        """Seconds the oldest granted claim the sweeper's queries find past its end has waited, by database time; 0.0
        when none is due."""
        ...

    async def due_organizations(self) -> list[uuid.UUID]:
        """Organizations with something due for the sweeper (``baton_due_organizations()``, a definer resolver read
        before any organization is bound)."""
        ...

    async def organizations(self) -> list[uuid.UUID]:
        """Organizations with a live claim (the warnings job visits each)."""
        ...

    async def locks_ending_between(self, org_id: uuid.UUID, start: dt.datetime, end: dt.datetime) -> list[Claim]:
        """Granted member-bound work item locks whose ``lease_end`` is in ``[start, end)``, by lease end then id: the
        locks whose holders hear an hour ahead (claims.md P4)."""
        ...

    async def ending_between(self, org_id: uuid.UUID, start: dt.datetime, end: dt.datetime) -> list[Claim]:
        """Granted claims whose maximum hold (``hold_until``), connector lease or parked claim's lease (``lease_end``)
        ends in ``[start, end)``: the claims to warn 10 minutes ahead (R4.6, R38.24, R35.15)."""
        ...

    async def item_locks(
        self, org_id: uuid.UUID, item_ids: Sequence[uuid.UUID], *, moment: AsOf | None = None
    ) -> list[Claim]:
        """Granted and waiting claims of work items; as of ``moment``, each as it stood then."""
        ...

    async def locks_on_branch(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_id: uuid.UUID, branch: str, renew_before: dt.datetime
    ) -> list[Claim]:
        """Member-bound locks of the member linked to ``branch`` whose lease ends before ``renew_before`` (P4)."""
        ...

    async def member_locks(
        self, org_id: uuid.UUID, member_ids: Sequence[uuid.UUID], *, moment: AsOf | None = None
    ) -> list[Claim]:
        """Granted work item locks of the members, ordered by member, grant time and id (one query)."""
        ...

    async def scope_claims(self, org_id: uuid.UUID, scope: str, request: Claim | None = None) -> list[Claim]:
        """The candidates ``ClaimScope.candidates`` reads, without the scope lock: a read-only check of a resource
        that is not a path (documents, parts, datasets, named resources, items, activities)."""
        ...

    async def parked_of(self, org_id: uuid.UUID, member_id: uuid.UUID, project_id: uuid.UUID) -> list[Claim]:
        """Granted parked claims of the member in the project, no row lock (P16 step 2, ``claims_parked_member_ix``)."""
        ...


class ClaimHistory(Protocol):
    """Claims as they stood at a past moment (ADR 0036): the reads of ``ClaimReader`` that ``as_of`` answers,
    through ``AsOfReader`` over ``claims`` and ``claim_patterns`` and their history in the open ``REPEATABLE READ
    READ ONLY`` unit. A claim that did not exist then is None."""

    async def get(self, org_id: uuid.UUID, claim_id: uuid.UUID, *, moment: AsOf) -> Claim | None: ...
    async def many(
        self, org_id: uuid.UUID, claim_ids: Collection[uuid.UUID], *, moment: AsOf
    ) -> dict[uuid.UUID, Claim]:
        """These claims as they stood at ``moment``, in one read; claims that did not exist then are absent."""
        ...

    async def list(
        self, org_id: uuid.UUID, claim_filter: ClaimFilter, page: PageRequest, *, moment: AsOf
    ) -> Page[Claim]: ...
    async def queue(self, org_id: uuid.UUID, claim: Claim, *, moment: AsOf) -> list[Claim]: ...
    async def waiting_in_scopes(self, org_id: uuid.UUID, scopes: Sequence[str], *, moment: AsOf) -> list[Claim]: ...


class ClaimCounts(Protocol):
    """Claims held per person in one read (the team view, R31.6)."""

    async def held_by_members(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, int]:
        """Granted claims each member holds: their sessions' and connector claims, their work item locks and their
        parked claims; members holding none may be absent."""
        ...


class MemberClaims(Protocol):
    """A member's own live claims in a project, the newest with their count in one read (the briefing, R41.6)."""

    async def of_member_in_project(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        project_id: uuid.UUID,
        *,
        besides_session: uuid.UUID | None,
        limit: int,
    ) -> tuple[list[Claim], int]:
        """The newest ``limit`` live granted claims the member holds in the project, work item locks aside, that
        ``besides_session`` does not hold (their other sessions' and connector claims, and those parked for them),
        in ``list``'s order, and how many there are: one read, the count a window over the same rows
        (``claims_member_live_ix``)."""
        ...


class TouchedPaths(Protocol):
    """The paths the journal names in a source of a project (``journal_paths`` of roles ``edited``, ``committed``
    and ``moved_to``, of entries of that project), for the claims map (ADR 0046)."""

    async def touched(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        source_id: uuid.UUID,
        *,
        under_key: str,
        levels: int,
        since: dt.datetime,
        until: dt.datetime | None,
        recent_since: dt.datetime,
        limit: int,
        after_key: str | None = None,
    ) -> list[TouchedPath]:
        """Rows recorded after ``since`` and up to ``until`` (None: now) whose key is ``under_key`` or below it
        (``''``: the root), grouped by their key cut ``levels`` segments below ``under_key``, in path segment order
        (``string_to_array(key, '/') COLLATE "C"``, the order the map pages in), only the groups after
        ``after_key`` (a page cursor) when one is given, at most ``limit``; each with its latest touch, whether a
        path of the group goes deeper, and the latest touch after ``recent_since`` with its attribution."""
        ...


@dataclass(frozen=True, slots=True)
class SessionHolder:
    """Who a live session belongs to: its member (None for a service account's own session) and the service account
    whose delegated token opened it (None for a session the person's own tokens opened)."""

    member_id: uuid.UUID | None
    service_account_id: uuid.UUID | None
    agent_id: uuid.UUID | None = None
    """The agent the session runs, which a claim made for it from a token bound to no session journals."""


class SessionLeases(Protocol):
    """The sessions row a claim's lease follows (written by the coordination adapter inside the scope lock)."""

    async def extend(
        self, org_id: uuid.UUID, session_id: uuid.UUID, lease_time: dt.timedelta, at: dt.datetime
    ) -> dt.datetime:
        """``lease_end = GREATEST(lease_end, at + lease_time)``; returns the lease end."""
        ...

    async def end(self, org_id: uuid.UUID, session_id: uuid.UUID, at: dt.datetime) -> None:
        """``lease_end = at, state = 'ended'``, run by the first batch of a session end after its scope locks."""
        ...

    async def active(self, org_id: uuid.UUID, session_id: uuid.UUID) -> bool:
        """True when the session is in state ``active`` (a break of an active holder needs a confirmation)."""
        ...

    async def project_of(self, org_id: uuid.UUID, session_id: uuid.UUID) -> uuid.UUID | None:
        """The project of a session that has not ended; None for an ended or unknown session, or one in no
        project."""
        ...

    async def holder_of(self, org_id: uuid.UUID, session_id: uuid.UUID) -> SessionHolder | None:
        """The member and the service account of a session that has not ended; None for an ended or unknown one (a
        request or a check that names its session is checked against it)."""
        ...

    async def on_branch(
        self, org_id: uuid.UUID, source_id: uuid.UUID, branch: str
    ) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
        """The sessions whose current branch in the source is ``branch``, and their members (the pull request
        check's ``own_branch``, D46)."""
        ...

    async def eligible(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        project_id: uuid.UUID,
        at: dt.datetime,
        exclude_session_id: uuid.UUID | None,
    ) -> list[SessionTarget]:
        """Sessions of the member in the project that are not ended, whose ``lease_end`` is after ``at``, other than
        ``exclude_session_id`` (the handoff's sending session), read ``FOR SHARE`` and ordered by
        ``last_activity_at DESC, started_at DESC, id`` (P10 step 3)."""
        ...


@dataclass(frozen=True, slots=True)
class PathProject:
    """The project a path belongs to (the binding whose prefix covers it) and its coordination policy."""

    project_id: uuid.UUID
    policy: CoordinationPolicy
    archived: bool = False
    source_kind: str = "git"
    """``git`` or ``folder``: path claims in a folder source are advisory and every-branch (D90)."""
    base_uri: str | None = None
    """A folder's synced library: its path claims are compared in the library's document key space (D75)."""
    name: str | None = None
    """The project's name, as the answers that name a parked claim's project print it (D413); None where the port's
    reader does not say."""
    source: SourceInfo | None = field(default=None, compare=False)
    """The path's source, read with its binding: the claims a check meets there name it without another read; None
    where the port's reader does not say."""


@dataclass(frozen=True, slots=True)
class SourceInfo:
    """A source by id: its kind, the projects its live bindings name now, and the name the portfolio shows (its
    display URL; None where the port's reader does not say, and then no claim names it)."""

    id: uuid.UUID
    kind: str
    project_ids: frozenset[uuid.UUID]
    name: str | None = None


@dataclass(frozen=True, slots=True)
class DocumentHome:
    """The registered library of the claim's project that holds a document (ADR 0031 decisions 2 and 5): its source,
    how it compares paths, the document's key in it, and the provider id its alias pairs with that key, if learned."""

    source_id: uuid.UUID
    path_case: str
    uri_key: str
    provider_id: str | None


class Projects(Protocol):
    """What coordination needs of the portfolio, adapted from ``portfolio.application.api`` by the composition root."""

    async def project_of_path(self, org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> PathProject | None: ...
    async def projects_of_paths(
        self, org_id: uuid.UUID, source_id: uuid.UUID, paths: Sequence[str]
    ) -> Mapping[str, PathProject]:
        """Each path's project and policy, in one read of the source's bindings (D949); a path no binding covers is
        absent."""
        ...

    async def projects_and_roles_of_paths(
        self, principal: Principal, source_id: uuid.UUID, paths: Sequence[str]
    ) -> tuple[Mapping[str, PathProject], Mapping[uuid.UUID, ProjectRole]]:
        """``projects_of_paths`` in the caller's organization and ``project_roles`` of the projects found, from one
        read of those projects (a check's paths)."""
        ...

    async def project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> PathProject | None: ...
    async def role_of(self, principal: Principal, project_id: uuid.UUID) -> ProjectRole | None: ...
    async def project_roles(
        self, principal: Principal, project_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, ProjectRole]:
        """The caller's role on each of ``project_ids`` that it holds one on, in one read: a list of claims tests
        every claim's project against them once, not one read per claim."""
        ...

    async def visible_projects(self, principal: Principal) -> frozenset[uuid.UUID]:
        """Every project the caller may see (within its token's project limit and with a role there), in one read."""
        ...

    async def single_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        """The source of a project with exactly one binding (``ResourceRef.project`` names the source this way)."""
        ...

    async def document_home(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, uri: str | None = None, provider_id: str | None = None
    ) -> DocumentHome | None:
        """The project's library that holds a document named by exactly one of its URI and its provider id."""
        ...

    async def source(self, org_id: uuid.UUID, source_id: uuid.UUID) -> SourceInfo | None: ...
    async def dataset_source(
        self, org_id: uuid.UUID, project_id: uuid.UUID, namespace: str, name: str
    ) -> uuid.UUID | None:
        """The project's bound dataset source a dataset claim names by its namespace and name (D271); None when the
        project binds none at that address or over it."""
        ...

    async def default_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        """The source a project's reads default to: its only source; None when it has several (or none)."""
        ...


class HandoffReceivers(Protocol):
    """Who each pending handoff that carries a claim goes to (``Conflict.carried_by``): the handoffs context answers
    for it, so a conflict on a carried claim names the handoff and its receiver, never the sending session."""

    async def receivers(
        self, principal: Principal, handoff_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, str | None]:
        """Each handoff's receiver by name, as ``Handoff.receiver`` names it to the reader (a member's display
        name, a team's name), None when the reader may not see it; an unknown handoff is absent."""
        ...


class Items(Protocol):
    """Work items by the human id the API names them with, adapted from ``work.application.api``."""

    async def human_ids(self, org_id: uuid.UUID, item_ids: Sequence[uuid.UUID]) -> Mapping[uuid.UUID, str]: ...
    async def ids(self, org_id: uuid.UUID, human_ids: Sequence[str]) -> Mapping[str, uuid.UUID]: ...
