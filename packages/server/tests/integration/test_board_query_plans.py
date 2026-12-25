"""The board's and the plan's hot queries (ADR 0045, data-model.md "Plans, assignment, the board, projects and teams")
as the adapters send them, on a seeded data set, as baton_app with the tenant policy on: each uses its board index,
scans no large table, and answers in milliseconds.

The data set is one organization of 200 people with an agent each, 60 projects, 300 plans and 60,000 work items
(a third in plans, a quarter in milestones of the projects' 200 each, most with a responsible person, some with a
team; one project holds a fifth of them, so its
board has about 1,500 cards per open column, past NFR-17's 1,000 open cards), and 12,000 steps of 1,500 runs.
It loads in seconds, so the suite always runs it.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy import Select
from sqlalchemy.dialects.postgresql import asyncpg as asyncpg_dialect
from sqlalchemy.ext.asyncio import AsyncSession

from baton_server.execution.adapters.persistence import execution
from baton_server.portfolio.adapters.persistence import milestones
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.work.adapters.persistence import board
from baton_server.work.adapters.persistence.board import Board, BoardScope
from baton_server.work.adapters.persistence.work import SqlWorkItems
from baton_server.work.application.ports import (
    AssignmentRole,
    HeldBy,
    ItemQuery,
    ItemSort,
    Seen,
    UnitKind,
    UnitPlace,
    UnitQuery,
)
from packages.server.tests.integration.conftest import BatonDatabase, create_organization

type Statement = Select[*tuple[Any, ...]]

LARGE = 10_000
"""A table with more rows than this is large: a sequential scan of it fails the check."""

SEED = r"""
DO $seed$
DECLARE
  o uuid := current_setting('baton.org_id')::uuid;
  owner uuid := (SELECT id FROM baton.members WHERE org_id = o ORDER BY created_at, id LIMIT 1);
  team uuid := (SELECT id FROM baton.teams WHERE org_id = o LIMIT 1);
  projects uuid[];
  people uuid[];
  teams uuid[];
  plans uuid[];
  milestones uuid[];
