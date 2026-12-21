# ruff: noqa: E501
# The hot queries are SQL, written as data-model.md writes them.
"""The hot queries of data-model.md ("Hot queries and their indexes") at the v1 scale of NFR-6, as baton_app with
the tenant policy on: each must use the index the table names, and none may scan a large table.

The data set (nfr6_data.sql: 120,303 sessions, 650,000 claims and 666,666 patterns, 200,000 work items, inbox items
and search documents, 1 million trace edges, 2.5 million journal entries and paths over two months) takes a few
minutes to load, so the suite runs these only with ``BATON_NFR6=1`` (the performance job and this step's evidence).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import and_, literal_column, select
from sqlalchemy.dialects.postgresql import asyncpg as asyncpg_dialect

from baton_server.coordination.adapters.persistence.claims import held_statement
from baton_server.coordination.adapters.persistence.claims_map import touched_statement
from baton_server.coordination.adapters.persistence.models import ClaimModel
from baton_server.execution.adapters.persistence.execution import live_of_members_statement
from baton_server.journal.adapters.persistence.journal import earliest_statement, positioned_keys_statement
from baton_server.journal.application.ports import EntryQuery
from baton_server.shared.persistence.positions import AsOfReader, Resolved

pytestmark = [
    pytest.mark.nfr6,
    pytest.mark.skipif(os.environ.get("BATON_NFR6") != "1", reason="loads the NFR-6 data set: set BATON_NFR6=1"),
]

ORG = "0193f000-0000-7000-8000-00000000000a"
DATA = Path(__file__).with_name("nfr6_data.sql")
LARGE = 10_000
"""A table (or partition) with more rows than this is large: a sequential scan of it fails the check. Empty
partitions of coming months may be scanned: a query bounded only from below cannot prune them."""


@dataclass(frozen=True)
class Hot:
    """A hot query and what its plan must show. ``uses`` holds index names, or for a partitioned index the part
    of the name every partition's index carries (PostgreSQL names them after their columns)."""

    name: str
    sql: str
    uses: frozenset[str]
    limit_ms: float = 50.0
    role: str = "baton_app"
    parameters: tuple[str, ...] = ()
    settings: dict[str, str] = field(default_factory=dict)


CLAIM_CHECK = """
SELECT cp.claim_id, cp.pattern_key, c.mode, c.holder_session_id
  FROM baton.claim_patterns cp
  JOIN baton.claims c ON c.org_id = cp.org_id AND c.id = cp.claim_id
  LEFT JOIN baton.sessions s ON s.org_id = c.org_id AND s.id = c.holder_session_id
  LEFT JOIN baton.handoffs h ON h.org_id = c.org_id AND h.id = c.carried_by_handoff_id
 WHERE cp.org_id = '{org}' AND cp.source_id = '{mono_src}' AND cp.live
   AND cp.prefix_key = ANY ({ancestors})
   AND c.state = 'granted'
   AND CASE WHEN c.carried_by_handoff_id IS NOT NULL THEN h.expires_at
            WHEN c.lease_class = 'member' THEN c.lease_end
            ELSE LEAST(s.lease_end, c.hold_until) END > now()
"""

