# ruff: noqa: E501
# The seed is SQL, written as the board data set writes it.
"""The reads of past moments (ADR 0036) and the new current reads, as their adapters send them, on a seeded data set
with history: every statement a read runs scans no large table and answers in milliseconds, as baton_app with the
tenant policy on.

The data set is the board's (tests/integration/test_board_query_plans.py: 60 projects, 300 plans, 12,000
milestones, 60,000 work items, 1,500 runs with 12,000 steps) plus 20,000 dependencies, requests and results, a
decision per run and 6,000 step approvals, and ended versions of them as the history triggers write them: each row
has older versions, the latest of which was valid an hour ago, when the state rows had not begun yet. A read as of
that moment reads history only, so the history indexes carry it; the current half still runs, on its own indexes.
Each statement is captured as the adapter sends it (its SQL and arguments) and explained with ``EXPLAIN (ANALYZE,
BUFFERS)`` after one warm run.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine

from baton_server.execution.adapters.persistence.execution import SqlRuns
from baton_server.inbox.adapters.persistence.inbox import SqlRequests
from baton_server.inbox.application.ports import Direction, RequestQuery
from baton_server.journal.adapters.persistence import TextRepository
from baton_server.ledger.adapters.persistence.ledger import SqlResults
from baton_server.ledger.application.ports import ResultQuery
from baton_server.portfolio.adapters.persistence.milestones import SqlMilestones
from baton_server.portfolio.adapters.persistence.portfolio import SqlProjects
from baton_server.portfolio.domain.milestones import MilestoneState
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.positions import Resolved, without_jit
from baton_server.shared.persistence.statements import unit_session
from baton_server.work.adapters.persistence.board import SqlBoardLimits
from baton_server.work.adapters.persistence.work import SqlWorkHistory
from baton_server.work.application.ports import BoardScopeKind, ItemQuery, ItemSort
from packages.server.tests.integration.conftest import BatonDatabase, create_organization
from packages.server.tests.integration.test_board_query_plans import SEED, walk
from packages.server.tests.integration.units import in_unit, slice_of

LARGE = 10_000
"""A table (or a history partition) with more rows than this is large: a sequential scan of it fails the check."""

MORE = r"""
DO $more$
DECLARE
  o uuid := current_setting('baton.org_id')::uuid;
  owner uuid := (SELECT id FROM baton.members WHERE org_id = o ORDER BY created_at, id LIMIT 1);
  people uuid[] := ARRAY(SELECT id FROM baton.members WHERE org_id = o ORDER BY id);
  projects uuid[] := ARRAY(SELECT id FROM baton.projects WHERE org_id = o ORDER BY id);
  items uuid[] := ARRAY(SELECT id FROM baton.work_items WHERE org_id = o ORDER BY human_id);