BEGIN
  INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name)
  SELECT o, gen_random_uuid(), 'person', 'active', 'member', 'Person ' || g FROM generate_series(1, 199) g;
  INSERT INTO baton.agents (org_id, id, member_id, host_kind, label)
  SELECT o, gen_random_uuid(), m.id, 'claude-code', 'seed' FROM baton.members m
   WHERE m.org_id = o AND NOT EXISTS (SELECT 1 FROM baton.agents a WHERE a.org_id = o AND a.member_id = m.id);
  INSERT INTO baton.teams (org_id, id, name) SELECT o, gen_random_uuid(), 'Team ' || g FROM generate_series(1, 9) g;
  INSERT INTO baton.projects (org_id, id, key, name, team_id)
  SELECT o, gen_random_uuid(), 'seed-' || left(replace(o::text, '-', ''), 8) || '/p' || g, 'Project ' || g, team
    FROM generate_series(1, 59) g;
  projects := ARRAY(SELECT id FROM baton.projects WHERE org_id = o ORDER BY id);
  people := ARRAY(SELECT id FROM baton.members WHERE org_id = o ORDER BY id);
  teams := ARRAY(SELECT id FROM baton.teams WHERE org_id = o ORDER BY id);
  INSERT INTO baton.plans (org_id, id, human_id, kind, project_id, title, state, body_sha256, owner_member_id)
  SELECT o, gen_random_uuid(), 'P-' || lpad(g::text, 12, '0'), 'plan', projects[1 + g % 60], 'Plan ' || g, 'draft',
         sha256(g::text::bytea), owner
    FROM generate_series(0, 299) g;
  plans := ARRAY(SELECT id FROM baton.plans WHERE org_id = o ORDER BY human_id);   -- plan g belongs to project g % 60
  INSERT INTO baton.milestones (org_id, id, project_id, name, due_date, state, closed_at)
  SELECT o, gen_random_uuid(), projects[1 + g % 60], 'Milestone ' || g, current_date + g,
         CASE WHEN g % 5 = 0 THEN 'done' ELSE 'open' END, CASE WHEN g % 5 = 0 THEN now() END
    FROM generate_series(0, 11999) g;   -- 200 per project, the limit
  milestones := ARRAY(SELECT id FROM baton.milestones WHERE org_id = o ORDER BY name);
  INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state, priority, assignee_member_id,
                                assignee_team_id, plan_id, milestone_id, closed_at)
  SELECT o, gen_random_uuid(), 'T-' || lpad(g::text, 12, '0'), 'task',
         projects[CASE WHEN g % 5 = 1 THEN 1 ELSE 1 + g % 60 END], 'Item ' || g,   -- one project holds a fifth
         (ARRAY['backlog', 'ready', 'in_progress', 'blocked', 'in_review', 'done', 'done', 'canceled'])[1 + g % 8],
         (ARRAY['high', 'normal', 'normal', 'low'])[1 + g % 4],
         CASE WHEN g % 5 <> 0 AND g % 7 <> 0 THEN people[1 + g % 200] END,
         CASE WHEN g % 7 = 0 THEN teams[1 + g % 10] END,
         CASE WHEN g % 3 = 0 THEN plans[1 + (g % 60) + 60 * ((g / 60) % 5)] END,   -- a plan of the item's project
         CASE WHEN g % 4 = 0 THEN milestones[1 + g % 300] END,
         CASE WHEN g % 8 IN (5, 6, 7) THEN now() - make_interval(days => g % 60) END
    FROM generate_series(1, 60000) g;
  INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id, state, ended_at)
  SELECT o, gen_random_uuid(), a.id, 'claude-code', 'heartbeat', 'device_hook', now(), a.member_id, 'ended', now()
    FROM baton.agents a WHERE a.org_id = o;
  INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment)
  VALUES (o, '00000000-0000-4000-8000-0000000000aa', 'goal', owner, 'goal', '\x00000000000000000000000000000000',
          sha256('goal'::bytea));
  INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id, state, ended_at)
  SELECT o, gen_random_uuid(), s.id, s.member_id, projects[1 + (s.n + r) % 60], '00000000-0000-4000-8000-0000000000aa',
         'done', now()
    FROM (SELECT row_number() OVER (ORDER BY id) AS n, id, member_id FROM baton.sessions WHERE org_id = o) s
    CROSS JOIN generate_series(0, 7) r
   WHERE s.n * 8 + r < 1500;
  INSERT INTO baton.run_steps (org_id, id, run_id, number, name, state, assignee_member_id, assignee_agent_id, evidence)
  SELECT o, gen_random_uuid(), r.id, k, 'Step ' || k,
         (ARRAY['pending', 'running', 'blocked', 'done', 'done', 'skipped', 'unverified', 'done'])[k],
         CASE WHEN k % 2 = 0 THEN r.owner_member_id END,
         CASE WHEN k % 2 = 1 THEN a.id END,
         CASE WHEN k IN (4, 5, 8) THEN '{"glyph": "✓"}'::jsonb END
    FROM baton.progress_runs r
    JOIN baton.agents a ON a.org_id = r.org_id AND a.member_id = r.owner_member_id
    CROSS JOIN generate_series(1, 8) k
   WHERE r.org_id = o;
END $seed$;
"""


@dataclass(frozen=True)
class Hot:
    """A hot query and the index its plan must use."""

    name: str
    statement: Callable[[dict[str, Any]], Statement | Awaitable[Statement]]
    uses: frozenset[str]
    limit_ms: float = 50.0


def seen(values: dict[str, Any]) -> Seen:
    """A member who sees every project, and runs in no project as their owner or a holder of an open step."""
    return Seen(frozenset(values["visible"]), member_id=values["member"])


def mine(values: dict[str, Any]) -> UnitQuery:
    """My work's default read of the busiest person, with their agent."""
    held = HeldBy(AssignmentRole.RESPONSIBLE, people=frozenset({values["member"]}), agents=frozenset(values["mine"]))
    return UnitQuery(held, seen(values))


