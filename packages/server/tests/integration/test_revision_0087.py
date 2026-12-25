"""Revision 0087 on a database at 0086 that holds an organization's runs and a session's intervals: the Field survey
runs 2,000 runs in flight, Desk research 4 beside its 20,000 finished runs, and one session holds 10,000 intervals.
The index of a project's runs in flight and the index of a session's intervals by their start are built concurrently
after the revision commits, each valid with the definition the revision declares; activities and their history gain
a nullable running-since time; and the rows stay as they were.
Their use is in test_project_overview_runs_in_flight.py and test_session_interval_query_plans.py."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from packages.server.tests.integration.conftest import BatonDatabase, create_organization, migrate

BEFORE = "0086"
DEFINITIONS = {
    "progress_runs_in_flight_ix": "CREATE INDEX progress_runs_in_flight_ix ON baton.progress_runs USING btree "
    "(org_id, project_id, started_at DESC, id) WHERE (state = ANY (ARRAY['running'::text, 'blocked'::text]))",
    "active_intervals_session_start_ix": "CREATE INDEX active_intervals_session_start_ix ON baton.active_intervals "
    "USING btree (org_id, session_id, lower(period))",
}
SEED = r"""
DO $seed$
DECLARE
  o uuid := current_setting('baton.org_id')::uuid;
  lea uuid := (SELECT id FROM baton.members WHERE org_id = o ORDER BY created_at, id LIMIT 1);
  agent uuid := (SELECT id FROM baton.agents WHERE org_id = o AND member_id = lea LIMIT 1);
  survey uuid := (SELECT id FROM baton.projects WHERE org_id = o ORDER BY id LIMIT 1);
  team uuid := (SELECT default_team_id FROM baton.organizations WHERE id = o);
  desk uuid := gen_random_uuid();
  goal uuid := gen_random_uuid();
  archive uuid := gen_random_uuid();
BEGIN
  INSERT INTO baton.projects (org_id, id, key, name, team_id)
  VALUES (o, desk, 'research/card-fees', 'Desk research', team);
  INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment)
  VALUES (o, goal, 'goal', lea, 'Field the EU survey', '\x00000000000000000000000000000000', sha256('goal'::bytea));
  -- A run in flight lives in a session of its own: 2,000 for the Field survey, 4 for Desk research.
  WITH opened AS (
    INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id)
    SELECT o, gen_random_uuid(), agent, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes', lea
      FROM generate_series(1, 2004)
    RETURNING id
  )
  INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id, state)
  SELECT o, gen_random_uuid(), s.id, lea, CASE WHEN n <= 2000 THEN survey ELSE desk END, goal,
         CASE WHEN n % 4 = 0 THEN 'blocked' ELSE 'running' END
    FROM (SELECT id, row_number() OVER (ORDER BY id) AS n FROM opened) s;
  INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id)
  VALUES (o, archive, agent, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes', lea);
  INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id, state,
                                   started_at, ended_at)
  SELECT o, gen_random_uuid(), archive, lea, desk, goal, 'done', now() - make_interval(days => 1 + g % 400),
         now() - make_interval(days => g % 400)
    FROM generate_series(1, 20000) g;
  -- One session's 10,000 intervals of 6 minutes, one every 10 minutes.
  INSERT INTO baton.active_intervals (org_id, id, session_id, member_id, agent_id, period, last_event_at)
  SELECT o, gen_random_uuid(), archive, lea, agent,
         tstzrange(now() - make_interval(mins => 10 * g), now() - make_interval(mins => 10 * g - 6)),
         now() - make_interval(mins => 10 * g - 1)
    FROM generate_series(1, 10000) g;
END $seed$;
"""
RUNS = "SELECT project_id, state, count(*) AS n FROM baton.progress_runs GROUP BY project_id, state ORDER BY 1, 2"
INTERVALS = "SELECT session_id, count(*) AS n, min(lower(period)) AS first FROM baton.active_intervals GROUP BY 1"

type Rows = dict[str, list[tuple[Any, ...]]]


async def rows(database: BatonDatabase) -> Rows:
    """The runs by project and state, and the intervals by session with their first start."""
    async with database.connect() as connection:
        return {
            "runs": [tuple(row) for row in await connection.fetch(RUNS)],
            "intervals": [tuple(row) for row in await connection.fetch(INTERVALS)],
        }


@pytest.fixture(scope="module")
def upgraded(database_factory: Callable[..., BatonDatabase]) -> tuple[BatonDatabase, Rows]:
    """The database at 0087, and its rows as they were at 0086."""
    database = database_factory("baton_revision_0087", BEFORE)

    async def seed() -> Rows:
        org = await create_organization(database)
        async with database.transaction("baton_app", org.id) as connection:
            await connection.execute(SEED, timeout=600)
        return await rows(database)

    before = database.run(seed())
    migrate(database, "0087")
    return database, before


async def test_every_index_is_valid_with_the_definition_the_revision_declares(
    upgraded: tuple[BatonDatabase, Rows],
) -> None:
    database, _ = upgraded
    async with database.connect() as connection:
        found = await connection.fetch(
            "SELECT c.relname, x.indisvalid, x.indisready, pg_get_indexdef(x.indexrelid) AS definition "
            "FROM pg_index x JOIN pg_class c ON c.oid = x.indexrelid WHERE c.relname = ANY($1::text[])",
            list(DEFINITIONS),
        )
    assert {row["relname"]: (row["indisvalid"], row["indisready"], row["definition"]) for row in found} == {
        name: (True, True, definition) for name, definition in DEFINITIONS.items()
    }


async def test_activities_and_their_history_keep_a_nullable_running_since_time(
    upgraded: tuple[BatonDatabase, Rows],
) -> None:
    database, _ = upgraded
    async with database.connect() as connection:
        found = await connection.fetch(
            "SELECT table_name, data_type, is_nullable FROM information_schema.columns WHERE table_schema = 'baton' "
            "AND table_name IN ('activities', 'activities_history') AND column_name = 'running_since' ORDER BY 1"
        )
    assert [tuple(row) for row in found] == [
        ("activities", "timestamp with time zone", "YES"),
        ("activities_history", "timestamp with time zone", "YES"),
    ]


async def test_the_runs_and_intervals_stay_as_they_were(upgraded: tuple[BatonDatabase, Rows]) -> None:
    database, before = upgraded
    in_flight = sorted(n for _, state, n in before["runs"] if state in ("running", "blocked"))
    assert (in_flight, [n for _, n, _ in before["intervals"]]) == ([1, 3, 500, 1500], [10_000])
    assert await rows(database) == before
