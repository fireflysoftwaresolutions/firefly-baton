# ruff: noqa: E501
# SQL statements, one per line.
"""NFR-7 at the persistence layer: 1,000 contending claim requests and their releases from 20 sessions on two
"replicas" (two connection pools) against one PostgreSQL, on overlapping patterns of one repository.

Each request follows claims.md P1 on the real schema and the real persistence primitives: the unit of work, the
scope lock (taken first, decision time read after it), the candidate query of P1 on ``claim_patterns``, the fencing
sequence, a journal append through ``baton_journal_lock_head`` and the chain guard, and a live event under the live
lock at commit. The overlap test is ``baton_protocol.paths``. Afterwards the claims are replayed: no two incompatible
claims of different holders on overlapping patterns may ever have been granted at the same time, tokens follow
grant order, and the journal has no gap.

The control run takes no scope lock and must show the double grants the check exists to catch.
"""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import json
import random
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import pytest
from pyfly.core.config import Config
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.data.relational.sqlalchemy.transaction_manager import SqlAlchemyTransactionManager
from pyfly.data.transaction import TransactionTemplate
from sqlalchemy import text

from baton_protocol.paths import ancestor_keys, keys_overlap, parse_pattern
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.live import LiveEvent, LiveEventWriter
from baton_server.shared.persistence.locks import ScopeLocks
from baton_server.shared.persistence.session import ambient_session
from baton_server.shared.persistence.settings import TransactionSettingsCustomizer
from baton_server.shared.persistence.unit_of_work import PostgresUnitOfWork

SESSIONS = 20
REQUESTS = 1000
DIRECTORIES = 6

CANDIDATES = text(
    """
    SELECT c.id, c.holder_session_id, c.mode, cp.pattern_key
      FROM baton.claim_patterns cp
      JOIN baton.claims c ON c.org_id = cp.org_id AND c.id = cp.claim_id
      LEFT JOIN baton.sessions s ON s.org_id = c.org_id AND s.id = c.holder_session_id
     WHERE cp.org_id = :org AND cp.source_id = :source AND cp.live AND c.state = 'granted'
       AND least(s.lease_end, c.hold_until) > CAST(:decided_at AS timestamptz)
       AND (cp.prefix_key = ANY (CAST(:ancestors AS text[]))
            OR (cp.prefix_key >= :prefix || '/' AND cp.prefix_key < :prefix || '0'))
    """
)
INSERT_CLAIM = text(
    """
    INSERT INTO baton.claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id,
                              holder_member_id, mode, state, source_id, created_via, fencing_token, granted_at,
                              hold_until, ended_at, ended_reason)
    VALUES (CAST(:org AS uuid), :id, 'path', :scope, hashtextextended('baton:claim-scope:' || CAST(CAST(:org AS uuid) AS text) || ':' || :scope, 0),
            :project, 'session', :session, :member, :mode, :state, :source, 'hook',
            CASE WHEN CAST(:granted AS boolean) THEN nextval('baton.fencing_token_seq') END,
            CASE WHEN CAST(:granted AS boolean) THEN CAST(:decided_at AS timestamptz) END,
            CASE WHEN CAST(:granted AS boolean) THEN CAST(:decided_at AS timestamptz) + interval '8 hours' END,
            CASE WHEN CAST(:granted AS boolean) THEN NULL ELSE CAST(:decided_at AS timestamptz) END,
            CASE WHEN CAST(:granted AS boolean) THEN NULL ELSE 'denied' END)
    """
)
INSERT_PATTERN = text(
    "INSERT INTO baton.claim_patterns (org_id, claim_id, ord, source_id, pattern, pattern_key, prefix_key, is_literal) "
    "VALUES (:org, :claim, 0, :source, :pattern, :pattern_key, :prefix_key, :literal)"
)
LOCK_HEAD = text("SELECT seq, hash FROM baton.baton_journal_lock_head(:chain)")
APPEND = text(
    "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, "
    "project_id, trust, session_id, payload, prev_hash, hash) VALUES (:org, :chain, :seq, now(), :id, :type, 'claim', "
    ":subject, :project, 'device_hook', :session, CAST(:payload AS jsonb), :prev, :hash)"
)