BEGIN
  INSERT INTO baton.work_item_dependencies (org_id, blocker_id, blocked_id)
  SELECT o, items[g], items[g + 1] FROM generate_series(1, 20000) g;   -- a chain: acyclic
  INSERT INTO baton.requests (org_id, id, kind, project_id, subject_ref, from_member_id, from_trust, to_member_id, text_id,
                              due_at, state)
  SELECT o, gen_random_uuid(), 'question', projects[1 + g % 60],
         CASE WHEN g % 4 = 0 THEN 'item:T-' || lpad((g % 5000)::text, 12, '0') END,
         people[1 + g % 200], 'console', people[1 + (g * 7) % 200], '00000000-0000-4000-8000-0000000000aa',
         now() + interval '1 day',
         CASE WHEN g % 3 = 0 THEN 'answered' ELSE 'open' END
    FROM generate_series(1, 20000) g;
  INSERT INTO baton.decisions (org_id, id, run_id, project_id, question_text_id, options, recommended, mode, approves_step_ids)
  SELECT o, gen_random_uuid(), r.id, r.project_id, '00000000-0000-4000-8000-0000000000aa',
         '[{"letter": "A", "text": "Go"}, {"letter": "B", "text": "Wait"}]'::jsonb, 'A', 'auto',
         ARRAY(SELECT s.id FROM baton.run_steps s WHERE s.org_id = o AND s.run_id = r.id AND s.number = 8)
    FROM baton.progress_runs r WHERE r.org_id = o;
  INSERT INTO baton.approvals (org_id, id, target_kind, target_id, verdict, approver_member_id)
  SELECT o, gen_random_uuid(), 'step', s.id, 'approved', owner FROM baton.run_steps s
   WHERE s.org_id = o AND s.number IN (4, 5, 8) AND s.run_id IN (SELECT id FROM baton.progress_runs WHERE org_id = o ORDER BY id LIMIT 2000);
  INSERT INTO baton.schema_documents (org_id, ref, namespace, kind, name, version, title, document, digest)
  VALUES (o, 'baton:result-kind/report@1', 'baton', 'result-kind', 'report', 1, 'Report', '{}', sha256('{}'::bytea));
  INSERT INTO baton.results (org_id, id, kind, kind_ref, natural_key, source, project_id, item_id, details)
  SELECT o, gen_random_uuid(), 'report', 'baton:result-kind/report@1', 'report:' || g, 'reported', projects[1 + g % 60],
         items[1 + g % 60000], '{}'::jsonb
    FROM generate_series(1, 20000) g;
  UPDATE baton.progress_runs SET plan_id = (SELECT id FROM baton.plans WHERE org_id = o ORDER BY human_id LIMIT 1)
   WHERE org_id = o AND id IN (SELECT id FROM baton.progress_runs WHERE org_id = o ORDER BY id LIMIT 40);
END $more$;
"""

HISTORY = r"""
-- Each plan's first revision, written three days ago (insert-only rows keep the version their insert began).
SET session_replication_role = replica;
INSERT INTO baton.plan_revisions (org_id, plan_id, version, body_text_id, body_sha256, body_changed, reason_text_id,
                                  sys_from_txn, sys_from_at)
SELECT p.org_id, p.id, 1, '00000000-0000-4000-8000-0000000000aa', p.body_sha256, true,
       '00000000-0000-4000-8000-0000000000aa', gen_random_uuid(), now() - interval '3 days'
  FROM baton.plans p;
RESET session_replication_role;
-- Ended versions of every row, as the history triggers write them: version k of n began 2 (n - k + 1) hours ago and
-- ended 2 (n - k) hours ago, so the latest ended now and was the one valid an hour ago.
DO $history$
DECLARE
  t record;
  cols text;
BEGIN
  FOR t IN SELECT * FROM (VALUES ('work_items', 2), ('plans', 40), ('milestones', 2), ('progress_runs', 8),
                                 ('run_steps', 2), ('work_item_dependencies', 1), ('requests', 2), ('decisions', 8),
                                 ('approvals', 2), ('projects', 2)) v (name, versions)
  LOOP
    SELECT string_agg(quote_ident(a.attname), ', ' ORDER BY a.attnum) INTO cols
      FROM pg_catalog.pg_attribute a
     WHERE a.attrelid = ('baton.' || t.name)::regclass AND a.attnum > 0 AND NOT a.attisdropped
       AND a.attname NOT IN ('sys_from_txn', 'sys_from_at');
    EXECUTE format('INSERT INTO baton.%I (%s, sys_from_txn, sys_from_at, sys_to_txn, sys_to_at) '
                   'SELECT %s, gen_random_uuid(), now() - make_interval(hours => 2 * (%s - k + 1)), '
                   'gen_random_uuid(), now() - make_interval(hours => 2 * (%s - k)) '
                   'FROM baton.%I CROSS JOIN generate_series(1, %s) k',
                   t.name || '_history', cols, cols, t.versions, t.versions, t.name, t.versions);
  END LOOP;