HOT = [
    Hot(
        "claim check of one path (P2)",
        CLAIM_CHECK.replace("{ancestors}", "ARRAY['', 'src', 'src/m1', 'src/m1/s1', 'src/m1/s1/f921.py']"),
        frozenset({"claim_patterns_candidates_ix", "claims_pkey"}),
    ),
    Hot(
        "claim check of 1,000 paths (P2)",
        CLAIM_CHECK.replace("{ancestors}", "CAST('{anc_1000}' AS text[])"),
        frozenset({"claim_patterns_candidates_ix", "claims_pkey"}),
    ),
    Hot(
        "pattern candidates (P1)",
        """
SELECT cp.claim_id, cp.pattern_key FROM baton.claim_patterns cp
 WHERE cp.org_id = '{org}' AND cp.source_id = '{mono_src}' AND cp.live
   AND (cp.prefix_key = ANY (ARRAY['', 'src', 'src/m1', 'src/m1/s1'])
        OR (cp.prefix_key >= 'src/m1/s1' || '/' AND cp.prefix_key < 'src/m1/s1' || '0'))""",
        frozenset({"claim_patterns_candidates_ix"}),
        limit_ms=10,
    ),
    Hot(
        "waiters of a scope (P8)",
        """
SELECT c.id, c.queued_at FROM baton.claims c
 WHERE c.org_id = '{org}' AND c.scope_key = {mono_scope} AND c.state = 'waiting' ORDER BY c.queued_at, c.id""",
        # at this scale the waiting claims of the organization are few, and the planner may read them by due time
        frozenset({"claims_scope_live_ix", "claims_wait_due_ix"}),
        limit_ms=10,
    ),
    Hot(
        "sweeper: due sessions",
        """
SELECT c.id, c.scope_key FROM baton.sessions s JOIN baton.claims c ON c.org_id = s.org_id AND c.holder_session_id = s.id
 WHERE s.org_id = '{org}' AND s.state <> 'ended' AND s.lease_end <= now()
   AND c.state = 'granted' AND c.carried_by_handoff_id IS NULL
 FOR UPDATE OF c SKIP LOCKED LIMIT 500""",
        frozenset({"sessions_lease_due_ix"}),
        limit_ms=10,
    ),
    Hot(
        "sweeper: maximum hold",
        """
SELECT id, scope_key FROM baton.claims WHERE org_id = '{org}' AND state = 'granted' AND lease_class = 'session'
   AND hold_until <= now() ORDER BY hold_until FOR UPDATE SKIP LOCKED LIMIT 500""",
        frozenset({"claims_hold_due_ix"}),
        limit_ms=10,
    ),
    Hot(
        "sweeper: lock leases",
        """
SELECT id, scope_key FROM baton.claims WHERE org_id = '{org}' AND state = 'granted' AND lease_class = 'member'
   AND lease_end <= now() ORDER BY lease_end FOR UPDATE SKIP LOCKED LIMIT 500""",
        frozenset({"claims_lock_due_ix"}),
        limit_ms=10,
    ),
    Hot(
        "sweeper: parked claim lapse",
        """
SELECT id, scope_key FROM baton.claims WHERE org_id = '{org}' AND state = 'granted' AND lease_class = 'parked'
   AND lease_end <= now() ORDER BY lease_end FOR UPDATE SKIP LOCKED LIMIT 500""",
        # with no parked claim in the data set both of their partial indexes are empty, and the planner takes either
        frozenset({"claims_parked_due_ix", "claims_parked_member_ix"}),
        limit_ms=10,
    ),
    Hot(
        "adoption of parked claims (P16)",
        """
SELECT id, scope FROM baton.claims WHERE org_id = '{org}' AND holder_member_id = '{some_member}'
   AND project_id = '{some_project}' AND state = 'granted' AND lease_class = 'parked'""",
        frozenset({"claims_parked_member_ix"}),
        limit_ms=5,
    ),
    Hot(
        "sweeper: waiters past their wait",
        """
SELECT id, scope_key FROM baton.claims WHERE org_id = '{org}' AND state = 'waiting' AND wait_until <= now()
 ORDER BY wait_until FOR UPDATE SKIP LOCKED LIMIT 500""",
        frozenset({"claims_wait_due_ix"}),
        limit_ms=10,
    ),
    Hot(
        "sweeper: expired handoffs",
        """
SELECT id FROM baton.handoffs WHERE org_id = '{org}' AND state IN ('proposed', 'acknowledged') AND expires_at <= now()
 ORDER BY expires_at FOR UPDATE SKIP LOCKED LIMIT 500""",
        frozenset({"handoffs_expiry_ix"}),
        limit_ms=10,
    ),
    Hot(
        "stale detection",
        """
SELECT id FROM baton.sessions WHERE org_id = '{org}' AND state IN ('active', 'idle') AND liveness = 'heartbeat'
   AND last_heartbeat_at < now() - interval '90 seconds'""",
        frozenset({"sessions_heartbeat_ix"}),
        limit_ms=10,
    ),
    Hot(
        "briefing: Now items",
        """
SELECT id, human_id, title FROM baton.work_items WHERE org_id = '{org}' AND assignee_member_id = '{some_member}'
   AND state NOT IN ('done', 'canceled') AND project_id = '{some_project}' AND bucket = 'now' LIMIT 6""",
        frozenset({"work_items_assignee_ix"}),
        limit_ms=10,
    ),
    Hot(
        "board: a project's open items in priority order (listItems)",
        """
SELECT id, human_id, title FROM baton.work_items WHERE org_id = '{org}' AND project_id = '{some_project}'
   AND state NOT IN ('done', 'canceled') ORDER BY priority_rank, updated_at DESC, id LIMIT 50""",
        frozenset({"work_items_rank_ix"}),
        limit_ms=10,
    ),
    Hot(
        "project item counts",
        """
SELECT count(*) FILTER (WHERE state NOT IN ('done', 'canceled')),
       count(*) FILTER (WHERE state NOT IN ('done', 'canceled') AND bucket = 'now'),
       count(*) FILTER (WHERE state IN ('done'))
  FROM baton.work_items WHERE org_id = '{org}' AND project_id = '{some_project}'""",
        frozenset({"work_items_project_ix"}),
    ),
    Hot(
        "briefing: decisions of seven days",
        """
SELECT id FROM baton.decisions WHERE org_id = '{org}' AND project_id = '{some_project}'
   AND decided_at > now() - interval '7 days' ORDER BY decided_at DESC LIMIT 6""",
        frozenset({"decisions_project_ix"}),
        limit_ms=10,
    ),
    Hot(
        "live board: sessions",
        "SELECT id, member_id, project_id, state FROM baton.sessions WHERE org_id = '{org}' AND state <> 'ended'",
        frozenset(
            {"sessions_lease_due_ix", "sessions_live_project_ix", "sessions_live_member_ix", "sessions_heartbeat_ix"}
        ),
        limit_ms=10,
    ),
    Hot(
        "live board: claims of a session",
        """
SELECT id, kind, mode FROM baton.claims WHERE org_id = '{org}' AND holder_session_id = '{some_session}'
   AND state IN ('granted', 'waiting') ORDER BY id LIMIT 50""",
        frozenset({"claims_session_live_ix"}),
        limit_ms=10,
    ),
    Hot(
        "trace walk, five hops",
        """
WITH RECURSIVE walk(node_type, node_id, depth) AS (
  SELECT 'item'::text, 'n1000'::text, 0
  UNION
  SELECT nx.t, nx.i, w.depth + 1 FROM walk w CROSS JOIN LATERAL (
    SELECT e.to_type AS t, e.to_id AS i FROM baton.trace_edges e
     WHERE e.org_id = '{org}' AND e.from_type = w.node_type AND e.from_id = w.node_id
    UNION ALL
    SELECT e.from_type, e.from_id FROM baton.trace_edges e
     WHERE e.org_id = '{org}' AND e.to_type = w.node_type AND e.to_id = w.node_id) nx
   WHERE w.depth < 5)
SELECT * FROM walk LIMIT 200""",
        frozenset({"trace_edges_uq", "trace_edges_to_ix"}),
        limit_ms=20,
    ),
    Hot(
        "inbox",
        """
SELECT id, kind, summary FROM baton.inbox_items WHERE org_id = '{org}' AND member_id = '{some_member}' AND done_at IS NULL
 ORDER BY created_at DESC LIMIT 50""",
        frozenset({"inbox_items_open_ix"}),
        limit_ms=10,
    ),
    Hot(
        "search inside baton_search_documents (search role)",
        """
SELECT d.kind, d.record_id FROM baton.search_documents d, websearch_to_tsquery('simple', baton.baton_immutable_unaccent('exportacion refund')) q
 WHERE d.org_id = '{org}' AND d.tsv @@ q ORDER BY ts_rank_cd(d.tsv, q) DESC LIMIT 20""",
        frozenset({"search_documents_tsv_gin"}),
        role="baton_search",
        limit_ms=200,
    ),
    Hot(
        "journal by path",
        """
SELECT p.chain_id, p.seq FROM baton.journal_paths p
 WHERE p.org_id = '{org}' AND p.source_id = '{mono_src}'
   AND (p.path_key = ANY (ARRAY['', 'src', 'src/m1', 'src/m1/s1', 'src/m1/s1/f100.py'])
        OR (p.path_key >= 'src/m1/s1/f100.py' || '/' AND p.path_key < 'src/m1/s1/f100.py' || '0'))
   AND p.recorded_at > now() - interval '7 days'""",
        frozenset({"source_id_path_key"}),
        limit_ms=20,
    ),
    Hot(
        "journal path substring (search role)",
        """
SELECT p.recorded_at, p.path FROM baton.journal_paths p
 WHERE p.org_id = '{org}' AND p.source_id = '{mono_src}' AND p.path_key LIKE '%f100.py%'
   AND p.recorded_at >= now() - interval '30 days' ORDER BY p.recorded_at DESC LIMIT 50""",
        frozenset({"path_key_idx"}),
        role="baton_search",
        limit_ms=250,
    ),
    Hot(
        "journal verify, 10,000 entries",
        """
SELECT seq, hash, prev_hash FROM baton.journal_entries
 WHERE org_id = '{org}' AND chain_id = '{some_chain}' AND seq BETWEEN 1 AND 10000 ORDER BY seq""",
        frozenset({"pkey"}),
        limit_ms=60,
    ),
    Hot(
        "journal by session",
        """
SELECT id, type FROM baton.journal_entries WHERE org_id = '{org}' AND session_id = '{some_session}'
 ORDER BY recorded_at DESC LIMIT 50""",
        frozenset({"session"}),
        limit_ms=20,
    ),
    Hot(
        "calibration",
        """
SELECT estimate_minutes, actual_active_minutes FROM baton.progress_runs
 WHERE org_id = '{org}' AND project_id = '{some_project}' AND kind_of_work = 'backend' AND state = 'done'
 ORDER BY ended_at DESC LIMIT 20""",
        frozenset({"progress_runs_calibration_ix"}),
        limit_ms=10,
    ),
    Hot(
        "live stream read",
        "SELECT id, event FROM baton.live_events WHERE org_id = '{org}' AND id > {live_from} ORDER BY id LIMIT 500",
        frozenset({"live_events_pkey", "live_events_org_ix"}),
        limit_ms=10,
    ),
    Hot(
        "cleanup of terminal claims",
        """
SELECT ctid FROM baton.claims WHERE ended_at < now() - interval '29 days' ORDER BY ended_at LIMIT 5000""",
        frozenset({"claims_ended_ix"}),
        limit_ms=50,
    ),
    Hot(
        "cleanup of live events",
        """
SELECT ctid FROM baton.live_events WHERE created_at < now() - interval '1 hour' ORDER BY created_at LIMIT 5000""",
        frozenset({"live_events_age_ix"}),
        limit_ms=50,
    ),
]


