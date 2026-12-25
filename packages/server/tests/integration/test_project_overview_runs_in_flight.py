"""A project overview of 2,000 runs in flight, against the whole server on PostgreSQL 17 (``reportProjectOverview``,
``baton_project_overview``).

The data set: the Field survey project runs 2,000 research runs at once, a quarter of them blocked, each with a done
step, a running step Lea holds and a pending step nobody holds; beside them the project keeps 20,000 finished runs,
so the reads of runs and steps work on large tables.

- The overview reads the open steps of every run in flight in pages of runs, never one read per run: reading each
  run by itself took 6.5 s for 2,100 runs on the test server, past a client's 10 s timeout under load.
- It reads the steps of the runs in flight once: its active runs are the same runs by id, read without their steps.
- The Desk research project of the same organization runs 4 runs in flight beside 20,000 finished runs; its overview
  reads its own runs in flight, never the Field survey's 2,000 (``progress_runs_in_flight_ix``).
- Each open step reads as its run holds it, for runs and steps written through the REST endpoints.
- Lea reads the overview of 2,000 runs in flight 20 times; at least 19 reads answer within 2 seconds, timed by the
  client over loopback. Times depend on the host, so this runs only with ``BATON_PERF=1``.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import event
from sqlalchemy.engine import Engine

from baton_protocol.ids import encode
from baton_server.registry.application.api import RegistryApi
from packages.server.tests.integration.conftest import Organization, create_organization
from packages.server.tests.integration.test_board_performance import client_with, device_token
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running, add_member

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization = served.port, served.application, served.organization
issue, start_session = served.issue, served.start_session

PERF = os.environ.get("BATON_PERF") == "1"
IN_FLIGHT, FINISHED = 2_000, 20_000
READS, WARM = 20, 3
PAGE = 500
"""The runs in flight are read 500 runs a page."""
BUDGET_SECONDS = 2.0
"""The overview of these 2,000 runs in flight answers in about 0.4 s on an Apple silicon laptop; 2 s leaves five times
that for a slower runner, while reading each run in flight by itself took 6.5 s for 2,100 runs on the test server."""
RUN_READS = 20
"""At most this many statements of an overview read the runs table. The runs in flight are read in pages of 500 for
the open steps, and their ids once for the active runs: 5 statements for 2,000 runs. Reading each run by itself sends
one more statement for every run in flight."""

SEED = r"""
DO $seed$
DECLARE
  o uuid := current_setting('baton.org_id')::uuid;
  lea uuid := (SELECT id FROM baton.members WHERE org_id = o ORDER BY created_at, id LIMIT 1);
  agent uuid := (SELECT id FROM baton.agents WHERE org_id = o AND member_id = lea LIMIT 1);
  project uuid := (SELECT id FROM baton.projects WHERE org_id = o ORDER BY id LIMIT 1);
  goal uuid := gen_random_uuid();
  archive uuid := gen_random_uuid();
BEGIN
  INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment)
  VALUES (o, goal, 'goal', lea, 'Field the EU survey', '\x00000000000000000000000000000000', sha256('goal'::bytea));
  -- A run in flight lives in a session of its own: one per run.
  INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id)
  SELECT o, gen_random_uuid(), agent, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes', lea
    FROM generate_series(1, {in_flight});
  INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id, state)
  SELECT o, gen_random_uuid(), s.id, lea, project, goal,
         CASE WHEN row_number() OVER (ORDER BY s.id) % 4 = 0 THEN 'blocked' ELSE 'running' END
    FROM baton.sessions s WHERE s.org_id = o;
  -- Each run in flight: the fee schedules collected, the interviews coded by Lea, the summary not taken yet.
  INSERT INTO baton.run_steps (org_id, id, run_id, number, name, state, assignee_member_id, evidence)
  SELECT o, gen_random_uuid(), r.id, k, (ARRAY['Collect the fee schedules', 'Code the interviews',
                                               'Write the summary'])[k],
         (ARRAY['done', 'running', 'pending'])[k], CASE WHEN k = 2 THEN lea END,
         CASE WHEN k = 1 THEN '{{"glyph": "✓"}}'::jsonb END
    FROM baton.progress_runs r CROSS JOIN generate_series(1, 3) k
   WHERE r.org_id = o;
  -- The project's finished runs, of one archived session, each with its one done step.
  INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id)
  VALUES (o, archive, agent, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes', lea);
  INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id, state,
                                   started_at, ended_at)
  SELECT o, gen_random_uuid(), archive, lea, project, goal, 'done', now() - make_interval(days => 1 + g % 400),
         now() - make_interval(days => g % 400)
    FROM generate_series(1, {finished}) g;
  INSERT INTO baton.run_steps (org_id, id, run_id, number, name, state, evidence)
  SELECT o, gen_random_uuid(), r.id, 1, 'Collect the fee schedules', 'done', '{{"glyph": "✓"}}'::jsonb
    FROM baton.progress_runs r WHERE r.org_id = o AND r.state = 'done';
