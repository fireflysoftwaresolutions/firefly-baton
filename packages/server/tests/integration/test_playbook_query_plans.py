# ruff: noqa: E501
# The seed is SQL, written as the board data set writes it.
"""The reads of playbook runs (ADR 0037) as their adapters send them, on a seeded data set: every statement scans no
large table, uses the index it names and answers in milliseconds, as baton_app with the tenant policy on.

The data set is the board's (tests/integration/test_board_query_plans.py: 1,500 runs with 12,000 steps of 200
sessions) with the session of every running, done and unverified step set, so the partial index of running steps is
what keeps the others out, free-text inputs on every run, and eight checkpoints of every step (96,000), seven of them
older than the 30-second window of an as_of read and one inside it, whose position the read looks up. Each statement
is captured as the adapter sends it and explained with ``EXPLAIN (ANALYZE, BUFFERS)`` after one warm run.
"""

from __future__ import annotations

import dataclasses
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest

from baton_server.execution.adapters.persistence.execution import SqlCheckpoints, SqlRuns
from baton_server.journal.adapters.persistence import TextRepository
from baton_server.shared.kernel.pagination import Cursor, PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.positions import Resolved, without_jit
from baton_server.shared.persistence.statements import unit_session
from packages.server.tests.integration.conftest import BatonDatabase, create_organization
from packages.server.tests.integration.test_board_query_plans import SEED, walk
from packages.server.tests.integration.test_history_query_plans import captured
from packages.server.tests.integration.units import in_unit, slice_of

LARGE = 10_000
"""A table with more rows than this is large: a sequential scan of it fails the check."""

MORE = r"""
DO $more$
DECLARE
  o uuid := current_setting('baton.org_id')::uuid;
BEGIN
  UPDATE baton.run_steps s SET session_id = r.session_id
    FROM baton.progress_runs r
   WHERE s.org_id = o AND r.org_id = o AND r.id = s.run_id AND s.state IN ('running', 'done', 'unverified');
  UPDATE baton.progress_runs SET inputs = jsonb_build_object(
           'region', jsonb_build_object('kind', 'text', 'text_id', '00000000-0000-4000-8000-0000000000aa'),
           'sources', jsonb_build_object('kind', 'integer', 'value', 12))
   WHERE org_id = o;
  INSERT INTO baton.run_step_checkpoints (org_id, id, run_id, step_id, cause, result_ids, recorded_at)
  SELECT o, gen_random_uuid(), s.run_id, s.id, (ARRAY['note', 'result', 'claim', 'resume_note', 'session_ended'])[1 + k % 5],
         ARRAY[gen_random_uuid()], now() - make_interval(mins => k)
    FROM baton.run_steps s CROSS JOIN generate_series(0, 7) k
   WHERE s.org_id = o;
END $more$;
"""

AGED = r"""
-- A checkpoint's version begins at its insert: seven of each step's eight began minutes before the read's moment.
SET session_replication_role = replica;
UPDATE baton.run_step_checkpoints SET sys_from_at = recorded_at;
RESET session_replication_role;
"""

type Read = Callable[[dict[str, Any]], Awaitable[Any]]

runs, checkpoints = SqlRuns(), SqlCheckpoints()


@dataclasses.dataclass(frozen=True)
class Hot:
    """A read as its adapter runs it, the indexes its statements must use and the bound of each one's time."""

    name: str
    read: Read
    uses: frozenset[str]
    limit_ms: float = 50.0


async def second_page(values: dict[str, Any]) -> Any:
    first = await checkpoints.of_step(values["org"], values["step"], PageRequest(limit=3))
    assert first.next_cursor is not None
    return await checkpoints.of_step(
        values["org"], values["step"], PageRequest(limit=3, after=Cursor.decode(first.next_cursor))
    )


HOT = [
    Hot(
        "the runs whose running steps a session runs",
        lambda v: runs.running_of_session(v["org"], v["session"]),
        frozenset({"run_steps_session_ix", "progress_runs_pkey"}),
    ),
    Hot(
        "a step's checkpoints, newest first",
        lambda v: checkpoints.of_step(v["org"], v["step"], PageRequest(limit=50)),
        frozenset({"run_step_checkpoints_step_ix"}),
    ),
    Hot("a step's checkpoints, the next page", second_page, frozenset({"run_step_checkpoints_step_ix"})),
    Hot(
        "a step's checkpoints as of a position",
        lambda v: checkpoints.of_step(v["org"], v["step"], PageRequest(limit=50), moment=v["moment"]),
        frozenset({"run_step_checkpoints_step_ix"}),
    ),
    Hot(
        "the latest checkpoint of each step of 60 runs",
        lambda v: checkpoints.latest_of_steps(v["org"], v["steps"]),
        frozenset({"run_step_checkpoints_step_ix"}),
    ),
    Hot(
        "a run with its steps and inputs",
        lambda v: runs.get(v["org"], v["run"]),
        frozenset({"progress_runs_pkey"}),
    ),
]


