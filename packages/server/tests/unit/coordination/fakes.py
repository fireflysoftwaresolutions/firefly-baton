"""In-memory coordination ports: rows are copied in and out, so a change the service forgets to write is lost,
as it would be with the database."""

from __future__ import annotations

import copy
import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence

from baton_protocol.paths import ancestor_keys
from baton_protocol.problems import ProblemType
from baton_server.coordination.application.ports import ClaimFilter, DocumentHome, PathProject, SourceInfo
from baton_server.coordination.domain.claims import Claim, ClaimState, LeaseClass, ResourceKind
from baton_server.coordination.domain.policy import CoordinationPolicy
from baton_server.coordination.domain.targets import SessionTarget
from baton_server.journal.application.api import AsOf, JournalExtent
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest, page_of
from baton_server.shared.kernel.principal import Principal, ProjectRole
from baton_server.shared.persistence.positions import AsOfRefused
from packages.server.tests.unit.coordination.builders import PROJECT, SOURCE, START
from packages.server.tests.unit.shared.clock import FixedClock


class MemoryClaims:
    def __init__(self, clock: FixedClock, policy: CoordinationPolicy | None = None) -> None:
        self.clock = clock
        self.rows: dict[uuid.UUID, Claim] = {}
        self.lease_ends: dict[uuid.UUID, dt.datetime] = {}
        self.ended_sessions: set[uuid.UUID] = set()
        self.active_sessions: set[uuid.UUID] = set()
        self.token = 0
        self.locked: list[list[str]] = []
        self.policy = policy or CoordinationPolicy()
        self.roles: dict[uuid.UUID, ProjectRole] = {}
        self.hidden_projects: set[uuid.UUID] = set()
        self.sessions: dict[uuid.UUID, tuple[uuid.UUID, SessionTarget]] = {}  # session -> (member, target)
        self.stale_sessions: set[uuid.UUID] = set()
        self.source_kind = "git"
        self.base_uri: str | None = None
        self.branches: dict[str, set[uuid.UUID]] = {}
        self.single_sources: dict[uuid.UUID, uuid.UUID] = {}
        self.sources: dict[uuid.UUID, SourceInfo] = {SOURCE: SourceInfo(SOURCE, "git", frozenset({PROJECT}))}
        self.homes: dict[str, DocumentHome] = {}

    def add_session(self, principal: Principal, host_kind: str, *, state: str = "active") -> None:
        """A session of the principal's member in the project, last active now."""
        assert principal.session_id is not None
        assert principal.member_id is not None
        now = self.clock.current
        self.sessions[principal.session_id] = (
            principal.member_id,
            SessionTarget(principal.session_id, host_kind, state, now, now),
        )
        self.lease_ends.setdefault(principal.session_id, now + dt.timedelta(minutes=10))

    def _hydrate(self, claim: Claim) -> Claim:
        loaded = copy.copy(claim)
        session_id = loaded.holder.session_id
        if loaded.lease_class in (LeaseClass.SESSION, LeaseClass.CONNECTOR) and session_id is not None:
            loaded.session_lease_end = self.lease_ends.get(session_id, self.clock.current)
            ended = session_id in self.ended_sessions
            stale = session_id in self.stale_sessions
            loaded.session_live = not ended and not stale
            loaded.session_state = "ended" if ended else ("stale" if stale else "active")
        loaded.changed = False
        loaded.library_key = None  # not stored: a read learns it again, as from the database
        return loaded

    # ClaimScopes
    async def open(self, org_id: uuid.UUID, scopes: Sequence[str]) -> Mapping[str, MemoryScope]:
        self.locked.append(list(scopes))
        return {scope: MemoryScope(self, scope) for scope in scopes}

    async def lock_park(self, org_id: uuid.UUID, member_id: uuid.UUID, project_id: uuid.UUID) -> None:
        self.locked.append([f"park:{member_id}:{project_id}"])

    # ClaimReader
    async def get(self, org_id: uuid.UUID, claim_id: uuid.UUID) -> Claim | None:
        claim = self.rows.get(claim_id)
        return self._hydrate(claim) if claim is not None else None

    async def many(self, org_id: uuid.UUID, claim_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Claim]:
        return {claim_id: self._hydrate(self.rows[claim_id]) for claim_id in claim_ids if claim_id in self.rows}

    async def check_candidates(
        self, org_id: uuid.UUID, source_id: uuid.UUID, prefix_keys: Sequence[str]
    ) -> list[Claim]:
        return [
            self._hydrate(claim)
            for claim in self.rows.values()
            if claim.state is ClaimState.GRANTED
            and claim.source_id == source_id
            and any(pattern.pattern.prefix_key in prefix_keys for pattern in claim.patterns)
        ]

    async def list(self, org_id: uuid.UUID, claim_filter: ClaimFilter, page: PageRequest) -> Page[Claim]:
        return _filtered([self._hydrate(c) for c in self.rows.values()], claim_filter, page)

    async def held_by_members(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, int]:
        counts: dict[uuid.UUID, int] = {}
        for claim in self.rows.values():
            member = claim.holder.member_id
            if (
                member is not None
                and member in member_ids
                and claim.state is ClaimState.GRANTED
                and self._hydrate(claim).live(self.clock.current)
            ):
                counts[member] = counts.get(member, 0) + 1
        return counts

    async def member_locks(self, org_id: uuid.UUID, member_ids: Sequence[uuid.UUID]) -> list[Claim]:
        return [
            self._hydrate(c)
            for c in self.rows.values()
            if c.lease_class is LeaseClass.MEMBER and c.holder.member_id in member_ids and c.state is ClaimState.GRANTED
        ]

    async def scope_claims(self, org_id: uuid.UUID, scope: str, request: Claim | None = None) -> list[Claim]:
        return [
            self._hydrate(c)
            for c in self.rows.values()
            if c.scope == scope and c.state in (ClaimState.GRANTED, ClaimState.WAITING)
        ]

    async def due_organizations(self) -> list[uuid.UUID]:
        now = self.clock.current
        return sorted({c.org_id for c in self.rows.values() if self._hydrate(c).due_reason(now) is not None})

    async def organizations(self) -> list[uuid.UUID]:
        return sorted({c.org_id for c in self.rows.values() if c.state is ClaimState.GRANTED})

    async def ending_between(self, org_id: uuid.UUID, start: dt.datetime, end: dt.datetime) -> list[Claim]:
        return [
            self._hydrate(c)
            for c in self.rows.values()
            if c.state is ClaimState.GRANTED
            and (
                (c.hold_until is not None and start <= c.hold_until < end)
                or (c.lease_class is LeaseClass.CONNECTOR and c.lease_end is not None and start <= c.lease_end < end)
            )
        ]

    async def locks_ending_between(self, org_id: uuid.UUID, start: dt.datetime, end: dt.datetime) -> list[Claim]:
        found = [
            self._hydrate(c)
            for c in self.rows.values()
            if c.state is ClaimState.GRANTED
            and c.lease_class is LeaseClass.MEMBER
            and c.lease_end is not None
            and start <= c.lease_end < end
        ]
        return sorted(found, key=lambda c: (c.lease_end, c.id))

    async def delete_ended(self, org_id: uuid.UUID, *, cutoff: dt.datetime, limit: int) -> int:
        ended = sorted(
            (c for c in self.rows.values() if c.state.terminal and c.ended_at is not None and c.ended_at < cutoff),
            key=lambda c: (c.ended_at, c.id),
        )[:limit]
        for claim in ended:
            del self.rows[claim.id]
        return len(ended)

    async def parked_of(self, org_id: uuid.UUID, member_id: uuid.UUID, project_id: uuid.UUID) -> list[Claim]:
        return [
            self._hydrate(c)
            for c in self.rows.values()
            if c.lease_class is LeaseClass.PARKED
            and c.holder.member_id == member_id
            and c.project_id == project_id
            and c.state is ClaimState.GRANTED
        ]

    async def scopes_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[str]:
        return sorted(
            {
                claim.scope
                for claim in self.rows.values()
                if claim.holder.session_id == session_id and claim.state in (ClaimState.GRANTED, ClaimState.WAITING)
            }
        )

    async def queue(self, org_id: uuid.UUID, claim: Claim) -> list[Claim]:
        return sorted(
            (self._hydrate(c) for c in self.rows.values() if c.scope == claim.scope and c.state is ClaimState.WAITING),
            key=lambda c: (c.queued_at, c.id),
        )

    async def waiting_in_scopes(self, org_id: uuid.UUID, scopes: Sequence[str]) -> list[Claim]:
        wanted = set(scopes)
        return sorted(
            (self._hydrate(c) for c in self.rows.values() if c.scope in wanted and c.state is ClaimState.WAITING),
            key=lambda c: (c.queued_at, c.id),
        )

    async def due_scopes(self, org_id: uuid.UUID, limit: int) -> list[str]:
        now = self.clock.current
        return sorted({c.scope for c in self.rows.values() if self._hydrate(c).due_reason(now) is not None})[:limit]

    async def item_locks(self, org_id: uuid.UUID, item_ids: Sequence[uuid.UUID]) -> list[Claim]:
        return [self._hydrate(c) for c in self.rows.values() if c.item_id in item_ids and c.state is ClaimState.GRANTED]

    async def locks_on_branch(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_id: uuid.UUID, branch: str, renew_before: dt.datetime
    ) -> list[Claim]:
        return [
            self._hydrate(c)
            for c in self.rows.values()
            if c.lease_class is LeaseClass.MEMBER
            and c.holder.member_id == member_id
            and c.linked_branch == branch
            and c.state is ClaimState.GRANTED
            and c.lease_end is not None
            and c.lease_end < renew_before
        ]

    # SessionLeases
    async def extend(
        self, org_id: uuid.UUID, session_id: uuid.UUID, lease_time: dt.timedelta, at: dt.datetime
    ) -> dt.datetime:
        current = self.lease_ends.get(session_id, at)
        self.lease_ends[session_id] = max(current, at + lease_time)
        return self.lease_ends[session_id]

    async def end(self, org_id: uuid.UUID, session_id: uuid.UUID, at: dt.datetime) -> None:
        self.lease_ends[session_id] = at
        self.ended_sessions.add(session_id)

    async def active(self, org_id: uuid.UUID, session_id: uuid.UUID) -> bool:
        return session_id in self.active_sessions

    async def member_of(self, org_id: uuid.UUID, session_id: uuid.UUID) -> uuid.UUID | None:
        found = self.sessions.get(session_id)
        return found[0] if found is not None and session_id not in self.ended_sessions else None

    async def on_branch(
        self, org_id: uuid.UUID, source_id: uuid.UUID, branch: str
    ) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
        sessions = set(self.branches.get(branch, set()))
        return sessions, {self.sessions[s][0] for s in sessions if s in self.sessions}

    async def eligible(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        project_id: uuid.UUID,
        at: dt.datetime,
        exclude_session_id: uuid.UUID | None,
    ) -> list[SessionTarget]:
        found = [
            target
            for session_id, (member, target) in self.sessions.items()
            if member == member_id
            and session_id != exclude_session_id
            and session_id not in self.ended_sessions
            and self.lease_ends.get(session_id, at) > at
        ]
        return sorted(found, key=lambda t: (-t.last_activity_at.timestamp(), -t.started_at.timestamp(), t.id))

    # Projects
    async def project_of_path(self, org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> PathProject | None:
        return PathProject(PROJECT, self.policy, source_kind=self.source_kind, base_uri=self.base_uri)

    async def project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> PathProject | None:
        return PathProject(project_id, self.policy)

    async def role_of(self, principal: Principal, project_id: uuid.UUID) -> ProjectRole | None:
        if project_id in self.hidden_projects:
            return None
        return self.roles.get(principal.member_id or uuid.UUID(int=0), ProjectRole.CONTRIBUTOR)

    async def single_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        return self.single_sources.get(project_id)

    async def document_home(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, uri: str | None = None, provider_id: str | None = None
    ) -> DocumentHome | None:
        return self.homes.get(uri or provider_id or "")

    async def source(self, org_id: uuid.UUID, source_id: uuid.UUID) -> SourceInfo | None:
        return self.sources.get(source_id)

    async def default_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        bound = sorted(source.id for source in self.sources.values() if project_id in source.project_ids)
        return bound[0] if len(bound) == 1 else None


class MemoryItems:
    """Work items by human id."""

    def __init__(self) -> None:
        self.by_human: dict[str, uuid.UUID] = {}

    async def human_ids(self, org_id: uuid.UUID, item_ids: Sequence[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return {item_id: human for human, item_id in self.by_human.items() if item_id in item_ids}

    async def ids(self, org_id: uuid.UUID, human_ids: Sequence[str]) -> Mapping[str, uuid.UUID]:
        return {human: self.by_human[human] for human in human_ids if human in self.by_human}


class MemoryScope:
    def __init__(self, store: MemoryClaims, scope: str) -> None:
        self.store = store
        self._scope = scope
        self._decided_at = store.clock.current

    @property
    def scope(self) -> str:
        return self._scope

    @property
    def decided_at(self) -> dt.datetime:
        return self._decided_at

    async def candidates(self, request: Claim | None = None) -> list[Claim]:
        """As the repository's candidate query: every claim of the scope, or for a path request only the claims
        with a pattern whose prefix key is an ancestor of one of the request's prefixes or lies under one."""
        found = [
            claim
            for claim in self.store.rows.values()
            if claim.scope == self._scope and claim.state in (ClaimState.GRANTED, ClaimState.WAITING)
        ]
        if request is not None and request.kind is ResourceKind.PATH and request.patterns:
            prefixes = {pattern.pattern.prefix_key for pattern in request.patterns}
            ancestors = {
                key for prefix in prefixes for key in ancestor_keys(tuple(prefix.split("/")) if prefix else ())
            }

            def matches(prefix_key: str) -> bool:
                return prefix_key in ancestors or any(
                    prefix_key.startswith(prefix + "/") if prefix else prefix_key > "" for prefix in prefixes
                )

            found = [claim for claim in found if any(matches(p.pattern.prefix_key) for p in claim.patterns)]
        return [self.store._hydrate(claim) for claim in found]

    async def insert(self, claim: Claim) -> None:
        if claim.id in self.store.rows:
            raise RuntimeError("duplicate claim id")
        if claim.state is ClaimState.WAITING and (claim.queued_at is None or claim.wait_until is None):
            raise RuntimeError("a waiting claim needs queued_at and wait_until (table check)")
        self.store.rows[claim.id] = copy.copy(claim)

    async def update(self, claim: Claim) -> None:
        """As the repository writes it: conditional on the version read, which it then increments."""
        stored = self.store.rows.get(claim.id)
        if stored is None:
            raise RuntimeError("update of a claim that was never inserted")
        if stored.version != claim.version:
            raise RuntimeError("the claim changed since it was read")
        claim.version += 1
        self.store.rows[claim.id] = copy.copy(claim)

    async def next_fencing_token(self) -> int:
        self.store.token += 1
        return self.store.token


def _filtered(claims: Sequence[Claim], claim_filter: ClaimFilter, page: PageRequest) -> Page[Claim]:
    """listClaims' filters over claims in id order, a page at a time (the cursor carries the last id)."""
    after = page.after.id if page.after is not None else None
    rows = sorted(
        (
            c
            for c in claims
            if c.state in claim_filter.states
            and (claim_filter.session_id is None or c.holder.session_id == claim_filter.session_id)
            and (claim_filter.member_id is None or c.holder.member_id == claim_filter.member_id)
            and (claim_filter.project_id is None or c.project_id == claim_filter.project_id)
            and (claim_filter.source_id is None or c.source_id == claim_filter.source_id)
            and (claim_filter.kind is None or c.kind is claim_filter.kind)
            and (after is None or c.id > after)
        ),
        key=lambda c: c.id,
    )
    return page_of(rows, page, lambda c: Cursor(None, c.id))


class MemoryPositions:
    """The journal's positions: ``head`` is the latest; position ``n`` committed ``n`` minutes after START."""

    def __init__(self, head: int = 9) -> None:
        self.head_position = head

    async def commit_position(self) -> int:
        raise AssertionError("a read commits no position")

    async def head(self, org_id: uuid.UUID) -> int:
        return self.head_position

    async def extent(self, org_id: uuid.UUID) -> JournalExtent:
        return JournalExtent(self.head_position, 1, START + dt.timedelta(minutes=1))

    async def resolve(self, org_id: uuid.UUID, as_of: int | dt.datetime) -> AsOf:
        position = as_of if isinstance(as_of, int) else int((as_of - START).total_seconds() // 60)
        if position > self.head_position:
            raise AsOfRefused("past the head", slug=ProblemType.AS_OF_IN_FUTURE)
        return AsOf(position, START + dt.timedelta(minutes=position), self.head_position)


class MemoryClaimHistory:
    """``ClaimHistory`` over snapshots: ``record(position)`` keeps a copy of every row as it stands, and a read as of
    a position sees the latest snapshot at or below it (nothing before the first)."""

    def __init__(self, store: MemoryClaims) -> None:
        self.store = store
        self.snapshots: dict[int, dict[uuid.UUID, Claim]] = {}
        self.reads: list[str] = []
        """The reads by id asked of the history: ``get`` per claim, ``many`` per batch."""

    def record(self, position: int) -> None:
        self.snapshots[position] = copy.deepcopy(self.store.rows)

    def _at(self, moment: AsOf) -> list[Claim]:
        kept = [position for position in self.snapshots if position <= moment.position]
        rows = self.snapshots[max(kept)] if kept else {}
        return [self.store._hydrate(copy.deepcopy(claim)) for claim in rows.values()]

    async def get(self, org_id: uuid.UUID, claim_id: uuid.UUID, *, moment: AsOf) -> Claim | None:
        self.reads.append("get")
        return next((claim for claim in self._at(moment) if claim.id == claim_id), None)

    async def many(
        self, org_id: uuid.UUID, claim_ids: Collection[uuid.UUID], *, moment: AsOf
    ) -> dict[uuid.UUID, Claim]:
        self.reads.append("many")
        return {claim.id: claim for claim in self._at(moment) if claim.id in claim_ids}

    async def list(
        self, org_id: uuid.UUID, claim_filter: ClaimFilter, page: PageRequest, *, moment: AsOf
    ) -> Page[Claim]:
        return _filtered(self._at(moment), claim_filter, page)

    async def queue(self, org_id: uuid.UUID, claim: Claim, *, moment: AsOf) -> list[Claim]:
        waiting = [c for c in self._at(moment) if c.scope == claim.scope and c.state is ClaimState.WAITING]
        return sorted(waiting, key=lambda c: (c.queued_at, c.id))

    async def waiting_in_scopes(self, org_id: uuid.UUID, scopes: Sequence[str], *, moment: AsOf) -> list[Claim]:
        wanted = set(scopes)
        waiting = [c for c in self._at(moment) if c.scope in wanted and c.state is ClaimState.WAITING]
        return sorted(waiting, key=lambda c: (c.queued_at, c.id))
