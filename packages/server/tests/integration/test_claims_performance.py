"""The claim paths' performance budgets (ADR 0038, overview.md "Performance budgets") against the whole server (the
test profile, with its scheduler) on PostgreSQL 17, on a data set built here at the scale of one busy source of the
NFR-6 load: 300 live sessions of 20 people hold 21,000 live claims in it, 1,000 of them on the files the checks ask
about, and 40 requests for the whole source wait behind them; a second source holds 2,000 claims for the claim, renew
and release cycles, so that no waiting request blocks them. 600,000 ended claims of the same people, the last 28 days
before their cleanup, sit beside them, as at NFR-6, so a read of a member's claims in every state that no index
serves (the board's ``first_time``) shows in the board's time.

Every time is the client's, over loopback, as the performance analysis measured it. The budgets:

- a check of 1,000 paths, p95 under 1 s; of 10,000 paths, under 3 s;
- the briefing, p95 under 150 ms, with the count of the others' claims exact;
- claim, renew and release, p95 under 100 ms each;
- the MCP board, who and status answers, p95 under 400 ms and structured content within 64 KiB.

Times depend on the host, so the module runs only with ``BATON_PERF=1`` (as the NFR-6 plans run with
``BATON_NFR6=1``), on a quiet machine; the unit suite guards the work each path does in every run
(``tests/unit/coordination/test_check_and_view_work.py``, ``test_claim_locked_reads.py``). Set ``BATON_PERF_RESULTS``
to a file to keep the measurements as JSON, and ``BATON_PERF_CYCLES`` for more claim cycles.
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from collections.abc import AsyncIterator, Awaitable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio

from baton_protocol.ids import encode
from baton_protocol.paths import parse_pattern
from baton_server.identity.application.ports import TokenStore
from baton_server.identity.domain.tokens import TokenKind, generate_token, new_token
from baton_server.registry.application.api import RegistryApi
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.ids import uuid7
from packages.server.tests.integration.conftest import Organization, create_organization
from packages.server.tests.mcp.conftest import AGENT_SCOPES, Running, application, port  # noqa: F401 - fixtures
from packages.server.tests.mcp.support import connected

pytestmark = [
    pytest.mark.asyncio(loop_scope="module"),
    pytest.mark.skipif(os.environ.get("BATON_PERF") != "1", reason="measures time budgets: set BATON_PERF=1"),
]

SESSIONS = 300
MEMBERS = 20
SPREAD = 20_000
"""Claims elsewhere in the source: ``data/table-<n>/**``, none a candidate of the checked files."""
HELD = 1_000
"""Claims on the checked files: ``chapters/<nnnn>.md``, each in the way of one checked path."""
ROOT_WAITERS = 40
OTHER_SOURCE = 2_000
ENDED = 600_000
"""Ended claims of the writers' sessions, one every 4 seconds over the 28 days before the cleanup."""
ENDED_BATCH = 25_000
STRUCTURED_LIMIT = 64 * 1024
RESULTS = os.environ.get("BATON_PERF_RESULTS")
CYCLES = int(os.environ.get("BATON_PERF_CYCLES", "60"))


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    rank = (len(ordered) - 1) * share
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def record(name: str, values: list[float], **extra: Any) -> float:
    """The p95 of ``values`` (ms), printed and kept in ``BATON_PERF_RESULTS`` when it names a file."""
    p95 = percentile(values, 0.95)
    row = {
        "n": len(values),
        "p50": round(percentile(values, 0.5), 1),
        "p95": round(p95, 1),
        "max": round(max(values), 1),
    }
    row.update(extra)
    sys.stdout.write(f"{name}: {json.dumps(row)}\n")
    if RESULTS:
        path = Path(RESULTS)
        kept = json.loads(path.read_text()) if path.exists() else {}
        kept[name] = row
        path.write_text(json.dumps(kept, indent=1))
    return p95


@dataclass(frozen=True)
class World:
    org: Organization
    url: str
    device_token: str
    source: str
    project: str
    other_source: str
    other_project_id: uuid.UUID
    caller: str
    caller_token: str
    cyclers: tuple[tuple[str, str], ...]
    """Sessions in the second source and their tokens, taking turns so no session's rate limit is reached."""


async def _bulk_claims(
    connection: Any, org: Organization, rows: list[tuple[Any, ...]], holder: dict[uuid.UUID, uuid.UUID]
) -> None:
    """``rows`` of (session, source, project, pattern, state, age in ms) as path claims of the sessions' members
    (``holder``), with their patterns."""
    ids = [uuid.uuid4() for _ in rows]
    parsed = [parse_pattern(row[3]) for row in rows]
    await connection.execute(
        "INSERT INTO claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id, "
        "holder_member_id, mode, state, source_id, created_via, fencing_token, requested_at, granted_at, hold_until, "
        "queued_at, wait_until) "
        "SELECT $1::uuid, c.id, 'path', 'path:' || c.source::text, "
        "hashtextextended('baton:claim-scope:' || $1::uuid::text || ':path:' || c.source::text, 0), c.project, "
        "'session', c.session, c.member, 'exclusive', c.state, c.source, 'api', "
        "CASE WHEN c.state = 'granted' THEN nextval('baton.fencing_token_seq') END, "
        "now() - c.age * interval '1 millisecond', CASE WHEN c.state = 'granted' THEN now() END, "
        "CASE WHEN c.state = 'granted' THEN now() + interval '8 hours' END, "
        "CASE WHEN c.state = 'waiting' THEN now() - c.age * interval '1 millisecond' END, "
        "CASE WHEN c.state = 'waiting' THEN now() + interval '3 hours' END "
        "FROM unnest($2::uuid[], $3::uuid[], $4::uuid[], $5::uuid[], $6::uuid[], $7::text[], $8::int[]) "
        "AS c (id, session, member, source, project, state, age)",
        org.id,
        ids,
        [row[0] for row in rows],
        [holder[row[0]] for row in rows],
        [row[1] for row in rows],
        [row[2] for row in rows],
        [row[4] for row in rows],
        [row[5] for row in rows],
    )
    await connection.execute(
        "INSERT INTO claim_patterns (org_id, claim_id, ord, source_id, pattern, pattern_key, prefix_key, is_literal) "
        "SELECT $1, p.id, 0, p.source, p.pattern, p.pattern_key, p.prefix_key, p.literal "
        "FROM unnest($2::uuid[], $3::uuid[], $4::text[], $5::text[], $6::text[], $7::bool[]) "
        "AS p (id, source, pattern, pattern_key, prefix_key, literal)",
        org.id,
        ids,
        [row[1] for row in rows],
        [pattern.pattern for pattern in parsed],
        [pattern.pattern_key for pattern in parsed],
        [pattern.prefix_key for pattern in parsed],
        [pattern.is_literal for pattern in parsed],
    )


async def _ended_claims(baton: Any, org: Organization, sessions: list[uuid.UUID], members: list[uuid.UUID]) -> None:
    """``ENDED`` path claims that expired with their sessions, spread over the sessions and their members, built in
    SQL, a batch per transaction so each ends within the role's statement and transaction timeouts; ended claims
    keep no patterns."""
    for start in range(0, ENDED, ENDED_BATCH):
        async with baton.transaction("baton_app", org.id) as connection:
            await _ended_batch(connection, org, sessions, members, start, min(ENDED_BATCH, ENDED - start))


async def _ended_batch(
    connection: Any, org: Organization, sessions: list[uuid.UUID], members: list[uuid.UUID], start: int, count: int
) -> None:
    await connection.execute(
        "INSERT INTO claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id, "
        "holder_member_id, mode, state, source_id, created_via, requested_at, ended_at, ended_reason) "
        "SELECT $1::uuid, gen_random_uuid(), 'path', 'path:' || $2::uuid::text, "
        "hashtextextended('baton:claim-scope:' || $1::uuid::text || ':path:' || $2::uuid::text, 0), $3::uuid, "
        "'session', ($4::uuid[])[1 + g % $6::int], ($5::uuid[])[1 + g % $6::int], 'exclusive', 'expired', $2::uuid, "
        "'api', now() - interval '1 hour' - g * interval '4 seconds', "
        "now() - interval '30 minutes' - g * interval '4 seconds', 'session_end' "
        "FROM generate_series($7::int, $7::int + $8::int - 1) AS g",
        org.id,
        org.source_id,
        org.project_id,
        sessions,
        members,
        len(sessions),
        start,
        count,
    )


async def _build(baton: Any, org: Organization, other_source: uuid.UUID, other_project: uuid.UUID) -> None:
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO sources (org_id, id, kind, normalized_url, display_url) VALUES ($1, $2, 'git', $3, $3)",
            org.id,
            other_source,
            f"github.com/{org.slug}/notes",
        )
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Notes', $4)",
            org.id,
            other_project,
            f"{org.slug}/notes",
            org.team_id,
        )
        for project, source in ((org.project_id, org.source_id), (other_project, other_source)):
            await connection.execute(
                "INSERT INTO source_bindings (org_id, id, project_id, source_id, path_prefix, prefix_range) "
                "VALUES ($1, $2, $3, $4, '', '(,)')",
                org.id,
                uuid.uuid4(),
                project,
                source,
            )
        members = [uuid.uuid4() for _ in range(MEMBERS)]
        agents = [uuid.uuid4() for _ in range(MEMBERS)]
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name, email) "
            "SELECT $1, m.id, 'person', 'active', 'member', 'Writer ' || m.n, 'writer-' || m.n || '@' || $2 || '.test' "
            "FROM unnest($3::uuid[]) WITH ORDINALITY AS m (id, n)",
            org.id,
            org.slug,
            members,
        )
        await connection.execute(
            "INSERT INTO team_members (org_id, team_id, member_id, role) SELECT $1, $2, m.id, 'member' "
            "FROM unnest($3::uuid[]) AS m (id)",
            org.id,
            org.team_id,
            members,
        )
        await connection.execute(
            "INSERT INTO agents (org_id, id, member_id, host_kind) SELECT $1, a.id, a.member, 'claude-code' "
            "FROM unnest($2::uuid[], $3::uuid[]) AS a (id, member)",
            org.id,
            agents,
            members,
        )
        sessions = [uuid.uuid4() for _ in range(SESSIONS)]
        await connection.execute(
            "INSERT INTO sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id, source_id, "
            "project_id, branch, state) SELECT $1, s.id, s.agent, 'claude-code', 'calls', 'device_hook', "
            "now() + interval '3 hours', s.member, $2, $3, 'main', 'active' "
            "FROM unnest($4::uuid[], $5::uuid[], $6::uuid[]) AS s (id, agent, member)",
            org.id,
            org.source_id,
            org.project_id,
            sessions,
            [agents[index % MEMBERS] for index in range(SESSIONS)],
            [members[index % MEMBERS] for index in range(SESSIONS)],
        )
        holder = {session: members[index % MEMBERS] for index, session in enumerate(sessions)}
        here = (org.source_id, org.project_id)
        rows: list[tuple[Any, ...]] = [
            (sessions[index % SESSIONS], *here, f"data/table-{index}/**", "granted", index) for index in range(SPREAD)
        ]
        rows += [
            (sessions[(index * 7) % SESSIONS], *here, f"chapters/{index:04}.md", "granted", index)
            for index in range(HELD)
        ]
        rows += [(sessions[index], *here, "**", "waiting", index) for index in range(ROOT_WAITERS)]
        rows += [
            (sessions[index % SESSIONS], other_source, other_project, f"notes/table-{index}/**", "granted", index)
            for index in range(OTHER_SOURCE)
        ]
        await _bulk_claims(connection, org, rows, holder)
    await _ended_claims(baton, org, sessions, [holder[session] for session in sessions])
    async with baton.connect() as superuser:
        await superuser.execute("ANALYZE baton.claims, baton.claim_patterns, baton.sessions")


async def _device_token(running: Running, org: Organization) -> str:
    secret = generate_token(TokenKind.DEVICE)
    store = running.bean(TokenStore)
    clock = running.bean(DatabaseClock)

    async def add() -> None:
        now = await clock.now()
        token = new_token(
            org_id=org.id,
            token_id=uuid7(),
            secret=secret,
            scopes=AGENT_SCOPES,
            now=now,
            subject_member_id=org.member_id,
            device_id=org.device_id,
        )
        await store.add(token)

    await running.in_unit(org.id, org.member_id, add)
    return secret.plaintext


async def _start(client: httpx.AsyncClient, remote: str) -> tuple[str, str]:
    """A session started as the CLI starts one (``POST /v1/sessions``), timed; its id and its session token."""
    body = {
        "host_kind": "claude-code",
        "host_session_id": uuid.uuid4().hex,
        "hooks": "active",
        "repo": {"remote": remote, "branch": "main"},
    }
    answer = await client.post("/v1/sessions", json=body, headers={"Idempotency-Key": str(uuid.uuid4())})
    assert answer.status_code == 201, answer.text
    started = answer.json()
    return str(started["session"]["id"]), str(started["session_token"]["token"])


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def world(baton: Any, application: Running) -> AsyncIterator[World]:  # noqa: F811 - the MCP suite's fixture
    org = await create_organization(baton)
    registry = application.bean(RegistryApi)
    await application.in_unit(org.id, None, lambda: registry.load_built_ins(org.id))
    other_source, other_project = uuid.uuid4(), uuid.uuid4()
    await _build(baton, org, other_source, other_project)
    token = await _device_token(application, org)
    async with httpx.AsyncClient(
        base_url=application.url, headers={"Authorization": f"Bearer {token}"}, timeout=120
    ) as client:
        caller, caller_token = await _start(client, f"https://github.com/{org.slug}/repo.git")
        cyclers = tuple([await _start(client, f"https://github.com/{org.slug}/notes.git") for _ in range(6)])
    yield World(
        org=org,
        url=application.url,
        device_token=token,
        source=encode("src", org.source_id),
        project=encode("prj", org.project_id),
        other_source=encode("src", other_source),
        other_project_id=other_project,
        caller=caller,
        caller_token=caller_token,
        cyclers=cyclers,
    )


async def timed(call: Awaitable[httpx.Response]) -> tuple[float, httpx.Response]:
    started = time.perf_counter()
    answer = await call
    return (time.perf_counter() - started) * 1000, answer


def client_of(world: World, token: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=world.url, headers={"Authorization": f"Bearer {token}"}, timeout=120)


async def _checks(world: World, paths: list[str], runs: int, warm: int) -> tuple[list[float], httpx.Response]:
    body = {"source": world.source, "branch": "main", "mode": "exclusive", "paths": paths, "session": world.caller}
    times: list[float] = []
    async with client_of(world, world.caller_token) as client:
        answer = None
        for run in range(warm + runs):
            took, answer = await timed(client.post("/v1/checks", json=body))
            assert answer.status_code == 200, answer.text[:500]
            if run >= warm:
                times.append(took)
    assert answer is not None
    return times, answer


def _check_paths(held: int, free: int) -> list[str]:
    return [f"chapters/{index:04}.md" for index in range(held)] + [f"drafts/new-{index}.md" for index in range(free)]


async def test_a_check_of_1000_paths_answers_within_a_second(world: World) -> None:
    times, answer = await _checks(world, _check_paths(300, 700), runs=10, warm=2)
    results = answer.json()["results"]
    assert sum(1 for result in results if result["status"] == "conflict") == 300
    assert record("check 1,000 paths", times, bytes=len(answer.content)) < 1000


async def test_a_check_of_10000_paths_answers_within_3_seconds(world: World) -> None:
    times, answer = await _checks(world, _check_paths(HELD, 9_000), runs=3, warm=1)
    results = answer.json()["results"]
    assert sum(1 for result in results if result["status"] == "conflict") == HELD
    record("check 10,000 paths", times, bytes=len(answer.content))
    assert max(times) < 3000


async def test_the_briefing_answers_within_its_budget_with_the_exact_count(world: World) -> None:
    times: list[float] = []
    answer = httpx.Response(599)
    async with client_of(world, world.caller_token) as client:
        for run in range(33):
            took, answer = await timed(client.get(f"/v1/sessions/{world.caller}/briefing"))
            assert answer.status_code == 200, answer.text[:500]
            if run >= 3:
                times.append(took)
    briefing = answer.json()
    p95 = record("briefing", times, bytes=len(answer.content))
    assert len(briefing["claims_by_others"]) == 5
    assert briefing["counts"]["claims_by_others"] == SPREAD + HELD - 5, "every other live claim beyond the 5 shown"
    assert p95 < 150


async def test_a_session_starts_within_the_hook_budget(world: World) -> None:
    times: list[float] = []
    async with client_of(world, world.device_token) as client:
        for run in range(23):
            started = time.perf_counter()
            await _start(client, f"https://github.com/{world.org.slug}/repo.git")
            if run >= 3:
                times.append((time.perf_counter() - started) * 1000)
    assert record("session start", times) < 300


async def test_claim_renew_and_release_answer_within_their_budget(world: World) -> None:
    claimed: list[float] = []
    renewed: list[float] = []
    released: list[float] = []
    clients = [client_of(world, token) for _, token in world.cyclers]
    try:
        for cycle in range(CYCLES + 5):
            session, _ = world.cyclers[cycle % len(clients)]
            client = clients[cycle % len(clients)]
            body = {
                "resource": {
                    "kind": "path",
                    "source": world.other_source,
                    "patterns": [f"notes/new/{uuid.uuid4().hex}.md"],
                },
                "mode": "exclusive",
                "session": session,
            }
            took, answer = await timed(
                client.post("/v1/claims", json=body, headers={"Idempotency-Key": str(uuid.uuid4())})
            )
            assert answer.status_code == 200, answer.text[:500]
            claim = answer.json()["claim"]
            fence = {"fencing_token": claim["fencing_token"]}
            took_renew, renew = await timed(
                client.post(
                    f"/v1/claims/{claim['id']}:renew", json=fence, headers={"Idempotency-Key": str(uuid.uuid4())}
                )
            )
            took_release, release = await timed(
                client.post(
                    f"/v1/claims/{claim['id']}:release", json=fence, headers={"Idempotency-Key": str(uuid.uuid4())}
                )
            )
            assert (renew.status_code, release.status_code) == (200, 200), (renew.text[:300], release.text[:300])
            if cycle >= 5:
                claimed.append(took)
                renewed.append(took_renew)
                released.append(took_release)
    finally:
        for client in clients:
            await client.aclose()
    budgets = {
        "claim": record("claim", claimed),
        "renew": record("renew", renewed),
        "release": record("release", released),
    }
    assert {name: p95 for name, p95 in budgets.items() if p95 >= 100} == {}


@pytest.mark.parametrize("tool", ["baton_board", "baton_who", "baton_status"])
async def test_the_mcp_listings_answer_within_their_budget_and_ceiling(world: World, tool: str) -> None:
    arguments: dict[str, Any] = {"project": world.project}
    if tool == "baton_status":
        arguments["session"] = world.caller
    times: list[float] = []
    sizes: list[int] = []
    async with connected(world.url, world.device_token, "2026-07-28") as client:
        for run in range(12):
            started = time.perf_counter()
            result = await client.call_tool(tool, arguments)
            took = (time.perf_counter() - started) * 1000
            assert not result.is_error, result.content
            if run >= 2:
                times.append(took)
                sizes.append(len(json.dumps(result.structured_content, separators=(",", ":")).encode()))
    p95 = record(f"mcp {tool}", times, structured_bytes=max(sizes))
    assert max(sizes) <= STRUCTURED_LIMIT
    assert p95 < 400
