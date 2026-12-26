"""The briefing's read of a member's unverified steps (R52.8) as its adapter builds it, on a seeded data set, as
baton_app with the tenant policy on, in the plan for its values and in the generic plan a prepared statement keeps:
it probes the step indexes, scans no large table, and looks up the newest checkpoint of the steps it returns only,
never of every step it counts.

The data set is one organization of 200 people with an agent each and 2,000 runs of one project with 8 steps each.
Ana owns a quarter of the runs, and she and her agent hold two unverified steps in each, with two checkpoints apiece:
400 of her runs are unfinished, so 800 of her steps match the read, and it shows five.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_server.execution.adapters.persistence import execution
from packages.server.tests.integration.conftest import BatonDatabase, create_organization
from packages.server.tests.integration.test_board_query_plans import compiled, walk

SHOWN = 5
LARGE = 10_000
"""A table with more rows than this is large: a sequential scan of it fails the check."""

SEED = r"""
DO $seed$
DECLARE
  o uuid := current_setting('baton.org_id')::uuid;
  ana uuid := (SELECT id FROM baton.members WHERE org_id = o ORDER BY created_at, id LIMIT 1);
  project uuid := (SELECT id FROM baton.projects WHERE org_id = o LIMIT 1);
  people uuid[];
BEGIN
  INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name)
  SELECT o, gen_random_uuid(), 'person', 'active', 'member', 'Person ' || g FROM generate_series(1, 199) g;
  INSERT INTO baton.agents (org_id, id, member_id, host_kind, label)
  SELECT o, gen_random_uuid(), m.id, 'claude-code', 'seed' FROM baton.members m
   WHERE m.org_id = o AND NOT EXISTS (SELECT 1 FROM baton.agents a WHERE a.org_id = o AND a.member_id = m.id);
  people := ARRAY(SELECT id FROM baton.members WHERE org_id = o AND id <> ana ORDER BY id);
  -- run g, of session g (a session runs one live run at most), is Ana's when g % 4 = 0
  INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id, state, ended_at)
  SELECT o, md5(o::text || ':session:' || g)::uuid, a.id, 'claude-code', 'heartbeat', 'device_hook', now(),
         a.member_id, 'ended', now()
    FROM generate_series(0, 1999) g
    JOIN baton.agents a
      ON a.org_id = o AND a.member_id = CASE WHEN g % 4 = 0 THEN ana ELSE people[1 + g % 199] END;
  INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment)
  VALUES (o, '00000000-0000-4000-8000-0000000000aa', 'goal', ana, 'goal', '\x00000000000000000000000000000000',
          sha256('goal'::bytea));
  INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id, state, ended_at)
  SELECT o, gen_random_uuid(), s.id, s.member_id, project, '00000000-0000-4000-8000-0000000000aa',
         (ARRAY['running', 'blocked', 'orphaned', 'done', 'running'])[1 + g % 5],
         CASE WHEN g % 5 = 3 THEN now() END
    FROM generate_series(0, 1999) g
    JOIN baton.sessions s ON s.org_id = o AND s.id = md5(o::text || ':session:' || g)::uuid;
  INSERT INTO baton.run_steps (org_id, id, run_id, number, name, state, assignee_member_id, assignee_agent_id, evidence)
  SELECT o, gen_random_uuid(), r.id, k, 'Step ' || k,
         (ARRAY['pending', 'running', 'blocked', 'done', 'done', 'skipped', 'unverified', 'unverified'])[k],
         CASE WHEN k % 2 = 0 THEN r.owner_member_id END,
         CASE WHEN k % 2 = 1 THEN a.id END,
         CASE WHEN k IN (4, 5) THEN '{"glyph": "✓"}'::jsonb END
    FROM baton.progress_runs r
    JOIN baton.agents a ON a.org_id = r.org_id AND a.member_id = r.owner_member_id
    CROSS JOIN generate_series(1, 8) k
   WHERE r.org_id = o;
  INSERT INTO baton.run_step_checkpoints (org_id, id, run_id, step_id, cause, recorded_at)
  SELECT o, gen_random_uuid(), s.run_id, s.id, 'session_ended', now() - make_interval(mins => c)
    FROM baton.run_steps s CROSS JOIN generate_series(1, 2) c
   WHERE s.org_id = o AND s.state = 'unverified';