END $history$;
"""

type Read = Callable[[dict[str, Any], Resolved], Awaitable[Any]]

work, runs, requests, milestones, projects = SqlWorkHistory(), SqlRuns(), SqlRequests(), SqlMilestones(), SqlProjects()
results = SqlResults()


@dataclasses.dataclass(frozen=True)
class Hot:
    """A read as its adapter runs it, with the bound of each statement's execution time."""

    name: str
    read: Read
    limit_ms: float = 50.0
    uses: frozenset[str] = frozenset()
    """Indexes (or the part of the name each partition's index carries) the read's statements must use, each one."""


def visible(values: dict[str, Any], **filters: Any) -> ItemQuery:
    return ItemQuery(frozenset(values["visible"]), **filters)


HOT = [
    Hot(
        "items as of: a project's page in priority order",
        lambda v, m: work.items(v["org"], visible(v, project_id=v["project"]), PageRequest(limit=50), moment=m),
        uses=frozenset({"work_items_project_ix", "org_id_project_id_sys_to_at"}),
    ),
    Hot(
        "items as of: a project's blocked items",
        lambda v, m: work.items(
            v["org"], visible(v, project_id=v["project"], blocked=True), PageRequest(limit=50), moment=m
        ),
        limit_ms=400,
        uses=frozenset({"work_item_dependencies_history_blocked_id_ix", "work_item_dependencies_blocked_ix"}),
    ),
    Hot(
        # 180,000 candidate rows: planned as hashed subqueries, the blockers filter would read the dependency
        # tables whole; probed per row, it reads the dependencies of each candidate only.
        "items as of: the blocked items of every visible project",
        lambda v, m: work.items(v["org"], visible(v, blocked=True), PageRequest(limit=50), moment=m),
        limit_ms=1000,
        uses=frozenset({"work_item_dependencies_history_blocked_id_ix", "work_item_dependencies_blocked_ix"}),
    ),
    Hot(
        "items as of: a plan's items by update",
        lambda v, m: work.items(
            v["org"], visible(v, plan_id=v["plan"], sort=ItemSort.UPDATED), PageRequest(limit=50), moment=m
        ),
    ),
    Hot("items as of: 50 items by id", lambda v, m: work.many(v["org"], v["items"], moment=m)),
    Hot(
        "board rows as of: a project's board",
        lambda v, m: work.board_rows(
            v["org"], visible(v, project_id=v["project"], done_since=v["since"]), limit=1000, moment=m
        ),
        limit_ms=150,
    ),
    Hot(
        "board rows as of: a plan's board",
        lambda v, m: work.board_rows(v["org"], visible(v, plan_id=v["plan"]), limit=1000, moment=m),
    ),
    Hot(
        "board rows as of: a team's board",
        lambda v, m: work.board_rows(v["org"], visible(v, assignee_team_id=v["team"]), limit=1000, moment=m),
        limit_ms=400,
    ),
    Hot(
        "board rows as of: a person's board",
        lambda v, m: work.board_rows(v["org"], visible(v, assignee_member_id=v["member"]), limit=1000, moment=m),
        limit_ms=400,
    ),
    Hot("a plan as of, by id", lambda v, m: work.plan(v["org"], v["plan"], moment=m)),
    Hot(
        "a plan as of, by human id",
        lambda v, m: work.plan_by_human_id(v["org"], v["plan_human_id"], moment=m),
        uses=frozenset({"plans_history_human_id_ix", "plans_human_uq"}),
    ),
    Hot(
        "board limits as of",
        lambda v, m: work.board_limits(v["org"], BoardScopeKind.PROJECT, v["project"], moment=m),
    ),
    Hot(
        "milestone counts as of: 20 milestones",
        lambda v, m: work.milestone_counts(
            v["org"], v["milestones"], today=dt.date(2026, 12, 22), visible_projects=v["visible"], moment=m
        ),
        uses=frozenset({"work_items_history_milestone_id_ix", "work_items_milestone_ix"}),
    ),
    Hot("a project as of", lambda v, m: projects.get(v["org"], v["project"], moment=m)),
    Hot("a milestone as of", lambda v, m: milestones.get(v["org"], v["milestones"][0], moment=m)),
    Hot(
        "a project's milestones as of",
        lambda v, m: milestones.list(v["org"], v["project"], MilestoneState.OPEN, PageRequest(limit=50), moment=m),
    ),
    Hot(
        "next open milestones of 60 projects as of", lambda v, m: milestones.next_open(v["org"], v["visible"], moment=m)
    ),
    Hot(
        "requests as of: a person's sent",
        lambda v, m: requests.list(
            v["org"], RequestQuery(v["member"], Direction.SENT), PageRequest(limit=50), moment=m
        ),
        uses=frozenset({"requests_history_from_member_id_ix", "requests_from_ix"}),
    ),
    Hot(
        "requests as of: a person's and their teams' received",
        lambda v, m: requests.list(
            v["org"],
            RequestQuery(v["member"], Direction.RECEIVED, team_ids=frozenset({v["team"]})),
            PageRequest(limit=50),
            moment=m,
        ),
        uses=frozenset({"requests_history_addressee_id_ix", "requests_addressee_ix"}),
    ),
    Hot(
        "requests as of: open about a subject",
        lambda v, m: requests.open_about(v["org"], v["subject"], moment=m),
        uses=frozenset({"requests_history_subject_ref_ix", "requests_open_subject_ix"}),
    ),
    Hot(
        "a plan's runs as of",
        lambda v, m: runs.runs_of_plan(v["org"], v["run_plan"], moment=m),
        uses=frozenset(
            {
                "progress_runs_history_plan_id_ix",
                "progress_runs_plan_ix",
                "decisions_history_run_id_ix",
                "approvals_history_target_id_ix",
                "org_id_run_id_sys_to_at",
            }
        ),
    ),
    Hot(
        "open take requests of a person, every project",
        lambda v, m: requests.open_takes_by(v["org"], v["member"], None),
        uses=frozenset({"requests_take_"}),  # either partial take index: the seed has no take requests
    ),
    Hot(
        "open take requests of a person in 60 projects",
        lambda v, m: requests.open_takes_by(v["org"], v["member"], v["visible"]),
        uses=frozenset({"requests_take_requester_ix"}),
    ),
    Hot(
        "results of 50 items (a board page's marks)",
        lambda v, m: results.list(
            v["org"],
            ResultQuery(frozenset(v["visible"]), projectless=False, item_ids=frozenset(v["items"])),
            PageRequest(limit=100),
        ),
        uses=frozenset({"results_item_ix"}),
    ),
]


