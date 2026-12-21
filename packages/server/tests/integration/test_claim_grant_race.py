"""NFR-7 through the repositories: 1,000 contending claim requests and their releases from 20 sessions on two
"replicas" (two started pyfly contexts, each with its own connection pool) against one PostgreSQL, on overlapping
patterns of one repository.

Each request follows claims.md P1 through the coordination repository: ``ClaimRepository.open`` takes the scope lock
and reads the decision time after it, the locked scope reads the candidates of the request's patterns and inserts
the claim (granted with a token from the fencing sequence, or denied); the claim's own domain rules decide the
conflicts. Each command appends its journal entry through ``JournalRepository`` (``baton_journal_lock_head`` and
the chain guard) and a live event through ``LiveEventWriter`` under the live lock at commit. Afterwards the claims
are replayed: no two incompatible claims of different holders on overlapping patterns may ever have been granted at
the same time, tokens follow grant order, and the journal has no gap.

The control run takes no scope lock (the repository's lock is replaced) and must show the double grants the lock
exists to prevent.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import itertools
import random
import uuid
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass
from typing import Any

import pytest
from pyfly.context import ApplicationContext
from pyfly.data.transaction import TransactionManagerRegistry, bind_registry
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from baton_protocol.paths import keys_overlap, parse_pattern
from baton_server.coordination.adapters.persistence import claims as claim_persistence
from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.coordination.application.ports import ClaimScopes
from baton_server.coordination.domain.claims import (
    Claim,
    ClaimPattern,
    ClaimState,
    Holder,
    LeaseClass,
    Mode,
    ResourceKind,
)
from baton_server.journal.adapters.persistence import JournalRepository
from baton_server.journal.application.ports import JournalPort
from baton_server.journal.domain.entries import seal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.events import DomainEvent
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from baton_server.shared.persistence.live import LiveEvent, LiveEventRepository, LiveEventWriter
from baton_server.shared.persistence.locks import LockedScopes
from packages.server.tests.integration.units import in_unit, slice_of

SESSIONS = 20
REQUESTS = 1000
DIRECTORIES = 6
MAX_HOLD = dt.timedelta(hours=8)


@dataclass
class World:
    org: Any
    chain: uuid.UUID
    sessions: list[tuple[uuid.UUID, uuid.UUID]]  # (session, member)


async def prepare(baton: Any, make_organization: Any) -> World:
    org = await make_organization(baton)
    chain = uuid.uuid4()
    sessions: list[tuple[uuid.UUID, uuid.UUID]] = []
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.journal_chains (org_id, id, kind, project_id) VALUES ($1, $2, 'project', $3)",
            org.id,
            chain,
            org.project_id,
        )
        for n in range(SESSIONS):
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
    return World(org, chain, sessions)


@dataclass
class Replica:
    """One started context: its transaction registry and the beans a command uses."""

    registry: TransactionManagerRegistry
    claims: ClaimScopes
    journal: JournalPort
    live: LiveEventWriter
    clock: PostgresDatabaseClock


@pytest.fixture
async def replicas(baton: Any) -> AsyncIterator[list[Replica]]:
    beans = (ClaimRepository, JournalRepository, LiveEventRepository, LiveEventWriter, PostgresDatabaseClock)
    async with slice_of(baton, *beans, pool_size=12) as first, slice_of(baton, *beans, pool_size=12) as second:
        yield [replica_of(first), replica_of(second)]


def replica_of(context: ApplicationContext) -> Replica:
    return Replica(
        registry=context.get_bean(TransactionManagerRegistry),
        claims=context.get_bean(ClaimScopes),
        journal=context.get_bean(JournalPort),
        live=context.get_bean(LiveEventWriter),
        clock=context.get_bean(PostgresDatabaseClock),
    )


class Contender:
    """P1 and P3 for one session, through the repositories of one replica."""

    def __init__(self, world: World, replica: Replica, index: int) -> None:
        self.world = world
        self.replica = replica
        self.session, self.member = world.sessions[index]
        self.rng = random.Random(index)  # noqa: S311 - seeded test data, not a secret
        self.scope = f"path:{world.org.source_id}"

    def settings(self) -> TransactionSettings:
        return TransactionSettings(self.world.org.id, self.member, "race")

    async def journal(self, kind: str, claim: Claim, payload: dict[str, Any]) -> None:
        org = self.world.org
        head = await self.replica.journal.lock_head(org.id, self.world.chain)
        entry = seal(
            head=head,
            org_id=org.id,
            entry_id=uuid.uuid4(),
            event=DomainEvent(kind, "claim", claim.id, payload),
            recorded_at=await self.replica.clock.now(),
            project_id=org.project_id,
            attribution=Attribution(org.id, TrustLevel.DEVICE_HOOK, member_id=self.member, session_id=self.session),
            text_ids=[],
        )
        await self.replica.journal.append([entry])

    def requested(self, decided_at: dt.datetime) -> Claim:
        directory = self.rng.randrange(DIRECTORIES)
        written = f"src/d{directory}/**" if self.rng.random() < 0.3 else f"src/d{directory}/f{self.rng.randrange(4)}"
        mode = Mode.SHARED if self.rng.random() < 0.2 else Mode.EXCLUSIVE
        org = self.world.org
        return Claim(
            org_id=org.id,
            id=uuid.uuid4(),
            kind=ResourceKind.PATH,
            scope=self.scope,
            lease_class=LeaseClass.SESSION,
            holder=Holder(session_id=self.session, member_id=self.member),
            mode=mode,
            state=ClaimState.WAITING,
            requested_at=decided_at,
            project_id=org.project_id,
            source_id=org.source_id,
            patterns=(ClaimPattern(parse_pattern(written)),),
            created_via="hook",
        )

    async def request(self) -> None:
        async def grant() -> None:
            org = self.world.org
            scope = (await self.replica.claims.open(org.id, [self.scope]))[self.scope]
            claim = self.requested(scope.decided_at)
            conflicts = [
                other.id
                for other in await scope.candidates(claim)
                if other.live(scope.decided_at) and claim.conflicts_with(other)
            ]
            if conflicts:
                claim.deny(now=scope.decided_at, reason="conflict", conflicts=conflicts)
            else:
                token = await scope.next_fencing_token()
                claim.grant(token=token, now=scope.decided_at, max_hold=MAX_HOLD, lock_time=None, via="request")
            await scope.insert(claim)
            kind = "claim.granted" if claim.state is ClaimState.GRANTED else "claim.denied"
            await self.journal(kind, claim, {"mode": claim.mode.value, "pattern": claim.patterns[0].text})
            await self.replica.live.append(
                LiveEvent(org.id, org.project_id, f"project:{org.project_id}", kind, {"claim": str(claim.id)})
            )

        with bind_registry(self.replica.registry):
            await in_unit(self.settings(), grant)

    async def release(self) -> None:
        async def end() -> None:
            org = self.world.org
            scope = (await self.replica.claims.open(org.id, [self.scope]))[self.scope]
            held = sorted(
                (
                    claim
                    for claim in await scope.candidates()
                    if claim.holder.session_id == self.session and claim.state is ClaimState.GRANTED
                ),
                key=lambda claim: claim.id,
            )
            if not held:
                return
            claim = held[0]
            claim.end(now=scope.decided_at, state=ClaimState.RELEASED, reason="released")
            await scope.update(claim)
            await self.journal("claim.released", claim, {})

        with bind_registry(self.replica.registry):
            await in_unit(self.settings(), end)

    async def run(self, requests: int) -> None:
        for n in range(requests):
            await self.request()
            if n % 3 == 2:
                await self.release()


def incompatible(a: str, b: str) -> bool:
    return "intent" not in (a, b) and not (a == b == "shared")


async def replay(baton: Any, world: World) -> dict[str, int]:
    """Count, over the whole run, incompatible overlapping grants of different holders that were live together."""
    async with baton.connect() as connection:
        claims = await connection.fetch(
            "SELECT c.id, c.holder_session_id, c.mode, c.state, c.fencing_token, c.granted_at, c.ended_at, "
            "cp.pattern_key FROM baton.claims c JOIN baton.claim_patterns cp ON cp.org_id = c.org_id "
            "AND cp.claim_id = c.id WHERE c.org_id = $1 AND c.granted_at IS NOT NULL",
            world.org.id,
        )
        head = await connection.fetchrow(
            "SELECT seq FROM baton.journal_heads WHERE org_id = $1 AND chain_id = $2", world.org.id, world.chain
        )
        entries = await connection.fetch(
            "SELECT seq FROM baton.journal_entries WHERE org_id = $1 AND chain_id = $2 ORDER BY seq",
            world.org.id,
            world.chain,
        )
        total = await connection.fetchval("SELECT count(*) FROM baton.claims WHERE org_id = $1", world.org.id)
    live_now = overlapping_intervals = inversions = 0
    for a, b in itertools.combinations(claims, 2):
        if a["holder_session_id"] == b["holder_session_id"] or not incompatible(a["mode"], b["mode"]):
            continue
        if not keys_overlap(tuple(a["pattern_key"].split("/")), tuple(b["pattern_key"].split("/"))):
            continue
        if a["state"] == b["state"] == "granted":
            live_now += 1
        a_end, b_end = a["ended_at"], b["ended_at"]
        if (b_end is None or a["granted_at"] < b_end) and (a_end is None or b["granted_at"] < a_end):
            overlapping_intervals += 1
        first, second = (a, b) if a["granted_at"] < b["granted_at"] else (b, a)
        if first["fencing_token"] > second["fencing_token"]:
            inversions += 1
    return {
        "requests": int(total),
        "live_now": live_now,
        "overlapping_intervals": overlapping_intervals,
        "fencing_inversions": inversions,
        "journal_gap": int(head["seq"])
        - len(entries)
        + (0 if [e["seq"] for e in entries] == list(range(1, len(entries) + 1)) else 1),
    }


async def race(baton: Any, make_organization: Any, replicas: list[Replica]) -> dict[str, int]:
    world = await prepare(baton, make_organization)
    contenders = [Contender(world, replicas[n % 2], n) for n in range(SESSIONS)]
    await asyncio.gather(*(contender.run(REQUESTS // SESSIONS) for contender in contenders))
    return await replay(baton, world)


async def test_a_thousand_contending_requests_never_grant_overlapping_claims_twice(
    baton: Any, make_organization: Any, replicas: list[Replica]
) -> None:
    result = await race(baton, make_organization, replicas)
    assert result == {
        "requests": REQUESTS,
        "live_now": 0,
        "overlapping_intervals": 0,
        "fencing_inversions": 0,
        "journal_gap": 0,
    }


async def unlocked_scopes(session: AsyncSession, org_id: uuid.UUID, scopes: Iterable[str]) -> LockedScopes:
    """The control: the scope keys and decision time of a grant, without the advisory lock."""
    keys = {
        row[0]: int(row[1])
        for row in await session.execute(
            text(
                "SELECT s, hashtextextended('baton:claim-scope:' || CAST(:org AS text) || ':' || s, 0) "
                "FROM unnest(CAST(:scopes AS text[])) AS s"
            ),
            {"org": str(org_id), "scopes": sorted(set(scopes))},
        )
    }
    decided_at = (await session.execute(text("SELECT clock_timestamp()"))).scalar_one()
    return LockedScopes(keys=keys, decided_at=decided_at)


async def test_without_the_scope_lock_the_replay_finds_double_grants(
    baton: Any, make_organization: Any, replicas: list[Replica], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(claim_persistence, "lock_scopes", unlocked_scopes)
    result = await race(baton, make_organization, replicas)
    assert result["requests"] == REQUESTS
    assert result["overlapping_intervals"] > 0