class NoScopeLock(ScopeLocks):
    """The control: a grant that skips the scope lock (the check of P1 can then race)."""

    async def lock(self, org_id: uuid.UUID, scopes: Any) -> Any:
        decided_at = (await ambient_session().execute(text("SELECT clock_timestamp()"))).scalar_one()
        return type("Locked", (), {"keys": {}, "decided_at": decided_at})()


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
                "INSERT INTO baton.members (org_id, id, kind, status, display_name) VALUES ($1, $2, 'person', 'active', $3)",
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
                "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, project_id, source_id, host_kind, liveness, "
                "trust, lease_end) VALUES ($1, $2, $3, $4, $5, $6, 'claude-code', 'heartbeat', 'device_hook', "
                "now() + interval '1 hour')",
                org.id,
                session,
                member,
                agent,
                org.project_id,
                org.source_id,
            )
            sessions.append((session, member))
    return World(org, chain, sessions)


def incompatible(a: str, b: str) -> bool:
    return "intent" not in (a, b) and not (a == b == "shared")


class Contender:
    """P1 and P3 for one session, on the real schema."""

    def __init__(self, world: World, unit_of_work: PostgresUnitOfWork, locks: ScopeLocks, index: int) -> None:
        self.world = world
        self.unit_of_work = unit_of_work
        self.locks = locks
        self.session, self.member = world.sessions[index]
        self.rng = random.Random(index)  # noqa: S311 - seeded test data, not a secret
        self.live = LiveEventWriter(unit_of_work)
        self.scope = f"path:{world.org.source_id}"

    async def journal(self, kind: str, claim: uuid.UUID, payload: dict[str, Any]) -> None:
        session = ambient_session()
        head = (await session.execute(LOCK_HEAD, {"chain": self.world.chain})).one()
        body = json.dumps(payload, sort_keys=True)
        entry_hash = hashlib.sha256(bytes(head.hash) + body.encode()).digest()
        await session.execute(
            APPEND,
            {
                "org": self.world.org.id,
                "chain": self.world.chain,
                "seq": head.seq + 1,
                "id": uuid.uuid4(),
                "type": kind,
                "subject": str(claim),
                "project": self.world.org.project_id,
                "session": self.session,
                "payload": body,
                "prev": bytes(head.hash),
                "hash": entry_hash,
            },
        )

    async def request(self) -> None:
        directory = self.rng.randrange(DIRECTORIES)
        written = f"src/d{directory}/**" if self.rng.random() < 0.3 else f"src/d{directory}/f{self.rng.randrange(4)}"
        mode = "shared" if self.rng.random() < 0.2 else "exclusive"
        pattern = parse_pattern(written)

        async def grant() -> None:
            org = self.world.org
            session = ambient_session()
            locked = await self.locks.lock(org.id, [self.scope])
            decided_at = locked.decided_at
            candidates = (
                await session.execute(
                    CANDIDATES,
                    {
                        "org": org.id,
                        "source": org.source_id,
                        "decided_at": decided_at,
                        "ancestors": list(ancestor_keys(tuple(pattern.prefix_key.split("/")))),
                        "prefix": pattern.prefix_key,
                    },
                )
            ).all()
            conflicts = [
                row
                for row in candidates
                if row.holder_session_id != self.session
                and incompatible(row.mode, mode)
                and keys_overlap(tuple(row.pattern_key.split("/")), pattern.key)
            ]
            claim = uuid.uuid4()
            granted = not conflicts
            await session.execute(
                INSERT_CLAIM,
                {
                    "org": org.id,
                    "id": claim,
                    "scope": self.scope,
                    "project": org.project_id,
                    "session": self.session,
                    "member": self.member,
                    "mode": mode,
                    "state": "granted" if granted else "denied",
                    "source": org.source_id,
                    "granted": granted,
                    "decided_at": decided_at,
                },
            )
            await session.execute(
                INSERT_PATTERN,
                {
                    "org": org.id,
                    "claim": claim,
                    "source": org.source_id,
                    "pattern": pattern.pattern,
                    "pattern_key": pattern.pattern_key,
                    "prefix_key": pattern.prefix_key,
                    "literal": pattern.is_literal,
                },
            )
            await self.journal(
                "claim.granted" if granted else "claim.denied", claim, {"mode": mode, "pattern": written}
            )
            await self.live.append(
                LiveEvent(
                    org.id,
                    org.project_id,
                    f"project:{org.project_id}",
                    "claim.granted" if granted else "claim.denied",
                    {"claim": str(claim)},
                )
            )

        await self.unit_of_work.run(TransactionSettings(self.world.org.id, self.member, "race"), grant)

    async def release(self) -> None:
        async def end() -> None:
            org = self.world.org
            session = ambient_session()
            locked = await self.locks.lock(org.id, [self.scope])
            claim = (
                await session.execute(
                    text(
                        "SELECT id FROM baton.claims WHERE org_id = :org AND holder_session_id = :session "
                        "AND state = 'granted' ORDER BY id LIMIT 1 FOR UPDATE"
                    ),
                    {"org": org.id, "session": self.session},
                )
            ).scalar_one_or_none()
            if claim is None:
                return
            await session.execute(
                text(
                    "UPDATE baton.claims SET state = 'released', ended_at = :t, ended_reason = 'released', "
                    "version = version + 1 WHERE org_id = :org AND id = :id AND state = 'granted'"
                ),
                {"t": locked.decided_at, "org": org.id, "id": claim},
            )
            await self.journal("claim.released", claim, {})

        await self.unit_of_work.run(TransactionSettings(self.world.org.id, self.member, "race"), end)

    async def run(self, requests: int) -> None:
        for n in range(requests):
            await self.request()
            if n % 3 == 2:
                await self.release()