@pytest.fixture(scope="module")
def seeded(database_factory: Callable[..., BatonDatabase]) -> tuple[BatonDatabase, dict[str, Any], set[str]]:
    database = database_factory("baton_playbook_plans")

    async def load() -> tuple[dict[str, Any], set[str]]:
        org = await create_organization(database)
        async with database.transaction("baton_app", org.id) as connection:
            await connection.execute(SEED, timeout=600)
            await connection.execute(MORE, timeout=600)
            # The board seed ends its runs done; a session's end stops the steps of unfinished runs only, so these
            # runs are orphaned, as a session's end leaves a run whose steps other sessions still run.
            await connection.execute(
                "UPDATE baton.progress_runs SET state = 'orphaned', ended_at = NULL WHERE org_id = $1", org.id
            )
        async with database.connect() as connection:
            await connection.execute(AGED, timeout=600)
            await connection.execute("VACUUM ANALYZE", timeout=600)
            session = await connection.fetchval(
                "SELECT session_id FROM baton.run_steps WHERE org_id = $1 AND state = 'running' "
                "GROUP BY session_id ORDER BY count(*) DESC, session_id LIMIT 1",
                org.id,
            )
            run = await connection.fetchval(
                "SELECT run_id FROM baton.run_steps WHERE org_id = $1 AND session_id = $2 AND state = 'running' "
                "ORDER BY run_id LIMIT 1",
                org.id,
                session,
            )
            step = await connection.fetchval(
                "SELECT id FROM baton.run_steps WHERE org_id = $1 AND run_id = $2 AND number = 2", org.id, run
            )
            steps = [
                row["id"]
                for row in await connection.fetch(
                    "SELECT s.id FROM baton.run_steps s WHERE s.org_id = $1 AND s.run_id IN "
                    "(SELECT id FROM baton.progress_runs WHERE org_id = $1 ORDER BY id LIMIT 60) ORDER BY s.id",
                    org.id,
                )
            ]
            head = await connection.fetchval(
                "SELECT max(position) FROM baton.journal_transactions WHERE org_id = $1", org.id
            )
            now = await connection.fetchval("SELECT now()")
            large = {
                row["relname"]
                for row in await connection.fetch(
                    "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'baton' AND c.relkind = 'r' AND c.reltuples > $1",
                    LARGE,
                )
            }
        assert isinstance(session, uuid.UUID)
        assert isinstance(run, uuid.UUID)
        assert isinstance(step, uuid.UUID)
        assert head is not None
        assert now is not None
        values = {
            "org": org.id,
            "session": session,
            "run": run,
            "step": step,
            "steps": steps,
            "moment": Resolved(int(head), now, int(head)),
        }
        return values, large

    values, large = database.run(load())
    return database, values, large


@pytest.fixture
async def adapters(seeded: Any) -> AsyncIterator[None]:
    database, _, _ = seeded
    async with slice_of(database, SqlRuns, SqlCheckpoints, TextRepository, pool_size=2):
        yield


def test_the_seed_makes_the_steps_and_their_checkpoints_large(seeded: Any) -> None:
    _, values, large = seeded
    assert {"run_steps", "run_step_checkpoints"} <= large
    assert len(values["steps"]) == 480


async def test_the_reads_find_what_the_seed_holds(seeded: Any, adapters: None) -> None:
    _, values, _ = seeded
    settings = TransactionSettings(values["org"], None, "plans")
    found = await in_unit(settings, lambda: runs.running_of_session(values["org"], values["session"]))
    latest = await in_unit(settings, lambda: checkpoints.latest_of_steps(values["org"], values["steps"]))
    page = await in_unit(settings, lambda: checkpoints.of_step(values["org"], values["step"], PageRequest(limit=50)))
    assert len(found) == 8  # the board seed gives every session eight runs, each with one running step
    assert len(latest) == 480
    assert len(page.items) == 8


@pytest.mark.parametrize("hot", HOT, ids=[hot.name for hot in HOT])
async def test_a_playbook_read_scans_no_large_table_in_any_statement_it_sends(
    seeded: Any, adapters: None, hot: Hot, record_property: Callable[[str, object], None]
) -> None:
    database, values, large = seeded
    settings = TransactionSettings(values["org"], None, "plans")

    async def read() -> Any:
        async with unit_session() as session:
            await without_jit(session)  # as resolve() does for every as_of read
        return await hot.read(values)

    with captured() as sent:
        await in_unit(settings, read, snapshot=True)
    statements = [(sql, arguments) for sql, arguments in sent if sql.lstrip().upper().startswith(("SELECT", "WITH"))]
    assert statements, "the read sent no statement"
    report: list[str] = []
    async with database.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SET LOCAL jit = off")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(values["org"]))
        for sql, arguments in statements:
            await connection.fetch(sql, *arguments)  # warm the cache once: the bound is for a working set in memory
            explained = await connection.fetchval(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {sql}", *arguments)
            plan = json.loads(explained)[0]
            nodes = walk(plan["Plan"])
            scanned = {
                node.get("Relation Name", "")
                for node in nodes
                if node["Node Type"] in {"Seq Scan", "Parallel Seq Scan"}
            }
            indexes = sorted({node["Index Name"] for node in nodes if node.get("Index Name")})
            report.append(f"{plan['Execution Time']:.2f} ms {', '.join(indexes) or 'no index'}")
            described = [
                f"{node['Node Type']} {node.get('Index Name') or node.get('Relation Name') or ''}".strip()
                for node in nodes
            ]
            assert not scanned & large, (sql[:300], described)
            assert plan["Execution Time"] < hot.limit_ms, (plan["Execution Time"], sql[:300], described)
    record_property("statements", " | ".join(report))
    used = {name for line in report for name in line.split(" ms ", 1)[1].split(", ")}
    missing = {wanted for wanted in hot.uses if wanted not in used}
    assert not missing, (missing, report)