@dataclass(frozen=True)
class Built:
    """A hot query as its adapter builds it (a SQLAlchemy statement of the loaded data's values), and what its plan
    must show, as :class:`Hot`."""

    name: str
    statement: Callable[[dict[str, Any]], Any]
    uses: frozenset[str]
    limit_ms: float = 50.0
    before: Callable[[dict[str, Any]], Any] | None = None
    """A statement run first, whose row the statement reads as ``values["before"]`` (a read in two statements)."""


def _entry_window(values: dict[str, Any], deep: bool) -> tuple[Any, dt.datetime]:
    return (values["deep_after"] if deep else None), (values["deep_at"] if deep else values["head_at"])


def entry_times(
    query: Callable[[dict[str, Any]], EntryQuery], *, deep: bool = False
) -> Callable[[dict[str, Any]], Any]:
    """The first statement of a position-ordered journal page (51 keys: a page of 50 and the next one), its first
    look back of an hour: the earliest of the newest entries; ``deep`` starts after an entry 50,000 positions below
    the head."""

    def build(values: dict[str, Any]) -> Any:
        after, upper = _entry_window(values, deep)
        return earliest_statement(
            values["org_id"],
            query(values),
            51,
            after=after,
            as_of=None,
            upper=upper,
            since=upper - dt.timedelta(hours=1),
        )

    return build