async def replay(baton: Any, world: World) -> dict[str, int]:
    """Count, over the whole run, incompatible overlapping grants of different holders that were live together."""
    async with baton.connect() as connection:
        claims = await connection.fetch(
            "SELECT c.id, c.holder_session_id, c.mode, c.state, c.fencing_token, c.granted_at, c.ended_at, cp.pattern_key "
            "FROM baton.claims c JOIN baton.claim_patterns cp ON cp.org_id = c.org_id AND cp.claim_id = c.id "
            "WHERE c.org_id = $1 AND c.granted_at IS NOT NULL",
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


@pytest.fixture
async def replicas(baton: Any) -> AsyncIterator[list[PostgresUnitOfWork]]:
    registries = []
    units = []
    for _ in range(2):
        config = Config(
            {"pyfly": {"data": {"relational": {"url": baton.url("baton_app", driver="asyncpg"), "pool": {"size": 12}}}}}
        )
        registry = DataSourceRegistry(config)
        registry.add_customizer(TransactionSettingsCustomizer())
        registries.append(registry)
        units.append(PostgresUnitOfWork(TransactionTemplate(SqlAlchemyTransactionManager(registry.primary))))
    yield units
    for registry in registries:
        await registry.close()


async def race(
    baton: Any, make_organization: Any, replicas: list[PostgresUnitOfWork], locks: ScopeLocks
) -> dict[str, int]:
    world = await prepare(baton, make_organization)
    contenders = [Contender(world, replicas[n % 2], locks, n) for n in range(SESSIONS)]
    await asyncio.gather(*(contender.run(REQUESTS // SESSIONS) for contender in contenders))
    return await replay(baton, world)


async def test_a_thousand_contending_requests_never_grant_overlapping_claims_twice(
    baton: Any, make_organization: Any, replicas: list[PostgresUnitOfWork]
) -> None:
    result = await race(baton, make_organization, replicas, ScopeLocks())
    assert result == {
        "requests": REQUESTS,
        "live_now": 0,
        "overlapping_intervals": 0,
        "fencing_inversions": 0,
        "journal_gap": 0,
    }


async def test_without_the_scope_lock_the_replay_finds_double_grants(
    baton: Any, make_organization: Any, replicas: list[PostgresUnitOfWork]
) -> None:
    result = await race(baton, make_organization, replicas, NoScopeLock())
    assert result["requests"] == REQUESTS
    assert result["overlapping_intervals"] > 0
