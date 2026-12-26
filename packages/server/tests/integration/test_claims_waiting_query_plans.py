"""The read of the waiting claims near a claim view's prefixes as its adapter builds it, on a seeded data set, as
baton_app with the tenant policy on, in the plan PostgreSQL makes for its values: the plan asyncpg's prepared
statement runs its first five times on a connection (``plan_cache_mode = force_custom_plan`` makes every run one).

That plan knows how many ranges the ``under`` array holds, and for the join of the patterns with the ranges it chose a
Merge Join on the source alone, filtering every pattern of the source against every range: on the NFR-6 data set,
89 million rows in 4.7 s for a 10,000-path check. The read must probe ``claim_patterns_candidates_ix`` once per range,
with the range in the index condition, in every plan.

The data set is one source with 20,000 granted file claims in 2,000 sections of 40 topics, and 200 waiting claims on a
draft in the first 200 sections. The view's prefixes are the 2,000 sections, so the read's ranges are 2,000, and its
answer is the 200 drafts.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_server.coordination.adapters.persistence.claims import waiting_statement
from packages.server.tests.integration.conftest import BatonDatabase, create_organization
from packages.server.tests.integration.test_board_query_plans import compiled, walk

TOPICS = 40
SECTIONS = 50
PARTS = 10
DRAFTS = 200
"""The seed's shape, as SEED generates it: TOPICS x SECTIONS sections of PARTS granted parts, and a waiting draft
in each of the first DRAFTS sections."""

SEED = r"""
DO $seed$
DECLARE
  o uuid := current_setting('baton.org_id')::uuid;
  source uuid := (SELECT id FROM baton.sources WHERE org_id = o LIMIT 1);
  project uuid := (SELECT id FROM baton.projects WHERE org_id = o LIMIT 1);
  member uuid := (SELECT id FROM baton.members WHERE org_id = o LIMIT 1);
  agent uuid := (SELECT id FROM baton.agents WHERE org_id = o LIMIT 1);
  session uuid := gen_random_uuid();
  scope text := 'path:' || source;
  paths text[];
  states text[];
BEGIN
  SELECT array_agg(x.path), array_agg(x.state) INTO paths, states
    FROM (SELECT format('topic%s/section%s/part%s.md', t, s, p) AS path, 'granted' AS state
            FROM generate_series(0, 39) t, generate_series(0, 49) s, generate_series(0, 9) p
          UNION ALL
          SELECT format('topic%s/section%s/draft.md', d / 50, d % 50), 'waiting' FROM generate_series(0, 199) d) x;
  INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id, source_id,
                              project_id, branch, state)
  VALUES (o, session, agent, 'claude-code', 'calls', 'device_hook', now() + interval '1 hour', member, source,
          project, 'main', 'active');
  INSERT INTO baton.claims (org_id, id, kind, scope, scope_key, project_id, lease_class, enforcement,
                            holder_session_id, holder_member_id, mode, state, source_id, branch_scope, branch_key,
                            created_via, fencing_token, requested_at, granted_at, hold_until, queued_at, wait_until)
  SELECT o, md5(o::text || x.path)::uuid, 'path', scope,
         hashtextextended('baton:claim-scope:' || o::text || ':' || scope, 0), project, 'session', 'enforced',
         session, member, 'exclusive', x.state, source, '**', '**', 'api',
         CASE WHEN x.state = 'granted' THEN nextval('baton.fencing_token_seq') END, now(),
         CASE WHEN x.state = 'granted' THEN now() END,
         CASE WHEN x.state = 'granted' THEN now() + interval '8 hours' END,
         CASE WHEN x.state = 'waiting' THEN now() END,
         CASE WHEN x.state = 'waiting' THEN now() + interval '1 hour' END
    FROM unnest(paths, states) x(path, state);
  INSERT INTO baton.claim_patterns (org_id, claim_id, ord, source_id, pattern, pattern_key, prefix_key, is_literal)
  SELECT o, md5(o::text || x.path)::uuid, 0, source, x.path, x.path || '/**', x.path, true
    FROM unnest(paths) x(path);