END $seed$;
"""


@pytest.fixture(scope="module")
def seeded(database_factory: Callable[..., BatonDatabase]) -> tuple[BatonDatabase, dict[str, Any], set[str]]:
    database = database_factory("baton_briefing_plans")

    async def load() -> tuple[dict[str, Any], set[str]]:
        org = await create_organization(database)
        async with database.transaction("baton_app", org.id) as connection:
            await connection.execute(SEED, timeout=600)
        async with database.connect() as connection:
            await connection.execute("VACUUM ANALYZE", timeout=600)
            large = {
                row["relname"]
                for row in await connection.fetch(
                    "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'baton' AND c.relkind = 'r' AND c.reltuples > $1",
                    LARGE,
                )
            }
        return {"org": org.id, "member": org.member_id, "project": org.project_id}, large

    values, large = database.run(load())
    return database, values, large


def literal(value: Any) -> str:
    """A parameter's value as SQL text, for ``EXECUTE`` of a prepared statement: the values here are ids and numbers."""
    if isinstance(value, uuid.UUID):
        return f"'{value}'::uuid"
    if isinstance(value, int):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


async def explained(database: BatonDatabase, values: dict[str, Any], *, generic: bool) -> list[dict[str, Any]]:
    """The executed plan's nodes of the read as the adapter sends it, as ``baton_app`` in the organization."""
    statement = execution.unverified_steps_statement(values["org"], values["member"], values["project"], limit=SHOWN)
    sql, arguments = compiled(statement)
    async with database.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SET LOCAL jit = off")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(values["org"]))
        rows = await connection.fetch(sql, *arguments)
        assert (len(rows), rows[0]["total"]) == (SHOWN, 800), "the seed gives Ana 800 matching steps"
        if generic:
            await connection.execute("SET LOCAL plan_cache_mode = force_generic_plan")
            await connection.execute(f"PREPARE unverified AS {sql}")
            given = ", ".join(literal(argument) for argument in arguments)
            explain = f"EXPLAIN (ANALYZE, FORMAT JSON) EXECUTE unverified ({given})"
            document = json.loads(str(await connection.fetchval(explain)))
        else:
            plan = await connection.fetchval(f"EXPLAIN (ANALYZE, FORMAT JSON) {sql}", *arguments)
            document = json.loads(str(plan))
    return walk(document[0]["Plan"])


def described(nodes: list[dict[str, Any]]) -> str:
    """The plan's nodes, one a line, each with what it reads and how many times it ran."""
    return "\n".join(
        f"{node['Node Type']} {node.get('Index Name') or node.get('Relation Name') or ''}, "
        f"{node.get('Actual Loops')} loops, {node.get('Actual Rows')} rows"
        + (f" ({node['Subplan Name']})" if node.get("Subplan Name") else "")
        for node in nodes
    )


def test_the_seed_makes_the_step_table_large(seeded: Any) -> None:
    _, _, large = seeded
    assert "run_steps" in large


@pytest.mark.parametrize("generic", [False, True], ids=["custom plan", "generic plan"])
async def test_the_unverified_steps_read_probes_its_indexes_and_the_checkpoints_of_the_steps_it_shows_only(
    seeded: Any, generic: bool
) -> None:
    database, values, large = seeded

    nodes = await explained(database, values, generic=generic)

    scanned = {node.get("Relation Name") for node in nodes if node["Node Type"] in {"Seq Scan", "Parallel Seq Scan"}}
    assert not scanned & large, described(nodes)
    indexes = {node.get("Index Name") for node in nodes}
    assert {"run_steps_assignee_ix", "run_steps_agent_ix"} <= indexes, described(nodes)  # each side of the holder
    probes = [node for node in nodes if node.get("Index Name") == "run_step_checkpoints_step_ix"]
    assert probes, described(nodes)
    assert sum(node["Actual Loops"] for node in probes) <= SHOWN, described(nodes)
