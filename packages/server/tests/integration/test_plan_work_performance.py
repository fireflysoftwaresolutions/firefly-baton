"""A plan's Who does what of 500 units answers in under 1 second (NFR-17, R26.10), against the whole server on
PostgreSQL 17.

The data set: a plan of 200 work items and 30 runs of 10 steps, 270 of them open; Lea is its owner. 100 open steps and
50 items each have an open take request. Beside the plan, 59 more projects hold 20,000 open take requests, so the
count reads a large requests table in every suite; with ``BATON_PERF=1`` they also hold NFR-6's volume of work items,
199,000 more, 70 % of them closed.

- Reading Who does what counts the open take requests of its items in one statement and of its open steps in one
  more, whatever the number of units, and the steps' count reads an index of the requests, never the whole table, as
  the application's role with the tenant policy on. This runs in every suite.
- Lea reads Who does what 100 times, as the console's plan page asks for it: at least 95 reads answer in under
  1 second, timed by the client over loopback. Times depend on the host, so this runs only with ``BATON_PERF=1``.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import event
from sqlalchemy.engine import Engine

from baton_protocol.ids import encode
from baton_server.registry.application.api import RegistryApi
from packages.server.tests.integration.conftest import create_organization
from packages.server.tests.integration.test_board_performance import client_with, device_token
from packages.server.tests.mcp.conftest import Running, application, port  # noqa: F401 - fixtures

pytestmark = pytest.mark.asyncio(loop_scope="module")

PERF = os.environ.get("BATON_PERF") == "1"
ITEMS, RUNS, STEPS_PER_RUN = 200, 30, 10
OPEN_STEPS = RUNS * (STEPS_PER_RUN - 1)
ASKED_STEPS, ASKED_ITEMS = 100, 50
BACKGROUND = 199_000 if PERF else 0
BACKGROUND_ASKS = 20_000
READS = 100
WARM = 5
BOUND_MS = 1_000.0
LARGE = 10_000
"""A table with more rows than this is large: a sequential scan of it fails the check."""

SEED = r"""
DO $seed$
DECLARE
  o uuid := current_setting('baton.org_id')::uuid;
  owner uuid := (SELECT id FROM baton.members WHERE org_id = o ORDER BY created_at, id LIMIT 1);
  agent uuid := (SELECT id FROM baton.agents WHERE org_id = o AND member_id = owner LIMIT 1);
  project uuid := (SELECT id FROM baton.projects WHERE org_id = o ORDER BY id LIMIT 1);
  team uuid := (SELECT id FROM baton.teams WHERE org_id = o ORDER BY id LIMIT 1);
  plan uuid := (SELECT id FROM baton.plans WHERE org_id = o AND human_id = '{plan}');
  goal uuid := gen_random_uuid();
  people uuid[];
BEGIN
  INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name)
  SELECT o, gen_random_uuid(), 'person', 'active', 'member', 'Person ' || g FROM generate_series(1, 19) g;
  INSERT INTO baton.team_members (org_id, team_id, member_id, role)
  SELECT o, team, id, 'member' FROM baton.members WHERE org_id = o AND id <> owner;
  people := ARRAY(SELECT id FROM baton.members WHERE org_id = o ORDER BY id);
  -- The plan's items: research, writing and data work in every open state, a tenth done.
  INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state, assignee_member_id, plan_id,
                                closed_at)
  SELECT o, gen_random_uuid(), 'T-' || lpad(g::text, 12, '0'), 'task', project, 'Section ' || g,
         (ARRAY['backlog', 'ready', 'ready', 'in_progress', 'blocked', 'in_review', 'ready', 'ready', 'ready',
                'done'])[1 + g % 10],
         CASE WHEN g % 3 <> 0 THEN people[1 + g % 20] END, plan,
         CASE WHEN g % 10 = 9 THEN now() END
    FROM generate_series(1, {items}) g;
  -- A run lives in a session of its own: one per run.
  INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id)
  SELECT o, gen_random_uuid(), agent, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes', owner
    FROM generate_series(1, {runs});
  INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment)
  VALUES (o, goal, 'goal', owner, 'Field the EU survey', '\x00000000000000000000000000000000', sha256('goal'::bytea));
  INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id, plan_id)
  SELECT o, gen_random_uuid(), s.id, owner, project, goal, plan FROM baton.sessions s WHERE s.org_id = o;
  -- Each run's steps: the last one done, the others pending, running, blocked or unverified.
  INSERT INTO baton.run_steps (org_id, id, run_id, number, name, state, assignee_member_id, evidence)
  SELECT o, gen_random_uuid(), r.id, k, 'Step ' || k,
         CASE WHEN k = {per_run} THEN 'done'
              ELSE (ARRAY['pending', 'running', 'blocked', 'unverified'])[1 + k % 4] END,
         CASE WHEN k % 2 = 0 THEN people[1 + k % 20] END,
         CASE WHEN k = {per_run} THEN '{{"glyph": "✓"}}'::jsonb END
    FROM baton.progress_runs r CROSS JOIN generate_series(1, {per_run}) k
   WHERE r.org_id = o AND r.plan_id = plan;
  INSERT INTO baton.projects (org_id, id, key, name, team_id)
  SELECT o, gen_random_uuid(), 'seed-' || left(replace(o::text, '-', ''), 8) || '/p' || g, 'Project ' || g, team
    FROM generate_series(1, 59) g;