END $seed$;
"""


@dataclass(frozen=True)
class Survey:
    url: str
    token: str
    project: str
    org_id: uuid.UUID


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def survey(baton: Any, application: Running) -> AsyncIterator[Survey]:
    org = await create_organization(baton)
    registry = application.bean(RegistryApi)
    await application.in_unit(org.id, None, lambda: registry.load_built_ins(org.id))
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(SEED.format(in_flight=IN_FLIGHT, finished=FINISHED), timeout=900)
    async with baton.connect() as connection:
        await connection.execute("VACUUM ANALYZE", timeout=900)
    yield Survey(application.url, await device_token(application, org), encode("prj", org.project_id), org.id)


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


async def test_the_overview_of_2000_runs_in_flight_reads_their_open_steps_in_pages_not_one_read_per_run(
    survey: Survey,
) -> None:
    """Every run in flight is listed and each one's open step that nobody holds is counted, while the runs table is
    read a few times for the whole overview, never once for each run."""
    with captured() as sent:
        async with client_with(survey.url, survey.token) as client:
            read = await client.get("/v1/reports/project-overview", params={"project": survey.project})
    assert read.status_code == 200, read.text
    overview = read.json()
    run_reads = [sql for sql, _ in sent if "FROM baton.progress_runs" in sql]

    assert (len(overview["runs_active"]), overview["unassigned_steps"]) == (IN_FLIGHT, IN_FLIGHT)
    assert len(run_reads) <= RUN_READS, (len(run_reads), len(sent))


DESK_IN_FLIGHT, DESK_FINISHED = 4, 20_000

DESK_SEED = r"""
DO $seed$
DECLARE
  o uuid := current_setting('baton.org_id')::uuid;
  lea uuid := (SELECT id FROM baton.members WHERE org_id = o ORDER BY created_at, id LIMIT 1);
  agent uuid := (SELECT id FROM baton.agents WHERE org_id = o AND member_id = lea LIMIT 1);
  team uuid := (SELECT default_team_id FROM baton.organizations WHERE id = o);
  desk uuid := '{desk}'::uuid;
  goal uuid := gen_random_uuid();
  archive uuid := gen_random_uuid();
BEGIN
  INSERT INTO baton.projects (org_id, id, key, name, team_id)
  VALUES (o, desk, 'research/card-fees', 'Desk research', team);
  INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment)
  VALUES (o, goal, 'goal', lea, 'Price the EU card fees', '\x00000000000000000000000000000000',
          sha256('desk goal'::bytea));
  -- Desk research's runs in flight, each in a session of its own, one of them blocked.
  WITH opened AS (
    INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id)
    SELECT o, gen_random_uuid(), agent, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes', lea
      FROM generate_series(1, {in_flight})
    RETURNING id
  )
  INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id, state)
  SELECT o, gen_random_uuid(), s.id, lea, desk, goal,
         CASE WHEN row_number() OVER (ORDER BY s.id) = 1 THEN 'blocked' ELSE 'running' END
    FROM opened s;
  -- Each: the fee schedules Lea collects, the comparison nobody holds yet.
  INSERT INTO baton.run_steps (org_id, id, run_id, number, name, state, assignee_member_id)
  SELECT o, gen_random_uuid(), r.id, k, (ARRAY['Collect the fee schedules', 'Compare the fees'])[k],
         (ARRAY['running', 'pending'])[k], CASE WHEN k = 1 THEN lea END
    FROM baton.progress_runs r CROSS JOIN generate_series(1, 2) k
   WHERE r.org_id = o AND r.project_id = desk;
  -- The project's finished runs, of one archived session.
  INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id)
  VALUES (o, archive, agent, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes', lea);
  INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id, state,
                                   started_at, ended_at)
  SELECT o, gen_random_uuid(), archive, lea, desk, goal, 'done', now() - make_interval(days => 1 + g % 400),
         now() - make_interval(days => g % 400)
    FROM generate_series(1, {finished}) g;