def entry_keys(query: Callable[[dict[str, Any]], EntryQuery], *, deep: bool = False) -> Callable[[dict[str, Any]], Any]:
    """The second statement: the page's keys by position, from 30 seconds before the earliest time the first
    answered (``values["before"]``, the first statement's row)."""

    def build(values: dict[str, Any]) -> Any:
        after, upper = _entry_window(values, deep)
        earliest = values["before"][0]
        return positioned_keys_statement(
            values["org_id"],
            query(values),
            51,
            after=after,
            as_of=None,
            upper=upper,
            floor=earliest - dt.timedelta(seconds=30),
        )

    return build


def journal_page(
    name: str, query: Callable[[dict[str, Any]], EntryQuery], uses: frozenset[str], *, deep: bool = False
) -> list[Built]:
    """The two statements of a position-ordered page, each measured."""
    return [
        Built(f"{name}: the newest times", entry_times(query, deep=deep), uses, limit_ms=30),
        Built(
            f"{name}: the keys by position",
            entry_keys(query, deep=deep),
            uses,
            limit_ms=30,
            before=entry_times(query, deep=deep),
        ),
    ]


def waiters_as_of(values: dict[str, Any]) -> Any:
    """The waiting claims of the monorepo's scope as of a past position, as ``ClaimHistory.queue`` reads them."""
    moment = values["moment"]
    rows = (
        AsOfReader(None)  # type: ignore[arg-type] - the statement is only built here
        .union(
            ClaimModel,
            moment,
            lambda t: and_(
                t.c.org_id == values["org_id"],
                t.c.scope_key == int(values["mono_scope"]),
                t.c.state == literal_column("'waiting'"),
            ),
        )
        .subquery("as_of")
    )
    return select(rows).order_by(rows.c.queued_at, rows.c.id)