END $seed$;
"""

ASK = r"""
INSERT INTO baton.requests (org_id, id, kind, project_id, subject_ref, from_member_id, from_trust, to_member_id,
                            text_id, due_at, take_for, decider_basis)
VALUES ($1, gen_random_uuid(), 'take', $2, $3, $4, 'console', $5, $6, now() + interval '7 days', 'person', 'maintainer')
"""

BACKGROUND_BATCH = 25_000
BACKGROUND_ITEMS = r"""
INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state, assignee_member_id, closed_at)
SELECT p.org_id, gen_random_uuid(), 'T-' || lpad((1000000 + g)::text, 12, '0'), 'task', p.projects[1 + g % 59],
       'Item ' || g,
       CASE WHEN g % 10 < 7 THEN 'done'
            ELSE (ARRAY['backlog', 'ready', 'in_progress', 'blocked', 'in_review'])[1 + g % 5] END,
       p.people[1 + g % 20], CASE WHEN g % 10 < 7 THEN now() - make_interval(days => g % 400) END
  FROM (SELECT $1::uuid AS org_id,
               ARRAY(SELECT id FROM baton.projects WHERE org_id = $1 AND key LIKE 'seed-%' ORDER BY id) AS projects,
               ARRAY(SELECT id FROM baton.members WHERE org_id = $1 ORDER BY id) AS people) p
 CROSS JOIN generate_series($2::int, $3::int) g
"""
BACKGROUND_TAKES = r"""
INSERT INTO baton.requests (org_id, id, kind, project_id, subject_ref, from_member_id, from_trust, to_member_id,
                            text_id, due_at, take_for, decider_basis)
SELECT $1, gen_random_uuid(), 'take', p.projects[1 + g % 59], 'item:T-' || lpad((2000000 + g)::text, 12, '0'),
       p.people[1 + g % 20], 'console', $2, $3, now() + interval '7 days', 'person', 'maintainer'
  FROM (SELECT ARRAY(SELECT id FROM baton.members WHERE org_id = $1 ORDER BY id) AS people,
               ARRAY(SELECT id FROM baton.projects WHERE org_id = $1 AND key LIKE 'seed-%' ORDER BY id) AS projects) p
 CROSS JOIN generate_series(1, $4::int) g
"""
"""Open take requests of the other projects' work, so the count reads a large requests table in every suite."""


@dataclass(frozen=True)
class PlanWork:
    url: str
    token: str
    plan: str
    org_id: uuid.UUID