def scope(kind: BoardScope, key: str) -> Callable[[dict[str, Any]], Board]:
    return lambda values: Board(kind, values[key])


def cell(kind: BoardScope, key: str, state: str, *, deep: bool = False) -> Callable[[dict[str, Any]], Statement]:
    def build(values: dict[str, Any]) -> Statement:
        return board.cell_statement(
            values["org"],
            scope(kind, key)(values),
            state,
            visible_projects=values["visible"],
            done_since=values["since"],
            after=values[f"{key}_{state}_deep"] if deep else None,
            limit=50,
        )

    return build


class NoRows:
    """The answer to a recorded statement: an empty result."""

    def unique(self) -> NoRows:
        return self

    def scalars(self) -> NoRows:
        return self

    def all(self) -> list[Any]:
        return []


class Recorder:
    """A repository's session with no database behind it: it keeps each statement the repository sends and answers
    it with no rows, so a check reads a statement pyfly builds inside the call (``Repository.scroll``) as sent."""

    def __init__(self) -> None:
        self.sent: list[Statement] = []

    def get_bind(self) -> Any:  # pyfly reads the dialect of its statements from the session's bind
        return SimpleNamespace(dialect=asyncpg_dialect.dialect())

    async def execute(self, statement: Statement, *args: Any, **kwargs: Any) -> NoRows:
        self.sent.append(statement)
        return NoRows()


SEEN_INITIATIVE = uuid.UUID("00000000-0000-4000-8000-00000000001a")
"""An initiative the reader sees, which holds none of the seeded items: the item list's visibility then has its
initiative branch, as it does for every reader in an initiative."""


async def plan_work(values: dict[str, Any]) -> Statement:
    """The first page of a plan's work as Who does what reads it: the item list of the plan's items in rank order,
    500 a page (``PlanWorkService.plan_items``)."""
    recorder = Recorder()
    query = ItemQuery(
        visible_projects=frozenset(values["visible"]),
        visible_initiatives=frozenset({SEEN_INITIATIVE}),
        plan_id=values["plan"],
        sort=ItemSort.RANK,
    )
    await SqlWorkItems(session=cast(AsyncSession, recorder)).list(values["org"], query, PageRequest.of(500, None))
    (statement,) = recorder.sent
    return statement