END $seed$;
"""


@pytest.fixture(scope="module")
def seeded(database_factory: Callable[..., BatonDatabase]) -> tuple[BatonDatabase, dict[str, Any]]:
    database = database_factory("baton_waiting_plans")

    async def load() -> dict[str, Any]:
        org = await create_organization(database)
        async with database.transaction("baton_app", org.id) as connection:
            await connection.execute(SEED, timeout=600)
        async with database.connect() as connection:
            await connection.execute("VACUUM ANALYZE", timeout=600)
        scope = f"path:{org.source_id}"
        async with database.connect() as connection:
            key = await connection.fetchval(
                "SELECT hashtextextended('baton:claim-scope:' || $1::uuid::text || ':' || $2, 0)", org.id, scope
            )
        assert isinstance(key, int)
        return {"org": org.id, "source": org.source_id, "scope": scope, "key": key}

    return database, database.run(load())


def literal(value: Any) -> str:
    """A parameter's value as SQL text, for ``EXECUTE`` of a prepared statement: ids, numbers, text and arrays of
    them, coerced to the statement's parameter types."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        elements = ",".join('"' + str(item).replace("\\", "\\\\").replace('"', '\\"') + '"' for item in value)
        value = "{" + elements + "}"
    return "'" + str(value).replace("'", "''") + "'"


async def in_custom_plan(
    database: BatonDatabase, values: dict[str, Any], near: dict[uuid.UUID, list[str]], *, explain: bool
) -> Any:
    """The read's prepared statement as ``baton_app`` in the organization, run in the plan for its values (a custom
    plan): that plan's nodes when ``explain``, otherwise its rows."""
    statement = waiting_statement(values["org"], [values["key"]], [values["scope"]], near)
    sql, arguments = compiled(statement)
    given = ", ".join(literal(argument) for argument in arguments)
    async with database.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SET LOCAL jit = off")
        await connection.execute("SET LOCAL plan_cache_mode = force_custom_plan")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(values["org"]))
        await connection.execute(f"PREPARE near AS {sql}")
        if not explain:
            return await connection.fetch(f"EXECUTE near ({given})")
        document = json.loads(str(await connection.fetchval(f"EXPLAIN (FORMAT JSON) EXECUTE near ({given})")))
    return walk(document[0]["Plan"])


def described(nodes: list[dict[str, Any]]) -> str:
    """The plan's nodes, one a line, each with what it reads and its conditions."""
    keys = ("Merge Cond", "Hash Cond", "Join Filter", "Index Cond", "Filter")
    return "\n".join(
        f"{node['Node Type']} {node.get('Index Name') or node.get('Relation Name') or ''} "
        + " ".join(f"[{key}: {node[key]}]" for key in keys if key in node)
        for node in nodes
    )


async def test_the_waiting_read_probes_the_pattern_index_once_per_range_in_the_plan_for_its_values(
    seeded: Any,
) -> None:
    database, values = seeded
    near = {values["source"]: [f"topic{t}/section{s}" for t in range(TOPICS) for s in range(SECTIONS)]}

    nodes = await in_custom_plan(database, values, near, explain=True)

    joined = [
        node
        for node in nodes
        if node["Node Type"] in {"Merge Join", "Hash Join", "Nested Loop"}
        and "under." in " ".join(str(node.get(key, "")) for key in ("Merge Cond", "Hash Cond", "Join Filter"))
    ]
    assert joined == [], "no join filters the patterns against the ranges:\n" + described(nodes)
    probes = [
        node
        for node in nodes
        if node.get("Index Name") == "claim_patterns_candidates_ix"
        and "under.low" in node.get("Index Cond", "")
        and "under.high" in node.get("Index Cond", "")
    ]
    assert probes, "the index probe carries each range:\n" + described(nodes)
    rows = await in_custom_plan(database, values, near, explain=False)
    assert len(rows) == DRAFTS, "the drafts are the waiters under the sections"