async def seed_asks(baton: Any, org_id: uuid.UUID, owner: uuid.UUID, project: uuid.UUID) -> None:
    """One open take request from a person of the team on each of 100 open steps and 50 open items of the plan, to
    Lea, its owner."""
    async with baton.transaction("baton_app", org_id) as connection:
        note = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
            "VALUES ($1, $2, 'text', $3, 'Asked to take this work.', $4, sha256('note'::bytea))",
            org_id,
            note,
            owner,
            bytes(16),
        )
        people = [r["id"] for r in await connection.fetch("SELECT id FROM baton.members WHERE org_id = $1", org_id)]
        steps = await connection.fetch(
            "SELECT s.id FROM baton.run_steps s WHERE s.org_id = $1 AND s.state <> 'done' ORDER BY s.id LIMIT $2",
            org_id,
            ASKED_STEPS,
        )
        items = await connection.fetch(
            "SELECT human_id FROM baton.work_items WHERE org_id = $1 AND state <> 'done' "
            "AND human_id < 'T-000001000000' ORDER BY human_id LIMIT $2",
            org_id,
            ASKED_ITEMS,
        )
        refs = [f"step:{encode('stp', row['id'])}" for row in steps] + [f"item:{row['human_id']}" for row in items]
        asker = [person for person in people if person != owner]
        await connection.executemany(
            ASK, [(org_id, project, ref, asker[n % len(asker)], owner, note) for n, ref in enumerate(refs)]
        )
        await connection.execute(BACKGROUND_TAKES, org_id, owner, note, BACKGROUND_ASKS, timeout=900)


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def plan_work(baton: Any, application: Running) -> AsyncIterator[PlanWork]:  # noqa: F811 - the MCP suite's
    org = await create_organization(baton)
    registry = application.bean(RegistryApi)
    await application.in_unit(org.id, None, lambda: registry.load_built_ins(org.id))
    async with baton.transaction("baton_app", org.id) as connection:  # Lea leads the team, so she maintains its work
        await connection.execute(
            "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'lead')",
            org.id,
            org.team_id,
            org.member_id,
        )
    token = await device_token(application, org)
    async with client_with(application.url, token) as client:
        created = await client.post(
            "/v1/plans",
            json={"kind": "plan", "title": "EU fee survey", "project": encode("prj", org.project_id)},
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        assert created.status_code == 201, created.text
    plan = str(created.json()["id"])
    seed = SEED.format(plan=plan, items=ITEMS, runs=RUNS, per_run=STEPS_PER_RUN)
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(seed, timeout=900)
    for start in range(1, BACKGROUND + 1, BACKGROUND_BATCH):
        async with baton.transaction("baton_app", org.id) as connection:
            end = min(start + BACKGROUND_BATCH - 1, BACKGROUND)
            await connection.execute(BACKGROUND_ITEMS, org.id, start, end, timeout=900)
    await seed_asks(baton, org.id, org.member_id, org.project_id)
    async with baton.connect() as connection:
        await connection.execute("VACUUM ANALYZE", timeout=900)
    yield PlanWork(application.url, token, plan, org.id)


@contextlib.contextmanager
def captured() -> Iterator[list[tuple[str, tuple[Any, ...]]]]:
    """Every statement the server sends while the block runs, with its arguments, as the asyncpg driver gets them."""
    sent: list[tuple[str, tuple[Any, ...]]] = []

    def record(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
        sent.append((statement, tuple(parameters or ())))

    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield sent
    finally:
        event.remove(Engine, "before_cursor_execute", record)


def walk(node: dict[str, Any]) -> list[dict[str, Any]]:
    return [node, *(found for child in node.get("Plans", []) for found in walk(child))]


async def test_who_does_what_of_500_units_counts_take_requests_in_two_statements_on_an_index(
    baton: Any, plan_work: PlanWork
) -> None:
    """NFR-17 (R26.10): Who does what of the plan's 500 units answers its 150 waiting take requests from one
    statement for its items and one for its 270 open steps, never one per step; the steps' statement reads an index of
    the requests as baton_app with the tenant policy on, with no sequential scan of a large table."""
    with captured() as sent:
        async with client_with(plan_work.url, plan_work.token) as client:
            read = await client.get(f"/v1/plans/{plan_work.plan}/work", params={"limit": 50})
    assert read.status_code == 200, read.text
    totals = read.json()["totals"]
    asks = [(sql, args) for sql, args in sent if "FROM baton.requests" in sql]
    steps_count = [(sql, args) for sql, args in asks if any(str(arg).startswith("step:") for arg in args)]

    assert (sum(totals["by_state"].values()), totals["take_requests_waiting"]) == (ITEMS + RUNS * STEPS_PER_RUN, 150)
    assert len(asks) == 2, [sql[:120] for sql, _ in asks]
    [(sql, arguments)] = steps_count
    assert sum(1 for arg in arguments if str(arg).startswith("step:")) == OPEN_STEPS
    async with baton.connect() as connection, connection.transaction():
        large = {
            row["relname"]
            for row in await connection.fetch(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'baton' AND c.relkind = 'r' AND c.reltuples > $1",
                LARGE,
            )
        }
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(plan_work.org_id))
        explained = await connection.fetchval(f"EXPLAIN (ANALYZE, FORMAT JSON) {sql}", *arguments)
    document = json.loads(explained)
    nodes = walk(document[0]["Plan"])
    described = [
        f"{node['Node Type']} {node.get('Index Name') or node.get('Relation Name') or ''}: {node['Actual Rows']} rows"
        for node in nodes
    ]
    sys.stdout.write(f"the steps' take request count: {document[0]['Execution Time']:.1f} ms · {described}\n")
    assert {node.get("Index Name") for node in nodes} & {"requests_open_subject_ix", "requests_take_open_uq"}, described
    assert not [n for n in nodes if n["Node Type"] == "Seq Scan" and n.get("Relation Name") in large], described
    assert nodes[0]["Actual Rows"] == ASKED_STEPS, described  # one row for each step someone asked to take


@pytest.mark.skipif(not PERF, reason="measures a time budget: set BATON_PERF=1")
async def test_at_least_95_of_100_reads_of_who_does_what_of_500_units_answer_in_under_1_second(
    plan_work: PlanWork,
) -> None:
    """NFR-17: Lea reads the plan's Who does what of 500 units 100 times; at least 95 reads answer in under 1 second."""
    times: list[float] = []
    async with client_with(plan_work.url, plan_work.token) as client:
        path = f"/v1/plans/{plan_work.plan}/work"
        for _ in range(WARM):
            assert (await client.get(path)).status_code == 200
        for _ in range(READS):
            started = time.perf_counter()
            answer = await client.get(path)
            times.append((time.perf_counter() - started) * 1000)
            assert answer.status_code == 200, answer.text
    ordered = sorted(times)
    p50, p95, top = ordered[49], ordered[94], ordered[-1]
    sys.stdout.write(f"who does what reads: n={len(times)} p50={p50:.1f} ms p95={p95:.1f} ms max={top:.1f} ms\n")

    assert sum(1 for elapsed in times if elapsed < BOUND_MS) >= 95, ordered[-10:]