HOT = [
    Hot("project board cell", cell(BoardScope.PROJECT, "project", "ready"), frozenset({"work_items_board_project_ix"})),
    Hot(
        "project board cell, a deep page",
        cell(BoardScope.PROJECT, "project", "ready", deep=True),
        frozenset({"work_items_board_project_ix"}),
    ),
    Hot(
        "project board done cell",
        cell(BoardScope.PROJECT, "project", "done"),
        frozenset({"work_items_board_project_ix"}),
    ),
    Hot("plan board cell", cell(BoardScope.PLAN, "plan", "ready"), frozenset({"work_items_board_plan_ix"})),
    Hot("a plan's work (Who does what)", plan_work, frozenset({"work_items_board_plan_ix"})),
    Hot("team board cell", cell(BoardScope.TEAM, "team", "ready"), frozenset({"work_items_board_team_ix"})),
    Hot("my board cell", cell(BoardScope.MINE, "member", "in_progress"), frozenset({"work_items_board_member_ix"})),
    Hot(
        "load: open items of 20 people",
        lambda values: board.load_items_statement(values["org"], values["people"], seen=seen(values)),
        frozenset({"work_items_assignee_ix", "work_items_board_member_ix"}),
    ),
    Hot(
        "load: open steps of 20 people and their agents",
        lambda values: board.load_steps_statement(values["org"], values["people"], seen=seen(values)),
        frozenset({"run_steps_assignee_ix", "run_steps_agent_ix"}),
    ),
    Hot(
        "My work: the first page of a person's items and steps",
        lambda values: board.units_page_statement(values["org"], mine(values), after=None, limit=51),
        frozenset({"work_items_assignee_ix", "work_items_board_member_ix"}),
    ),
    Hot(
        "My work: a later page, after a step",
        lambda values: board.units_page_statement(values["org"], mine(values), after=values["after_step"], limit=51),
        frozenset({"run_steps_assignee_ix", "run_steps_agent_ix"}),
    ),
    Hot(
        "My work: the counts of a person and their teams",
        lambda values: board.units_counts_statement(values["org"], mine(values), teams=[values["team"]]),
        frozenset({"run_steps_team_ix", "work_items_board_team_ix"}),
    ),
    Hot(
        "team view: running steps of 20 people and their agents",
        lambda values: execution.running_steps_statement(values["org"], values["people"], values["agents"]),
        frozenset({"run_steps_assignee_ix", "run_steps_agent_ix"}),
    ),
    Hot(
        "the next open milestone of 60 projects",
        lambda values: milestones.next_open_statement(values["org"], values["visible"]),
        frozenset({"milestones_next_ix"}),
    ),
    Hot(
        "progress of 20 milestones",
        lambda values: milestones.progress_statement(
            values["org"], values["milestones"], visible_projects=values["visible"]
        ),
        frozenset({"work_items_milestone_ix"}),
    ),
]