def claims_of_project_as_of(values: dict[str, Any]) -> Any:
    """A page of the monorepo project's live path claims as of a past position (the claims map as of a moment)."""
    moment = values["moment"]
    rows = (
        AsOfReader(None)  # type: ignore[arg-type] - the statement is only built here
        .union(
            ClaimModel,
            moment,
            lambda t: and_(
                t.c.org_id == values["org_id"],
                t.c.project_id == values["mono_project"],
                t.c.source_id == values["mono_source"],
                t.c.kind == "path",
                t.c.state.in_(["granted", "waiting"]),
            ),
        )
        .subquery("as_of")
    )
    return select(rows).order_by(rows.c.requested_at.desc(), rows.c.id).limit(501)


BUILT = [
    Built(
        "team view: granted claims of 20 people",
        lambda values: held_statement(values["org_id"], values["people"]),
        frozenset({"claims_member_live_ix"}),
        limit_ms=20,
    ),
    Built(
        "team view: live sessions of 20 people",
        lambda values: live_of_members_statement(values["org_id"], values["people"]),
        # the live sessions are a few hundred: the planner may read them all on another partial index of live ones
        frozenset({"sessions_live_member_ix", "sessions_lease_due_ix", "sessions_live_project_ix"}),
        limit_ms=10,
    ),
    Built(
        "claims map: journaled paths of a source, 4 levels from the root",
        lambda values: touched_statement(
            values["org_id"],
            values["mono_project"],
            values["mono_source"],
            under_key="",
            levels=4,
            since=values["now"] - dt.timedelta(days=30),
            until=None,
            recent_since=values["now"] - dt.timedelta(days=1),
            limit=5000,
        ),
        frozenset({"source_id_path_key"}),
        limit_ms=400,
    ),
    Built(
        "claims map: journaled paths under a folder, 3 levels",
        lambda values: touched_statement(
            values["org_id"],
            values["mono_project"],
            values["mono_source"],
            under_key="src/m1",
            levels=3,
            since=values["now"] - dt.timedelta(days=30),
            until=None,
            recent_since=values["now"] - dt.timedelta(days=1),
            limit=5000,
        ),
        frozenset({"source_id_path_key"}),
        limit_ms=50,
    ),
    Built(
        "claims map as of: a project's live path claims",
        claims_of_project_as_of,
        frozenset({"claims_as_of_ix", "claims_project_live_ix", "claims_history_project_id_ix"}),
        limit_ms=100,
    ),
    Built(
        "claim queue as of: a scope's waiters",
        waiters_as_of,
        frozenset({"claims_scope_live_ix", "claims_history_scope_ix"}),
        limit_ms=20,
    ),
    *journal_page(
        "journal by position: a project's newest page",
        lambda values: EntryQuery(project_id=values["mono_project"]),
        frozenset({"project_id_recorded_at"}),
    ),
    *journal_page(
        "journal by position: a project's page 50,000 positions down",
        lambda values: EntryQuery(project_id=values["mono_project"]),
        frozenset({"project_id_recorded_at"}),
        deep=True,
    ),
    *journal_page(
        "journal by position: a session's newest page",
        lambda values: EntryQuery(session_id=values["session_id"]),
        frozenset({"session_id_recorded_at"}),
    ),
    *journal_page(
        "journal by position: a reader of 60 projects and their own entries",
        lambda values: EntryQuery(readable_projects=frozenset(values["projects"]), readable_member=values["member_id"]),
        frozenset({"project_id_recorded_at", "member_id_recorded_at", "recorded_at_idx"}),
    ),
    *journal_page(
        "journal by position: the whole organization's newest page",
        lambda values: EntryQuery(),
        frozenset({"recorded_at_idx", "pkey", "project_id_recorded_at", "type_recorded_at"}),
    ),
]