END $seed$;
"""


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def desk(baton: Any, survey: Survey) -> str:
    """The Desk research project of the survey's organization: 4 runs in flight and 20,000 finished runs, beside the
    Field survey's 2,000 runs in flight."""
    project = uuid.uuid4()
    seed = DESK_SEED.format(desk=project, in_flight=DESK_IN_FLIGHT, finished=DESK_FINISHED)
    async with baton.transaction("baton_app", survey.org_id) as connection:
        await connection.execute(seed, timeout=900)
    async with baton.connect() as connection:
        await connection.execute("VACUUM ANALYZE baton.progress_runs", timeout=900)
    return encode("prj", project)


def walk(node: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = [node]
    for child in node.get("Plans", []):
        nodes.extend(walk(child))
    return nodes


async def runs_read(baton: Any, org_id: uuid.UUID, sql: str, arguments: tuple[Any, ...]) -> tuple[int, list[str]]:
    """The rows of ``progress_runs`` and the entries of its indexes the statement reads, rows a filter removed
    included, from its ``EXPLAIN (ANALYZE)`` as ``baton_app`` with its arguments; and the plan's nodes."""
    async with baton.transaction("baton_app", org_id, journaled=False) as connection:
        indexes = {
            row["indexname"]
            for row in await connection.fetch(
                "SELECT indexname FROM pg_catalog.pg_indexes WHERE schemaname = 'baton' AND tablename = 'progress_runs'"
            )
        }
        document = json.loads(await connection.fetchval(f"EXPLAIN (ANALYZE, FORMAT JSON) {sql}", *arguments))
    nodes = walk(document[0]["Plan"])
    on_runs = [
        node for node in nodes if node.get("Relation Name") == "progress_runs" or node.get("Index Name") in indexes
    ]
    read = sum(
        (node["Actual Rows"] + node.get("Rows Removed by Filter", 0) + node.get("Rows Removed by Index Recheck", 0))
        * node["Actual Loops"]
        for node in on_runs
    )
    return int(read), [
        f"{node['Node Type']} {node.get('Index Name') or node.get('Relation Name') or ''}" for node in nodes
    ]


async def test_the_overview_of_a_project_reads_none_of_the_2000_runs_in_flight_of_another_project(
    baton: Any, survey: Survey, desk: str
) -> None:
    """Desk research runs 4 runs in flight while the Field survey of the same organization runs 2,000: Lea's
    overview of Desk research lists its 4, and its reads of the runs table read fewer rows than the Field survey's
    runs in flight, so the overview of a project never pays for the runs in flight of the others."""
    with captured() as sent:
        async with client_with(survey.url, survey.token) as client:
            read = await client.get("/v1/reports/project-overview", params={"project": desk})
    assert read.status_code == 200, read.text
    reads = [
        await runs_read(baton, survey.org_id, sql, arguments)
        for sql, arguments in sent
        if "FROM baton.progress_runs" in sql
    ]

    assert len(read.json()["runs_active"]) == DESK_IN_FLIGHT
    assert sum(rows for rows, _ in reads) < IN_FLIGHT, reads


async def test_the_overview_reads_the_steps_of_its_2000_runs_in_flight_once(survey: Survey) -> None:
    """The open steps read the runs in flight with their steps, a page of 500 runs at a time; the active runs are the
    same runs by id, read without their steps: 4 reads of the run steps for 2,000 runs in flight, not 8."""
    with captured() as sent:
        async with client_with(survey.url, survey.token) as client:
            read = await client.get("/v1/reports/project-overview", params={"project": survey.project})
    assert read.status_code == 200, read.text
    step_reads = [sql for sql, _ in sent if "FROM baton.run_steps" in sql]

    assert (len(read.json()["runs_active"]), len(step_reads)) == (IN_FLIGHT, IN_FLIGHT // PAGE)


async def started(client: httpx.AsyncClient, session: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    """A run of ``session`` started through ``startRun``, as the server answers it."""
    body = {**body, "session": encode("ses", session)}
    answer = await client.post("/v1/runs", json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert answer.status_code == 201, answer.text
    return answer.json()


async def moved(client: httpx.AsyncClient, run: dict[str, Any], number: int, body: dict[str, Any]) -> None:
    """The run's step ``number`` through ``transitionStep``."""
    (step,) = [step for step in run["steps"] if step["number"] == number]
    answer = await client.post(
        f"/v1/runs/{run['id']}/steps/{step['id']}/transitions", json=body, headers={"Idempotency-Key": uuid.uuid4().hex}
    )
    assert answer.status_code == 200, answer.text


async def test_the_overview_lists_each_open_step_of_the_runs_in_flight_as_its_run_holds_it(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """Ben works on three runs of the project and one of no project, then leaves the organization. Lea's overview
    lists the open steps he still holds in the runs in flight, by run and step number, each with its state, its kind
    of work and estimate and the step it waits for; it counts the open step nobody holds. His finished run and his
    run of no project are not the project's work in flight."""
    ben = await add_member(baton, organization, "Ben Okafor")
    me, project = encode("mbr", ben.member_id), encode("prj", organization.project_id)
    token = await issue(organization, member=ben)
    sessions = [await start_session(token, organization, project_id=organization.project_id) for _ in range(3)]
    sessions.append(await start_session(token, organization))  # a session in no project starts a run in none
    async with client_with(application.url, token) as client:
        sizing = await started(
            client,
            sessions[0],
            {
                "goal": "Size the EU card market",
                "project": project,
                "steps": [
                    {"name": "Collect the fee schedules", "assignee_member": me},
                    {
                        "name": "Code the interviews",
                        "assignee_member": me,
                        "kind_of_work": "research",
                        "estimate_minutes": 90,
                    },
                    {"name": "Write the summary", "assignee_member": me, "depends_on": [2]},
                    {"name": "Fact check the figures"},
                ],
            },
        )
        await moved(client, sizing, 1, {"event": "start"})
        await moved(client, sizing, 1, {"event": "close", "glyph": "✓", "text": "Collected 27 fee schedules."})
        await moved(client, sizing, 2, {"event": "start"})
        fees = await started(
            client,
            sessions[1],
            {
                "goal": "Benchmark EU card fees",
                "project": project,
                "steps": [{"name": "Draft the questionnaire", "assignee_member": me}],
            },
        )
        await moved(client, fees, 1, {"event": "start"})
        await moved(client, fees, 1, {"event": "block", "reason": "Waiting for the legal review."})
        programmes = await started(
            client,
            sessions[2],
            {
                "goal": "Map the regional programmes",
                "project": project,
                "steps": [{"name": "Read the programme rules", "assignee_member": me}],
            },
        )
        await moved(client, programmes, 1, {"event": "start"})
        await moved(client, programmes, 1, {"event": "close", "glyph": "✓", "text": "Read all 14 programmes."})
        ended = await client.post(
            f"/v1/runs/{programmes['id']}:end", json={}, headers={"Idempotency-Key": uuid.uuid4().hex}
        )
        assert ended.status_code == 200, ended.text
        await started(
            client,
            sessions[3],
            {"goal": "Plan the team offsite", "steps": [{"name": "Book the venue", "assignee_member": me}]},
        )
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE members SET status = 'deactivated' WHERE org_id = $1 AND id = $2", organization.id, ben.member_id
        )
    async with client_with(application.url, await issue(organization)) as client:
        read = await client.get("/v1/reports/project-overview", params={"project": project})
    assert read.status_code == 200, read.text
    overview = read.json()
    steps = [unit for unit in overview["needs_new_responsible"] if unit["kind"] == "step"]

    assert [
        (
            unit["run"],
            unit["number"],
            unit["title"],
            unit["state"],
            unit["capability"],
            unit["estimate_minutes"],
            unit["waits_for"],
        )
        for unit in steps
    ] == [
        (sizing["id"], 2, "Code the interviews", "running", "research", 90, None),
        (sizing["id"], 3, "Write the summary", "pending", None, None, {"number": 2, "name": "Code the interviews"}),
        (fees["id"], 1, "Draft the questionnaire", "blocked", None, None, None),
    ]
    assert (overview["unassigned_steps"], overview["runs_active"]) == (1, [sizing["id"], fees["id"]])


@pytest.mark.skipif(not PERF, reason="measures a time budget: set BATON_PERF=1")
async def test_at_least_19_of_20_reads_of_the_overview_of_2000_runs_in_flight_answer_within_2_seconds(
    survey: Survey,
) -> None:
    times: list[float] = []
    async with client_with(survey.url, survey.token) as client:
        for _ in range(WARM):
            assert (await client.get("/v1/reports/project-overview", params={"project": survey.project})).is_success
        for _ in range(READS):
            began = time.perf_counter()
            read = await client.get("/v1/reports/project-overview", params={"project": survey.project})
            times.append(time.perf_counter() - began)
            assert read.status_code == 200, read.text
    ordered = sorted(times)
    sys.stdout.write(f"overview reads: n={READS} p50={ordered[READS // 2]:.3f} s max={ordered[-1]:.3f} s\n")

    assert sum(1 for elapsed in times if elapsed <= BUDGET_SECONDS) >= READS - 1, ordered
