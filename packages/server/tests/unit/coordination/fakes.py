"""In-memory coordination ports: rows are copied in and out, so a change the service forgets to write is lost,
as it would be with the database."""

from __future__ import annotations

import copy
import datetime as dt
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence

from baton_protocol.paths import ancestor_keys
from baton_protocol.problems import ProblemType
from baton_server.coordination.application.ports import (
    ClaimFilter,
    DocumentHome,
    PathProject,
    SessionHolder,
    SourceInfo,
)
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
        self.session_projects: dict[uuid.UUID, uuid.UUID] = {}
        self.granted_read = 0
        """How many granted claims ``granted_in_scope`` answered in all."""
        self.rows: dict[uuid.UUID, Claim] = {}
        self.lease_ends: dict[uuid.UUID, dt.datetime] = {}
        self.ended_sessions: set[uuid.UUID] = set()
        self.active_sessions: set[uuid.UUID] = set()
        self.token = 0
        self.locked: list[list[str]] = []
        self.near_reads: list[dict[uuid.UUID, set[str]] | None] = []
        """The ``near`` of each read of waiting claims: None when the whole queue of the scopes was read."""
        self.policy = policy or CoordinationPolicy()
        self.roles: dict[uuid.UUID, ProjectRole] = {}
        self.hidden_projects: set[uuid.UUID] = set()
        self.sessions: dict[uuid.UUID, tuple[uuid.UUID, SessionTarget]] = {}  # session -> (member, target)
        self.session_agents: dict[uuid.UUID, uuid.UUID] = {}
        """session -> the agent it runs, as the sessions row names it."""
        self.session_accounts: dict[uuid.UUID, uuid.UUID] = {}  # session -> the service account that opened it
        self.service_sessions: dict[uuid.UUID, uuid.UUID] = {}  # a service account's own session -> the account
        self.stale_sessions: set[uuid.UUID] = set()
        self.session_devices: dict[uuid.UUID, uuid.UUID] = {}  # session -> the device it runs on
        self.source_kind = "git"
        self.project_names: dict[uuid.UUID, str] = {PROJECT: "Payments"}
        self.base_uri: str | None = None
        self.branches: dict[str, set[uuid.UUID]] = {}
        self.single_sources: dict[uuid.UUID, uuid.UUID] = {}
        self.sources: dict[uuid.UUID, SourceInfo] = {SOURCE: SourceInfo(SOURCE, "git", frozenset({PROJECT}))}
        self.dataset_sources: dict[tuple[uuid.UUID, str, str], uuid.UUID] = {}
        """(project, namespace, name) -> the project's bound dataset source at that address."""
        self.homes: dict[str, DocumentHome] = {}

    def add_session(
        self, principal: Principal, host_kind: str, *, state: str = "active", source: uuid.UUID | None = None
    ) -> None:
        """A session of the principal's member in the project, last active now, working in ``source``."""
        assert principal.session_id is not None
        assert principal.member_id is not None
        now = self.clock.current
        self.sessions[principal.session_id] = (
            principal.member_id,
            SessionTarget(principal.session_id, host_kind, state, now, now, source),
        )
        if principal.service_account_id is not None:
            self.session_accounts[principal.session_id] = principal.service_account_id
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

    def _live_newest_first(self, keep: Callable[[Claim], bool]) -> list[Claim]:
        now = self.clock.current
        live = [claim for claim in map(self._hydrate, self.rows.values()) if claim.live(now) and keep(claim)]
        live.sort(key=lambda claim: claim.id)
        return sorted(live, key=lambda claim: claim.requested_at, reverse=True)

    def _others(self, source_id: uuid.UUID, besides_session: uuid.UUID | None, project_id: uuid.UUID) -> list[Claim]:
        """The others' live granted claims of the source in the project, newest first."""

        def other(claim: Claim) -> bool:
            return (
                claim.state is ClaimState.GRANTED
                and claim.source_id == source_id
                and claim.holder.session_id != besides_session
                and claim.project_id == project_id
            )

        return self._live_newest_first(other)

    async def of_member_in_project(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        project_id: uuid.UUID,
        *,
        besides_session: uuid.UUID | None,
        limit: int,
    ) -> tuple[list[Claim], int]:
        def own(claim: Claim) -> bool:
            return (
                claim.state is ClaimState.GRANTED
                and claim.holder.member_id == member_id
                and claim.project_id == project_id
                and claim.kind is not ResourceKind.ITEM
                and claim.holder.session_id != besides_session
            )

        found = self._live_newest_first(own)
        return found[:limit], len(found)

    @staticmethod
    def _branch_key(claim: Claim) -> str:
        return claim.branch_scope.pattern_key if claim.branch_scope is not None else "**"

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
        found = self._others(source_id, besides_session, project_id)
        return [claim for claim in found if branch_keys is None or self._branch_key(claim) in branch_keys][:limit]

    async def others_by_branch(
        self, org_id: uuid.UUID, source_id: uuid.UUID, *, besides_session: uuid.UUID | None, project_id: uuid.UUID
    ) -> dict[str, int]:
        counts: dict[str, int] = {}
        for claim in self._others(source_id, besides_session, project_id):
            counts[self._branch_key(claim)] = counts.get(self._branch_key(claim), 0) + 1
        return counts

    async def oldest_due(self, org_id: uuid.UUID) -> float:
        now = self.clock.current
        ends = [
            end
            for claim in map(self._hydrate, self.rows.values())
            if claim.state is ClaimState.GRANTED
            and claim.due_reason(now) is not None
            and (end := claim.effective_end()) is not None
        ]
        return max(0.0, (now - min(ends)).total_seconds()) if ends else 0.0

    async def live_count(self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None) -> int:
        return len(self._live_newest_first(lambda claim: claim.project_id == project_id))

    async def live_of_sessions(
        self,
        org_id: uuid.UUID,
        session_ids: Sequence[uuid.UUID],
        *,
        limit: int | None = None,
        moment: AsOf | None = None,
    ) -> list[Claim]:
        """The live claims of the present: the memory store keeps no history, so ``moment`` reads the same."""
        wanted = set(session_ids)
        found = sorted(
            self._live_newest_first(lambda claim: claim.holder.session_id in wanted),
            key=lambda claim: str(claim.holder.session_id),
        )
        if limit is None:
            return found
        kept: dict[uuid.UUID | None, int] = {}
        newest: list[Claim] = []
        for claim in found:
            if kept.get(claim.holder.session_id, 0) < limit:
                kept[claim.holder.session_id] = kept.get(claim.holder.session_id, 0) + 1
                newest.append(claim)
        return newest

    async def any_of_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> bool:
        return any(claim.org_id == org_id and claim.holder.member_id == member_id for claim in self.rows.values())

    async def live_counts_of_sessions(
        self, org_id: uuid.UUID, session_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, int]:
        counts: dict[uuid.UUID, int] = {}
        for claim in await self.live_of_sessions(org_id, session_ids):
            if claim.holder.session_id is not None:
                counts[claim.holder.session_id] = counts.get(claim.holder.session_id, 0) + 1
        return counts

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

    async def member_locks(
        self, org_id: uuid.UUID, member_ids: Sequence[uuid.UUID], *, moment: AsOf | None = None
    ) -> list[Claim]:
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
                or (
                    c.lease_class in (LeaseClass.CONNECTOR, LeaseClass.PARKED)
                    and c.lease_end is not None
                    and start <= c.lease_end < end
                )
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

    async def scopes_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID, *, carried: bool = False) -> list[str]:
        return sorted(
            {
                claim.scope
                for claim in self.rows.values()
                if claim.holder.session_id == session_id
                and claim.state in (ClaimState.GRANTED, ClaimState.WAITING)
                and (carried or claim.state is ClaimState.WAITING or claim.carried_by_handoff_id is None)
            }
        )

    async def carried_of_device(self, org_id: uuid.UUID, device_id: uuid.UUID) -> dict[uuid.UUID, str]:
        found = [
            claim
            for claim in self.rows.values()
            if claim.state is ClaimState.GRANTED
            and claim.carried_by_handoff_id is not None
            and claim.lease_class in (LeaseClass.SESSION, LeaseClass.CONNECTOR)
            and claim.holder.session_id is not None
            and claim.holder.session_id in self.ended_sessions
            and self.session_devices.get(claim.holder.session_id) == device_id
        ]
        return {claim.id: claim.scope for claim in sorted(found, key=lambda claim: (claim.scope, claim.id))}

    async def queue(self, org_id: uuid.UUID, claim: Claim) -> list[Claim]:
        return sorted(
            (self._hydrate(c) for c in self.rows.values() if c.scope == claim.scope and c.state is ClaimState.WAITING),
            key=lambda c: (c.queued_at, c.id),
        )

    async def granted_in_scope(
        self, org_id: uuid.UUID, scope: str, *, limit: int, after: tuple[dt.datetime, uuid.UUID] | None = None
    ) -> list[Claim]:
        found = [c for c in self.rows.values() if c.scope == scope and c.state is ClaimState.GRANTED]
        ordered = sorted(found, key=lambda c: (c.granted_at or c.requested_at, c.id))
        page = [c for c in ordered if after is None or (c.granted_at or c.requested_at, c.id) > after][:limit]
        self.granted_read += len(page)
        return page

    async def waiting_in_scopes(
        self, org_id: uuid.UUID, scopes: Sequence[str], *, near: Mapping[uuid.UUID, Collection[str]] | None = None
    ) -> list[Claim]:
        """With ``near``, the waiters the repository reads too: those with a pattern of one of ``near``'s sources on a
        prefix's line to the root or under it, and every waiter that is not a plain path claim."""
        wanted = set(scopes)
        self.near_reads.append(None if near is None else {source: set(found) for source, found in near.items()})

        def kept(claim: Claim) -> bool:
            if near is None or claim.kind is not ResourceKind.PATH or claim.doc_uri is not None:
                return True
            prefixes = near.get(claim.source_id, ()) if claim.source_id is not None else ()
            line = {key for prefix in prefixes for key in ancestor_keys(tuple(prefix.split("/")) if prefix else ())}
            return any(
                pattern.pattern.prefix_key in line
                or any(pattern.pattern.prefix_key.startswith(f"{prefix}/") or prefix == "" for prefix in prefixes)
                for pattern in claim.patterns
            )

        return sorted(
            (
                self._hydrate(c)
                for c in self.rows.values()
                if c.scope in wanted and c.state is ClaimState.WAITING and kept(self._hydrate(c))
            ),
            key=lambda c: (c.queued_at, c.id),
        )

    async def due_scopes(self, org_id: uuid.UUID, limit: int) -> list[str]:
        now = self.clock.current
        return sorted({c.scope for c in self.rows.values() if self._hydrate(c).due_reason(now) is not None})[:limit]

    async def item_locks(
        self, org_id: uuid.UUID, item_ids: Sequence[uuid.UUID], *, moment: AsOf | None = None
    ) -> list[Claim]:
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

    async def project_of(self, org_id: uuid.UUID, session_id: uuid.UUID) -> uuid.UUID | None:
        return self.session_projects.get(session_id) if session_id not in self.ended_sessions else None

    async def holder_of(self, org_id: uuid.UUID, session_id: uuid.UUID) -> SessionHolder | None:
        if session_id in self.ended_sessions:
            return None
        if session_id in self.service_sessions:
            return SessionHolder(None, self.service_sessions[session_id])
        found = self.sessions.get(session_id)
        if found is None:
            return None
        return SessionHolder(found[0], self.session_accounts.get(session_id), self.session_agents.get(session_id))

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

    async def projects_of_paths(
        self, org_id: uuid.UUID, source_id: uuid.UUID, paths: Sequence[str]
    ) -> Mapping[str, PathProject]:
        found = {path: await self.project_of_path(org_id, source_id, path) for path in paths}
        return {path: project for path, project in found.items() if project is not None}

    async def project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> PathProject | None:
        return PathProject(project_id, self.policy, name=self.project_names.get(project_id))

    async def role_of(self, principal: Principal, project_id: uuid.UUID) -> ProjectRole | None:
        if project_id in self.hidden_projects:
            return None
        return self.roles.get(principal.member_id or uuid.UUID(int=0), ProjectRole.CONTRIBUTOR)

    async def projects_and_roles_of_paths(
        self, principal: Principal, source_id: uuid.UUID, paths: Sequence[str]
    ) -> tuple[Mapping[str, PathProject], Mapping[uuid.UUID, ProjectRole]]:
        found = await self.projects_of_paths(principal.org_id, source_id, paths)
        return found, await self.project_roles(principal, {project.project_id for project in found.values()})

    async def project_roles(
        self, principal: Principal, project_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, ProjectRole]:
        found = {project_id: await MemoryClaims.role_of(self, principal, project_id) for project_id in project_ids}
        return {project_id: role for project_id, role in found.items() if role is not None}

    async def visible_projects(self, principal: Principal) -> frozenset[uuid.UUID]:
        """Every project a claim names, but the hidden ones and those outside the token's project limit."""
        named = {PROJECT, *(claim.project_id for claim in self.rows.values() if claim.project_id is not None)}
        return frozenset(p for p in named if p not in self.hidden_projects and principal.can_see_project(p))

    async def single_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        return self.single_sources.get(project_id)

    async def document_home(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, uri: str | None = None, provider_id: str | None = None
    ) -> DocumentHome | None:
        return self.homes.get(uri or provider_id or "")

    async def source(self, org_id: uuid.UUID, source_id: uuid.UUID) -> SourceInfo | None:
        return self.sources.get(source_id)

    async def dataset_source(
        self, org_id: uuid.UUID, project_id: uuid.UUID, namespace: str, name: str
    ) -> uuid.UUID | None:
        return self.dataset_sources.get((project_id, namespace, name))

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
        row = copy.copy(claim)
        row.stored = True  # as every claim read from the table is
        self.store.rows[claim.id] = row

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
            and (
                claim_filter.visible_projects is None
                or c.project_id is None
                or c.project_id in claim_filter.visible_projects
            )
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