def walk(node: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = [node]
    for child in node.get("Plans", []):
        nodes.extend(walk(child))
    return nodes


def compiled(statement: Statement) -> tuple[str, list[Any]]:
    """The statement as the adapter sends it through asyncpg: its SQL and positional arguments."""
    query = statement.compile(dialect=asyncpg_dialect.dialect(), compile_kwargs={"render_postcompile": True})
    positions = getattr(query, "positiontup", None) or []
    return str(query), [query.params[name] for name in positions]


@pytest.fixture(scope="module")
def seeded(database_factory: Callable[..., BatonDatabase]) -> tuple[BatonDatabase, dict[str, Any], set[str]]:
    database = database_factory("baton_board_plans")

    async def load() -> tuple[dict[str, Any], set[str]]:
        org = await create_organization(database)
        async with database.transaction("baton_app", org.id) as connection:
            await connection.execute(SEED, timeout=600)
        async with database.connect() as connection:
            await connection.execute("VACUUM ANALYZE", timeout=600)
            visible = [
                row["id"] for row in await connection.fetch("SELECT id FROM baton.projects WHERE org_id = $1", org.id)
            ]
            busiest = await connection.fetchrow(
                "SELECT project_id, count(*) AS n FROM baton.work_items WHERE org_id = $1 AND state = 'ready' "
                "GROUP BY project_id ORDER BY n DESC LIMIT 1",
                org.id,
            )
            plan = await connection.fetchval(
                "SELECT plan_id FROM baton.work_items WHERE org_id = $1 AND plan_id IS NOT NULL "
                "GROUP BY plan_id ORDER BY count(*) DESC LIMIT 1",
                org.id,
            )
            member = await connection.fetchval(
                "SELECT assignee_member_id FROM baton.work_items WHERE org_id = $1 AND assignee_member_id IS NOT NULL "
                "GROUP BY assignee_member_id ORDER BY count(*) DESC LIMIT 1",
                org.id,
            )
            team = await connection.fetchval(
                "SELECT assignee_team_id FROM baton.work_items WHERE org_id = $1 AND assignee_team_id IS NOT NULL "
                "GROUP BY assignee_team_id ORDER BY count(*) DESC LIMIT 1",
                org.id,
            )
            milestone_ids = [
                row["id"]
                for row in await connection.fetch(
                    "SELECT id FROM baton.milestones WHERE org_id = $1 ORDER BY id LIMIT 20", org.id
                )
            ]
            people = [
                row["id"]
                for row in await connection.fetch(
                    "SELECT id FROM baton.members WHERE org_id = $1 ORDER BY id LIMIT 20", org.id
                )
            ]
            agents = [
                row["id"]
                for row in await connection.fetch(
                    "SELECT id FROM baton.agents WHERE org_id = $1 AND member_id = ANY($2::uuid[]) ORDER BY id",
                    org.id,
                    people,
                )
            ]
            mine = [
                row["id"]
                for row in await connection.fetch(
                    "SELECT id FROM baton.agents WHERE org_id = $1 AND member_id = $2", org.id, member
                )
            ]
            first_step = await connection.fetchrow(  # a step of the busiest person, after which a page starts
                "SELECT s.id, s.run_id, s.number FROM baton.run_steps s WHERE s.org_id = $1 "
                "AND s.assignee_member_id = $2 AND s.state IN ('pending', 'running', 'blocked', 'unverified') "
                "ORDER BY s.run_id, s.number LIMIT 1",
                org.id,
                member,
            )
            assert busiest is not None, "the seed fills a project's ready column"
            deep = await connection.fetchrow(  # the card after which the 6th page of the cell starts
                "SELECT board_rank, id FROM baton.work_items WHERE org_id = $1 AND project_id = $2 AND state = 'ready' "
                "ORDER BY board_rank, id OFFSET 249 LIMIT 1",
                org.id,
                busiest["project_id"],
            )
            assert deep is not None, "the busiest project's ready column has six pages"
            large = {
                row["relname"]
                for row in await connection.fetch(
                    "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'baton' AND c.relkind = 'r' AND c.reltuples > $1",
                    LARGE,
                )
            }
        values = {
            "org": org.id,
            "visible": visible,
            "since": dt.datetime.now(dt.UTC) - dt.timedelta(days=14),
            "project": busiest["project_id"],
            "project_ready_deep": (deep["board_rank"], deep["id"]),
            "plan": plan,
            "member": member,
            "team": team,
            "people": people,
            "agents": agents,
            "mine": mine,
            "after_step": UnitPlace(
                None, UnitKind.STEP, first_step["run_id"], first_step["number"], str(first_step["id"])
            )
            if first_step is not None
            else None,
            "milestones": milestone_ids,
        }
        return values, large

    values, large = database.run(load())
    return database, values, large


def test_the_seed_makes_the_board_tables_large(seeded: Any) -> None:
    _, values, large = seeded
    assert {"work_items", "run_steps"} <= large
    assert len(values["visible"]) == 60
    assert all(isinstance(value, uuid.UUID) for value in (values["plan"], values["member"], values["team"]))


@pytest.mark.parametrize("hot", HOT, ids=[hot.name for hot in HOT])
async def test_a_board_hot_query_uses_its_index_and_scans_no_large_table(
    seeded: Any, hot: Hot, record_property: Callable[[str, object], None]
) -> None:
    database, values, large = seeded
    built = hot.statement(values)
    sql, arguments = compiled(built if isinstance(built, Select) else await built)
    async with database.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SET LOCAL jit = off")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(values["org"]))
        await connection.fetch(sql, *arguments)  # warm the cache once: the bound is for a working set in memory
        document = json.loads(await connection.fetchval(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {sql}", *arguments))
    plan = document[0]
    nodes = walk(plan["Plan"])
    indexes = {node.get("Index Name", "") for node in nodes}
    scanned = {
        node.get("Relation Name", "") for node in nodes if node["Node Type"] in {"Seq Scan", "Parallel Seq Scan"}
    }
    described = [
        f"{node['Node Type']} {node.get('Index Name') or node.get('Relation Name') or ''}".strip() for node in nodes
    ]
    record_property("execution_ms", round(plan["Execution Time"], 2))  # the junit report carries the numbers
    assert indexes & hot.uses, described
    assert not scanned & large, described
    assert plan["Execution Time"] < hot.limit_ms, (plan["Execution Time"], described)