def walk(node: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = [node]
    for child in node.get("Plans", []):
        nodes.extend(walk(child))
    return nodes


@pytest.fixture(scope="module")
def nfr6(database_factory: Any) -> Any:
    database = database_factory("baton_nfr6")

    async def load() -> tuple[set[str], dict[str, Any]]:
        async with database.connect() as connection:
            await connection.execute(DATA.read_text(encoding="utf-8"), timeout=1800)
            await connection.execute("VACUUM ANALYZE", timeout=1800)
            mono = await connection.fetchrow(
                "SELECT source_id::text AS mono_src FROM baton.claims WHERE org_id = $1 AND state IN ('granted', 'waiting') "
                "GROUP BY source_id ORDER BY count(*) DESC LIMIT 1",
                ORG,
            )
            session = await connection.fetchrow(
                "SELECT id::text AS some_session, member_id::text AS some_member, project_id::text AS some_project "
                "FROM baton.sessions WHERE org_id = $1 AND state = 'active' ORDER BY id OFFSET 7 LIMIT 1",
                ORG,
            )
            scope = await connection.fetchval(
                "SELECT hashtextextended('baton:claim-scope:' || $1 || ':path:' || $2, 0)", ORG, mono["mono_src"]
            )
            chain = await connection.fetchval(
                "SELECT chain_id::text FROM baton.journal_heads WHERE org_id = $1 ORDER BY seq DESC LIMIT 1", ORG
            )
            ancestors = await connection.fetchval(
                """SELECT array_agg(DISTINCT a) FROM (
                     SELECT '' AS a UNION ALL
                     SELECT array_to_string((string_to_array(p, '/'))[1:i], '/')
                       FROM (SELECT 'src/m' || (g % 40) || '/s' || (g % 23) || '/f' || g || '.py' AS p FROM generate_series(1, 20000, 40) g
                             UNION ALL SELECT 'src/m' || (g % 40) || '/new/f' || g || '.py' FROM generate_series(1, 500) g) x,
                            generate_series(1, cardinality(string_to_array(p, '/'))) i) y"""
            )
            live_from = await connection.fetchval(
                "SELECT min(id) + 49000 FROM baton.live_events WHERE org_id = $1", ORG
            )
            people = [
                row["id"]
                for row in await connection.fetch(
                    "SELECT id FROM baton.members WHERE org_id = $1 ORDER BY id LIMIT 20", ORG
                )
            ]
            projects = [
                row["id"] for row in await connection.fetch("SELECT id FROM baton.projects WHERE org_id = $1", ORG)
            ]
            mono_project = await connection.fetchval(
                "SELECT project_id FROM baton.source_bindings WHERE org_id = $1 AND source_id = $2 LIMIT 1",
                ORG,
                uuid.UUID(mono["mono_src"]),
            )
            head = await connection.fetchrow(
                "SELECT position, committed_at FROM baton.journal_transactions WHERE org_id = $1 "
                "ORDER BY position DESC LIMIT 1",
                ORG,
            )
            deep = await connection.fetchrow(  # an entry of the monorepo's project 50,000 positions below the head
                "SELECT t.position, t.committed_at, e.chain_id, e.seq FROM baton.journal_transactions t "
                "JOIN baton.journal_entries e ON e.org_id = t.org_id AND e.txn_id = t.txn_id "
                "WHERE t.org_id = $1 AND e.project_id = $2 AND t.position <= $3 ORDER BY t.position DESC LIMIT 1",
                ORG,
                mono_project,
                int(head["position"]) - 50000,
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
        return large, {
            "org": ORG,
            **dict(mono),
            **dict(session),
            "mono_scope": str(scope),
            "some_chain": chain,
            "anc_1000": "{" + ",".join(f'"{a}"' for a in ancestors) + "}",
            "live_from": str(live_from),
            "org_id": uuid.UUID(ORG),
            "people": people,
            "projects": projects,
            "member_id": uuid.UUID(session["some_member"]),
            "session_id": uuid.UUID(session["some_session"]),
            "mono_project": mono_project,
            "mono_source": uuid.UUID(mono["mono_src"]),
            "head_at": head["committed_at"],
            "deep_at": deep["committed_at"],
            "deep_after": (int(deep["position"]), deep["chain_id"], int(deep["seq"])),
            "moment": Resolved(int(deep["position"]), deep["committed_at"], int(head["position"])),
            "now": now,
        }

    large, values = database.run(load())
    return database, values, large


@pytest.mark.parametrize("hot", HOT, ids=[hot.name for hot in HOT])
async def test_a_hot_query_uses_its_index_and_scans_no_large_table(
    nfr6: Any, hot: Hot, record_property: Callable[[str, object], None]
) -> None:
    database, values, large = nfr6
    sql = hot.sql.format(**values)
    async with database.connect() as connection, connection.transaction():
        await connection.execute(f"SET LOCAL ROLE {hot.role}")
        await connection.execute("SET LOCAL jit = off")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", ORG)
        await connection.fetch(sql)  # warm the cache once: the bounds are for a working set in memory
        document = json.loads(await connection.fetchval(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {sql}"))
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
    assert any(any(wanted in name for name in indexes) for wanted in hot.uses), described
    assert not scanned & large, described
    assert plan["Execution Time"] < hot.limit_ms, (plan["Execution Time"], described)


def plan_lines(node: dict[str, Any], depth: int = 0) -> str:
    """The plan as indented lines with each node's rows, loops, time and conditions (for the junit report)."""
    conditions = " ".join(f"[{key}: {node[key]}]" for key in ("Index Cond", "Filter", "Hash Cond") if key in node)
    line = (
        f"{'  ' * depth}{node['Node Type']} {node.get('Index Name') or node.get('Relation Name') or ''} "
        f"rows={node.get('Actual Rows')} loops={node.get('Actual Loops')} ms={node.get('Actual Total Time')} {conditions}"
    )
    return "\n".join([line, *(plan_lines(child, depth + 1) for child in node.get("Plans", []))])


def compiled(statement: Any) -> tuple[str, list[Any]]:
    """The statement as the adapter sends it through asyncpg: its SQL and positional arguments."""
    query = statement.compile(dialect=asyncpg_dialect.dialect(), compile_kwargs={"render_postcompile": True})
    positions = getattr(query, "positiontup", None) or []
    return str(query), [query.params[name] for name in positions]


@pytest.mark.parametrize("hot", BUILT, ids=[hot.name for hot in BUILT])
async def test_a_hot_read_as_its_adapter_builds_it_uses_its_index_and_scans_no_large_table(
    nfr6: Any, hot: Built, record_property: Callable[[str, object], None]
) -> None:
    database, values, large = nfr6
    async with database.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SET LOCAL jit = off")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", ORG)
        if hot.before is not None:
            first, first_arguments = compiled(hot.before(values))
            values = {**values, "before": await connection.fetchrow(first, *first_arguments)}
        sql, arguments = compiled(hot.statement(values))
        await connection.fetch(sql, *arguments)  # warm the cache once: the bounds are for a working set in memory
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
    record_property("indexes", ", ".join(sorted(name for name in indexes if name)))
    record_property("plan", plan_lines(plan["Plan"]))
    assert any(any(wanted in name for name in indexes) for wanted in hot.uses), described
    assert not scanned & large, described
    assert plan["Execution Time"] < hot.limit_ms, (plan["Execution Time"], described)
