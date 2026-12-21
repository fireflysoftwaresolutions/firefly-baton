"""In-memory coordination ports: rows are copied in and out, so a change the service forgets to write is lost,
as it would be with the database."""

from __future__ import annotations

import copy
import datetime as dt
import uuid
from collections.abc import Mapping, Sequence

from baton_server.coordination.application.ports import ClaimFilter, PathProject
from baton_server.coordination.domain.claims import Claim, ClaimState, LeaseClass
from baton_server.coordination.domain.policy import CoordinationPolicy
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole
from packages.server.tests.unit.coordination.builders import PROJECT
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

    def _hydrate(self, claim: Claim) -> Claim:
        loaded = copy.copy(claim)
        if loaded.lease_class is LeaseClass.SESSION and loaded.holder.session_id is not None:
            loaded.session_lease_end = self.lease_ends.get(loaded.holder.session_id, self.clock.current)
            loaded.session_live = loaded.holder.session_id not in self.ended_sessions
        loaded.changed = False
        return loaded

    # ClaimScopes
    async def open(self, org_id: uuid.UUID, scopes: Sequence[str]) -> Mapping[str, MemoryScope]:
        self.locked.append(list(scopes))
        return {scope: MemoryScope(self, scope) for scope in scopes}

    # ClaimReader
    async def get(self, org_id: uuid.UUID, claim_id: uuid.UUID) -> Claim | None:
        claim = self.rows.get(claim_id)
        return self._hydrate(claim) if claim is not None else None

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
        rows = [self._hydrate(c) for c in self.rows.values() if c.state in claim_filter.states]
        return Page(rows[: page.limit], None)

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

    # Projects
    async def project_of_path(self, org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> PathProject | None:
        return PathProject(PROJECT, self.policy)

    async def project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> PathProject | None:
        return PathProject(project_id, self.policy)

    async def role_of(self, principal: Principal, project_id: uuid.UUID) -> ProjectRole | None:
        return self.roles.get(principal.member_id or uuid.UUID(int=0), ProjectRole.CONTRIBUTOR)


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
        return [
            self.store._hydrate(claim)
            for claim in self.store.rows.values()
            if claim.scope == self._scope and claim.state in (ClaimState.GRANTED, ClaimState.WAITING)
        ]

    async def insert(self, claim: Claim) -> None:
        if claim.id in self.store.rows:
            raise RuntimeError("duplicate claim id")
        if claim.state is ClaimState.WAITING and (claim.queued_at is None or claim.wait_until is None):
            raise RuntimeError("a waiting claim needs queued_at and wait_until (table check)")
        self.store.rows[claim.id] = copy.copy(claim)

    async def update(self, claim: Claim) -> None:
        if claim.id not in self.store.rows:
            raise RuntimeError("update of a claim that was never inserted")
        self.store.rows[claim.id] = copy.copy(claim)

    async def next_fencing_token(self) -> int:
        self.store.token += 1
        return self.store.token
