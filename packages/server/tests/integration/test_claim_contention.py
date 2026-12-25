"""NFR-7 through coordination's own procedures: 1,000 contending claim requests from 20 sessions on two "replicas"
(two started pyfly contexts, each with its own pool) against one PostgreSQL, on overlapping patterns of one
repository, run by ``ClaimService`` exactly as its handlers run it.

Each contender requests claims (P1: granted, queued when it asks to wait, or denied), releases its granted claims
with their tokens (P3, which grants the waiters, P8), withdraws waiting requests (P5) and sweeps its scope (P7). One
contender's laptop dies halfway (its session's lease is cut), so its claims become due and are expired by the next
grant that meets them or by a sweep. The procedures run on the Database engineer's repositories (``ClaimRepository``,
``SqlSessions``) and append through the journal service and ``JournalRepository``.

Afterwards the claims and the journal are replayed: no two incompatible claims of different holders on overlapping
patterns were ever granted at the same time, the fencing tokens of the journal's grants and upgrades rise in
journal order, the chain has no gap, every claim has exactly one creation entry and one end, and no waiting
request is left that nothing blocks.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import itertools
import json
import random
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import pytest
from pyfly.container import component
from pyfly.context import ApplicationContext
from pyfly.data.transaction import TransactionManagerRegistry, bind_registry

from baton_protocol.paths import keys_overlap
from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.coordination.application.claims import ClaimService, ClaimSpec
from baton_server.coordination.application.ports import PathProject, Projects
from baton_server.coordination.domain.claims import Mode, ResourceKind
from baton_server.coordination.domain.policy import CoordinationPolicy
from baton_server.coordination.domain.scope import Outcome
from baton_server.execution.adapters.persistence.execution import SqlSessions
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import DomainError
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.principal import Principal, PrincipalKind, ProjectRole, Scope, Surface
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.units import in_unit, slice_of

SESSIONS = 20
REQUESTS = 1000
DIRECTORIES = 6
DEAD_AFTER = 25
POLICY = CoordinationPolicy()


@component
class OneProject(Projects):
    """The portfolio as coordination sees it here: every path of the source is in the organization's project."""

    project_id: uuid.UUID = uuid.UUID(int=0)

    async def project_of_path(self, org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> PathProject | None:
        return PathProject(self.project_id, POLICY)

    async def projects_of_paths(
        self, org_id: uuid.UUID, source_id: uuid.UUID, paths: Sequence[str]
    ) -> Mapping[str, PathProject]:
        found = {path: await self.project_of_path(org_id, source_id, path) for path in paths}
        return {path: project for path, project in found.items() if project is not None}

    async def project(self, org_id: uuid.UUID, project_id: uuid.UUID) -> PathProject | None:
        return PathProject(project_id, POLICY)

    async def role_of(self, principal: Principal, project_id: uuid.UUID) -> ProjectRole | None:
        return ProjectRole.CONTRIBUTOR

    async def projects_and_roles_of_paths(
        self, principal: Principal, source_id: uuid.UUID, paths: Sequence[str]
    ) -> tuple[Mapping[str, PathProject], Mapping[uuid.UUID, ProjectRole]]:
        found = await self.projects_of_paths(principal.org_id, source_id, paths)
        return found, await self.project_roles(principal, {project.project_id for project in found.values()})

    async def project_roles(
        self, principal: Principal, project_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, ProjectRole]:
        return dict.fromkeys(project_ids, ProjectRole.CONTRIBUTOR)

    async def single_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        return None


@dataclass
class World:
    org: Any
    sessions: list[tuple[uuid.UUID, uuid.UUID]]  # (session, member)


async def prepare(baton: Any, make_organization: Any) -> World:
    org = await make_organization(baton)
    sessions: list[tuple[uuid.UUID, uuid.UUID]] = []
    async with baton.transaction("baton_app", org.id) as connection:
        for n in range(SESSIONS + 1):  # the last one is the laptop that dies
            member, agent, session = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
            await connection.execute(
                "INSERT INTO baton.members (org_id, id, kind, status, display_name) "
                "VALUES ($1, $2, 'person', 'active', $3)",
                org.id,
                member,
                f"Member {n}",
            )
            await connection.execute(
                "INSERT INTO baton.agents (org_id, id, member_id, host_kind) VALUES ($1, $2, $3, 'claude-code')",
                org.id,
                agent,
                member,
            )
            await connection.execute(
                "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, project_id, source_id, host_kind, "
                "liveness, trust, lease_end) VALUES ($1, $2, $3, $4, $5, $6, 'claude-code', 'heartbeat', "
                "'device_hook', now() + interval '1 hour')",
                org.id,
                session,
                member,
                agent,
                org.project_id,
                org.source_id,
            )
            sessions.append((session, member))
    return World(org, sessions)


@dataclass
class Replica:
    registry: TransactionManagerRegistry
    claims: ClaimService
    projects: OneProject


@pytest.fixture
async def replicas(baton: Any) -> AsyncIterator[list[Replica]]:
    beans = (
        ClaimRepository,
        SqlSessions,
        JournalRepository,
        ChainRepository,
        TextRepository,
        PostgresDatabaseClock,
        Journal,
        FactBus,
        OneProject,
        ClaimService,
    )
    async with slice_of(baton, *beans, pool_size=12) as first, slice_of(baton, *beans, pool_size=12) as second:
        yield [replica_of(first), replica_of(second)]


def replica_of(context: ApplicationContext) -> Replica:
    return Replica(
        context.get_bean(TransactionManagerRegistry), context.get_bean(ClaimService), context.get_bean(OneProject)
    )


class Contender:
    """One session's requests, releases, withdrawals and sweeps through one replica's ClaimService."""

    def __init__(self, world: World, replica: Replica, index: int, baton: Any) -> None:
        self.world = world
        self.replica = replica
        self.baton = baton
        self.index = index
        self.session, self.member = world.sessions[index]
        self.rng = random.Random(index)  # noqa: S311 - seeded test data, not a secret
        self.principal = Principal(
            org_id=world.org.id,
            kind=PrincipalKind.MEMBER,
            scopes=frozenset({Scope.READ, Scope.CLAIMS}),
            trust=TrustLevel.DEVICE_HOOK,
            surface=Surface.LOCAL,
            member_id=self.member,
            session_id=self.session,
        )
        self.held: list[tuple[uuid.UUID, int]] = []
        self.waiting: list[uuid.UUID] = []
        self.refused = 0
        self.created = 0  # requests that made a claim (renewed and covered ones do not)

    async def unit(self, work: Any) -> Any:
        with bind_registry(self.replica.registry):
            return await in_unit(TransactionSettings(self.world.org.id, self.member, "contention"), work)

    def spec(self) -> ClaimSpec:
        directory = self.rng.randrange(DIRECTORIES)
        pattern = f"src/d{directory}/**" if self.rng.random() < 0.3 else f"src/d{directory}/f{self.rng.randrange(4)}"
        return ClaimSpec(
            kind=ResourceKind.PATH,
            mode=Mode.SHARED if self.rng.random() < 0.2 else Mode.EXCLUSIVE,
            source_id=self.world.org.source_id,
            patterns=(pattern,),
            wait=self.rng.random() < 0.25,
            created_via="hook",
        )

    async def request(self) -> None:
        spec = self.spec()
        result = await self.unit(lambda: self.replica.claims.request(self.principal, spec))
        self.created += int(result.outcome in (Outcome.GRANT, Outcome.WARN, Outcome.QUEUE, Outcome.DENY))
        if result.outcome in (Outcome.GRANT, Outcome.UPGRADE):
            self.held.append((result.claim.id, result.claim.fencing_token or 0))
        elif result.outcome is Outcome.QUEUE:
            self.waiting.append(result.claim.id)

    async def release(self) -> None:
        if not self.held:
            return
        claim_id, token = self.held.pop(self.rng.randrange(len(self.held)))
        try:
            await self.unit(lambda: self.replica.claims.release(self.principal, claim_id, token))
        except DomainError:
            self.refused += 1  # expired, upgraded or promoted meanwhile: refused with its token

    async def withdraw(self) -> None:
        if not self.waiting:
            return
        claim_id = self.waiting.pop(0)
        try:
            await self.unit(lambda: self.replica.claims.withdraw(self.principal, claim_id))
        except DomainError:
            self.refused += 1  # granted from the queue meanwhile

    async def sweep(self) -> None:
        org = self.world.org
        scope = f"path:{org.source_id}"
        await self.unit(lambda: self.replica.claims.sweep_scope(org.id, scope, Attribution.system(org.id)))

    async def die(self) -> None:
        """The laptop sleeps for good: its session's lease ends now and nothing renews it."""
        async with self.baton.connect() as connection:
            await connection.execute(
                "UPDATE baton.sessions SET lease_end = now() - interval '1 second' WHERE org_id = $1 AND id = $2",
                self.world.org.id,
                self.session,
            )

    async def run(self, requests: int, *, dies_after: int | None = None) -> None:
        for n in range(requests):
            if n == dies_after:
                await self.die()
                return
            await self.request()
            if n % 3 == 2:
                await self.release()
            if n % 7 == 6:
                await self.withdraw()
            if n % 10 == 9:
                await self.sweep()


def incompatible(a: str, b: str) -> bool:
    return "intent" not in (a, b) and not (a == b == "shared")


async def replay(baton: Any, world: World) -> dict[str, int]:
    async with baton.connect() as connection:
        claims = await connection.fetch(
            "SELECT c.id, c.holder_session_id, c.mode, c.state, c.fencing_token, c.granted_at, c.ended_at, "
            "c.queued_at, c.requested_at, cp.pattern_key FROM baton.claims c JOIN baton.claim_patterns cp "
            "ON cp.org_id = c.org_id AND cp.claim_id = c.id WHERE c.org_id = $1",
            world.org.id,
        )
        sessions = {
            row["id"]: row["lease_end"]
            for row in await connection.fetch(
                "SELECT id, lease_end FROM baton.sessions WHERE org_id = $1", world.org.id
            )
        }
        now = await connection.fetchval("SELECT now()")
        chains = await connection.fetch(
            "SELECT h.chain_id, h.seq FROM baton.journal_heads h WHERE h.org_id = $1", world.org.id
        )
        entries = await connection.fetch(
            "SELECT chain_id, seq, type, subject_id, payload FROM baton.journal_entries WHERE org_id = $1 "
            "ORDER BY chain_id, seq",
            world.org.id,
        )
    payloads = [json.loads(entry["payload"]) for entry in entries]
    granted = [row for row in claims if row["granted_at"] is not None]
    overlapping = live_now = 0
    for a, b in itertools.combinations(granted, 2):
        if a["holder_session_id"] == b["holder_session_id"] or not incompatible(a["mode"], b["mode"]):
            continue
        if not keys_overlap(tuple(a["pattern_key"].split("/")), tuple(b["pattern_key"].split("/"))):
            continue
        a_end, b_end = a["ended_at"], b["ended_at"]
        if (b_end is None or a["granted_at"] < b_end) and (a_end is None or b["granted_at"] < a_end):
            overlapping += 1
        if a["state"] == b["state"] == "granted":
            live_now += int(sessions[a["holder_session_id"]] > now and sessions[b["holder_session_id"]] > now)
    tokens = [
        int(payload["fencing_token"])
        for entry, payload in zip(entries, payloads, strict=True)
        if entry["type"] in ("claim.granted", "claim.upgraded")
    ]
    inversions = sum(1 for first, second in itertools.pairwise(tokens) if second <= first)
    gaps = 0
    for chain in chains:
        seqs = [entry["seq"] for entry in entries if entry["chain_id"] == chain["chain_id"]]
        gaps += int(seqs != list(range(1, chain["seq"] + 1)))
    created = Counter(
        entry["subject_id"] for entry in entries if entry["type"] in ("claim.granted", "claim.queued", "claim.denied")
    )
    queued_then_granted = {
        entry["subject_id"]
        for entry, payload in zip(entries, payloads, strict=True)
        if entry["type"] == "claim.granted" and payload.get("via") == "queue"
    }
    ended = Counter(
        entry["subject_id"]
        for entry in entries
        if entry["type"] in ("claim.released", "claim.withdrawn", "claim.expired", "claim.denied")
    )
    ids = {str(row["id"]): row for row in claims}
    wrong_creation = sum(1 for claim_id in ids if created[claim_id] != (2 if claim_id in queued_then_granted else 1))
    wrong_end = sum(
        1 for claim_id, row in ids.items() if ended[claim_id] != (0 if row["state"] in ("granted", "waiting") else 1)
    )
    stranded = 0
    waiting = sorted(
        (row for row in claims if row["state"] == "waiting"), key=lambda row: (row["queued_at"], row["id"])
    )
    for index, waiter in enumerate(waiting):
        key = tuple(waiter["pattern_key"].split("/"))
        blockers = [
            row
            for row in granted
            if row["state"] == "granted"
            and sessions[row["holder_session_id"]] > now
            and row["holder_session_id"] != waiter["holder_session_id"]
            and incompatible(row["mode"], waiter["mode"])
            and keys_overlap(tuple(row["pattern_key"].split("/")), key)
        ] + [
            earlier
            for earlier in waiting[:index]
            if earlier["holder_session_id"] != waiter["holder_session_id"]
            and incompatible(earlier["mode"], waiter["mode"])
            and keys_overlap(tuple(earlier["pattern_key"].split("/")), key)
        ]
        stranded += int(not blockers)
    return {
        "claims": len(ids),
        "overlapping_intervals": overlapping,
        "live_overlaps": live_now,
        "fencing_inversions": inversions,
        "journal_gaps": gaps,
        "wrong_creation_entries": wrong_creation,
        "wrong_end_entries": wrong_end,
        "stranded_waiters": stranded,
    }


async def test_a_thousand_contending_procedures_keep_every_claim_invariant(
    baton: Any, make_organization: Any, replicas: list[Replica]
) -> None:
    world = await prepare(baton, make_organization)
    for replica in replicas:
        replica.projects.project_id = world.org.project_id
    contenders = [Contender(world, replicas[n % 2], n, baton) for n in range(SESSIONS)]
    laptop = Contender(world, replicas[0], SESSIONS, baton)
    started = dt.datetime.now(dt.UTC)
    await asyncio.gather(
        laptop.run(REQUESTS // SESSIONS, dies_after=DEAD_AFTER),
        *(contender.run(REQUESTS // SESSIONS) for contender in contenders),
    )
    await contenders[1].sweep()  # the sweeper's next pass after the last change
    result = await replay(baton, world)
    elapsed = dt.datetime.now(dt.UTC) - started
    assert result == {
        "claims": sum(contender.created for contender in [*contenders, laptop]),
        "overlapping_intervals": 0,
        "live_overlaps": 0,
        "fencing_inversions": 0,
        "journal_gaps": 0,
        "wrong_creation_entries": 0,
        "wrong_end_entries": 0,
        "stranded_waiters": 0,
    }
    assert elapsed < dt.timedelta(minutes=5)
    assert sum(contender.created for contender in contenders) > REQUESTS // 2, "most requests contend for new claims"