@pytest.fixture(scope="module")
def seeded(database_factory: Callable[..., BatonDatabase]) -> tuple[BatonDatabase, dict[str, Any], set[str]]:
    database = database_factory("baton_history_plans")

    async def load() -> tuple[dict[str, Any], set[str]]:
        org = await create_organization(database)
        async with database.transaction("baton_app", org.id) as connection:
            await connection.execute(SEED, timeout=600)
            await connection.execute(MORE, timeout=600)
        async with database.connect() as connection:
            await connection.execute(HISTORY, timeout=600)
            await connection.execute("VACUUM ANALYZE", timeout=600)
            values = {
                "org": org.id,
                "visible": [
                    r["id"] for r in await connection.fetch("SELECT id FROM baton.projects WHERE org_id = $1", org.id)
                ],
                "since": dt.datetime.now(dt.UTC) - dt.timedelta(days=14),
                "project": await connection.fetchval(
                    "SELECT project_id FROM baton.work_items WHERE org_id = $1 GROUP BY project_id ORDER BY count(*) DESC LIMIT 1",
                    org.id,
                ),
                "plan": await connection.fetchval(
                    "SELECT plan_id FROM baton.work_items WHERE org_id = $1 AND plan_id IS NOT NULL GROUP BY plan_id "
                    "ORDER BY count(*) DESC LIMIT 1",
                    org.id,
                ),
                "team": await connection.fetchval(
                    "SELECT assignee_team_id FROM baton.work_items WHERE org_id = $1 AND assignee_team_id IS NOT NULL "
                    "GROUP BY assignee_team_id ORDER BY count(*) DESC LIMIT 1",
                    org.id,
                ),
                "member": await connection.fetchval(
                    "SELECT assignee_member_id FROM baton.work_items WHERE org_id = $1 AND assignee_member_id IS NOT NULL "
                    "GROUP BY assignee_member_id ORDER BY count(*) DESC LIMIT 1",
                    org.id,
                ),
                "items": [
                    r["id"]
                    for r in await connection.fetch(
                        "SELECT id FROM baton.work_items WHERE org_id = $1 ORDER BY id LIMIT 50", org.id
                    )
                ],
                "milestones": [
                    r["id"]
                    for r in await connection.fetch(
                        "SELECT id FROM baton.milestones WHERE org_id = $1 ORDER BY id LIMIT 20", org.id
                    )
                ],
                "subject": "item:T-000000000004",
                "run_plan": await connection.fetchval(
                    "SELECT plan_id FROM baton.progress_runs WHERE org_id = $1 AND plan_id IS NOT NULL LIMIT 1", org.id
                ),
            }
            values["plan_human_id"] = await connection.fetchval(
                "SELECT human_id FROM baton.plans WHERE org_id = $1 AND id = $2", org.id, values["plan"]
            )
            head = await connection.fetchval(
                "SELECT max(position) FROM baton.journal_transactions WHERE org_id = $1", org.id
            )
            hour_ago = await connection.fetchval("SELECT now() - interval '1 hour'")
            assert head is not None
            assert hour_ago is not None
            values["moment"] = Resolved(int(head), hour_ago, int(head))
            large = {
                row["relname"]
                for row in await connection.fetch(
                    "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'baton' AND c.relkind = 'r' AND c.reltuples > $1",
                    LARGE,
                )
            }
        return values, large

    values, large = database.run(load())
    return database, values, large


@pytest.fixture
async def adapters(seeded: Any) -> AsyncIterator[None]:
    database, _, _ = seeded
    async with slice_of(
        database,
        SqlWorkHistory,
        SqlBoardLimits,
        SqlRuns,
        SqlRequests,
        SqlMilestones,
        SqlProjects,
        SqlResults,
        TextRepository,
        pool_size=2,
    ):
        yield


@contextmanager
def captured() -> Iterator[list[tuple[str, tuple[Any, ...]]]]:
    """Every statement the block sends, with its arguments, as the asyncpg driver gets them."""
    sent: list[tuple[str, tuple[Any, ...]]] = []

    def record(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
        sent.append((statement, tuple(parameters or ())))

    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield sent
    finally:
        event.remove(Engine, "before_cursor_execute", record)


def test_the_seed_makes_the_history_tables_large(seeded: Any) -> None:
    _, _, large = seeded
    histories = {name.split("_history")[0] for name in large if "_history" in name}
    assert {"work_items", "plans", "milestones", "progress_runs", "run_steps", "requests", "decisions"} <= histories
    assert {"work_item_dependencies", "requests", "results"} <= large


@pytest.mark.parametrize("hot", HOT, ids=[hot.name for hot in HOT])
async def test_a_read_scans_no_large_table_in_any_statement_it_sends(
    seeded: Any, adapters: None, hot: Hot, record_property: Callable[[str, object], None]
) -> None:
    database, values, large = seeded
    settings = TransactionSettings(values["org"], None, "plans")

    async def read() -> Any:
        async with unit_session() as session:
            await without_jit(session)  # as resolve() does for every as_of read
        return await hot.read(values, values["moment"])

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
            document = json.loads(
                await connection.fetchval(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {sql}", *arguments)
            )
            plan = document[0]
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
    record_property("statements", " | ".join(report))  # the junit report carries the numbers
    used = {name for line in report for name in line.split(" ms ", 1)[1].split(", ")}
    missing = {wanted for wanted in hot.uses if not any(wanted in name for name in used)}
    assert not missing, (missing, report)
