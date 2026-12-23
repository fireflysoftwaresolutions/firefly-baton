# ruff: noqa: E501
# The seed is SQL, written as one bulk load writes it.
"""The statements of state verification on a seeded journal, as its adapters send them: the fold reads one page of
subjects on ``journal_entries_subject_ix`` (a project's, or those of no project, on
``journal_entries_project_subject_ix``) and their transactions by ``(org_id, txn_id)``, the state reads a page of
claims and their history by key (a project's on ``claims_project_id_ix``), each half of its as_of read stopping at
the page's limit, and no statement scans the journal, the claims or their history, as baton_app with the tenant
policy on.

The seed: 20,000 claims, each granted in one transaction and released in the next (so each has a current row and a
history row), 8,000 of them in the organization's project, 10,000 in another and 2,000 in none, and 20,000 entries of
another subject type, in 60,000 transactions of the last day; it is kept small because the Docker disk is shared.
The first two pages of each statement are explained (the second after the first's cursor), each after one warm run:
as planned, for its time, and with ``enable_seqscan`` and ``enable_bitmapscan`` off, where a sequential scan left on
the journal or the claims means the statement has no index path, so it would read the whole table at any size; there
every journal read walks its subject index and every claims read the claims' key or a project index, and a state page
reads at most its limit of each half: before each half had its own limit, a page read every claim after its start
and sorted them (20,000 for the organization's first page). The plans are asserted; their times are only reported,
since a run time depends on the machine (at this size the planner may still choose to scan a table that small)."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.journal.adapters.persistence import JournalRepository, SqlPositions, SqlStateFold, SqlVerifiedState
from baton_server.journal.domain.state import NO_PROJECT
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.test_history_query_plans import captured, walk
from packages.server.tests.integration.units import in_unit, slice_of

CLAIMS = 20_000
OTHER = 20_000
OTHER_PROJECT = uuid.UUID("0193f000-0000-7000-8000-0000000000b2")
"""The project of half the seeded claims (every odd one): another project of the organization, with no row of its own."""
TABLES = ("journal_entries", "journal_transactions", "claims", "claims_history", "claim_patterns")

SEED = """
CREATE TEMP TABLE seed_tx (g integer, position bigint, txn_id uuid, committed_at timestamptz) ON COMMIT DROP;
INSERT INTO seed_tx
SELECT g, $3::bigint + g, md5('tx' || $1::uuid::text || g)::uuid, now() - make_interval(secs => ($5 - g))
FROM generate_series(1, $5) g;
INSERT INTO baton.journal_transactions (org_id, position, txn_id, committed_at)
SELECT $1, position, txn_id, committed_at FROM seed_tx;
INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, project_id,
                                   trust, txn_id, payload, prev_hash, hash)
SELECT $1, $2, $4 + t.g, t.committed_at - interval '1 second', md5('entry' || t.g)::uuid,
       CASE WHEN t.g > 2 * $6 THEN 'tool.recorded' WHEN t.g % 2 = 1 THEN 'claim.granted' ELSE 'claim.released' END,
       CASE WHEN t.g > 2 * $6 THEN 'session' ELSE 'claim' END,
       CASE WHEN t.g > 2 * $6 THEN md5('session' || t.g)::uuid::text ELSE md5('claim' || ((t.g + 1) / 2))::uuid::text END,
       CASE WHEN t.g > 2 * $6 THEN $7::uuid WHEN ((t.g + 1) / 2) % 10 = 0 THEN NULL WHEN ((t.g + 1) / 2) % 2 = 0 THEN $7::uuid ELSE $9::uuid END, 'system', t.txn_id,
       CASE WHEN t.g > 2 * $6 THEN '{}'::jsonb ELSE jsonb_build_object('after', jsonb_build_object(
         'state', CASE WHEN t.g % 2 = 1 THEN 'granted' ELSE 'released' END,
         'mode', 'exclusive', 'lease_class', 'session', 'holder_session', md5('seed-session')::uuid::text,
         'holder_member', $8::uuid::text,
         'fencing_token', CASE WHEN t.g % 2 = 1 THEN (t.g + 1) / 2 END,
         'resource_key', 'named:report:' || ((t.g + 1) / 2), 'carried_by', NULL, 'parked_from_handoff', NULL,
         'ended_reason', CASE WHEN t.g % 2 = 0 THEN 'released' END, 'successor', NULL,
         'version', CASE WHEN t.g % 2 = 1 THEN 1 ELSE 2 END)) END,
       decode(md5('p' || t.g) || md5('q' || t.g), 'hex'), decode(md5('h' || t.g) || md5('i' || t.g), 'hex')
FROM seed_tx t;
INSERT INTO baton.claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id,
                          holder_member_id, mode, state,
                          named_key, created_via, requested_at, granted_at, ended_at, ended_reason, version,
                          sys_from_txn, sys_from_at)
SELECT $1, md5('claim' || k)::uuid, 'named', 'named:report:' || k,
       hashtextextended('baton:claim-scope:' || $1::uuid::text || ':named:report:' || k, 0),
       CASE WHEN k % 10 = 0 THEN NULL WHEN k % 2 = 0 THEN $7::uuid ELSE $9::uuid END, 'session', md5('seed-session')::uuid, $8, 'exclusive',
       'released', 'report:' || k, 'api', g.committed_at, g.committed_at, r.committed_at, 'released', 2,
       r.txn_id, r.committed_at - interval '1 second'
FROM generate_series(1, $6) k JOIN seed_tx g ON g.g = 2 * k - 1 JOIN seed_tx r ON r.g = 2 * k;
INSERT INTO baton.claims_history (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id,
                                  holder_member_id, mode,
                                  state, named_key, created_via, requested_at, granted_at, fencing_token, version,
                                  branch_scope, branch_key, enforcement, auto, sys_from_txn, sys_from_at, sys_to_txn,
                                  sys_to_at)
SELECT $1, md5('claim' || k)::uuid, 'named', 'named:report:' || k,
       hashtextextended('baton:claim-scope:' || $1::uuid::text || ':named:report:' || k, 0),
       CASE WHEN k % 10 = 0 THEN NULL WHEN k % 2 = 0 THEN $7::uuid ELSE $9::uuid END, 'session', md5('seed-session')::uuid, $8, 'exclusive',
       'granted', 'report:' || k, 'api', g.committed_at, g.committed_at, k, 1, '**', '**', 'enforced', false,
       g.txn_id, g.committed_at - interval '1 second', r.txn_id, r.committed_at - interval '1 second'
FROM generate_series(1, $6) k JOIN seed_tx g ON g.g = 2 * k - 1 JOIN seed_tx r ON r.g = 2 * k;
"""


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlStateFold, SqlVerifiedState, SqlPositions, JournalRepository, pool_size=2) as started:
        yield started


async def seeded(baton: Any, org: Any) -> None:
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")  # a bulk seed, as a restore loads
        chain = await connection.fetchval(
            "INSERT INTO baton.journal_chains (org_id, id, kind, project_id) VALUES ($1, gen_random_uuid(), "
            "'project', $2) RETURNING id",
            org.id,
            org.project_id,
        )
        # The seeded positions are reserved on the position sequence first, so every later commit on this shared
        # database (a server started by another test included) draws a position past them.
        base = await connection.fetchval(
            "SELECT greatest(coalesce(max(position), 0), (SELECT last_value FROM baton.journal_position_seq)) "
            "FROM baton.journal_transactions"
        )
        await connection.execute("SELECT setval('baton.journal_position_seq', $1)", base + 2 * CLAIMS + OTHER)
        statements = [part for part in SEED.split(";\n") if part.strip()]
        values = (org.id, chain, base, 0, 2 * CLAIMS + OTHER, CLAIMS, org.project_id, org.member_id, OTHER_PROJECT)
        for statement in statements:
            used = sorted({int(n) for n in re.findall(r"\$(\d+)", statement)})
            await connection.execute(_renumber(statement, used), *(values[n - 1] for n in used))
    async with baton.connect() as connection:
        await connection.execute(
            "ANALYZE baton.journal_entries, baton.journal_transactions, baton.claims, baton.claims_history"
        )


def _renumber(statement: str, used: list[int]) -> str:
    """asyncpg binds $1…$n in order: a statement that uses a subset of the seed's values gets them renumbered."""
    mapping = {old: new for new, old in enumerate(used, start=1)}
    return re.sub(r"\$(\d+)", lambda match: f"${mapping[int(match.group(1))]}", statement)


SUBJECT_INDEX = re.compile(r"^journal_entries(_subject_ix|_y\d{4}m\d{2}_org_id_subject_type_subject_id_rec_idx)$")
"""``journal_entries_subject_ix``, or its index on a monthly partition, as PostgreSQL names it."""
PROJECT_SUBJECT_INDEX = re.compile(r"^journal_entries_project_subject_ix(_y\d{4}m\d{2})?$")
"""``journal_entries_project_subject_ix`` (0052), or its index on a monthly partition, as the migration names it."""
CLAIMS_TABLE = re.compile(r"\bbaton\.claims\b")
"""A statement that reads ``claims`` itself (not ``claims_history`` or ``claim_patterns`` alone)."""
LIMIT = 500


@dataclass(frozen=True)
class Plan:
    """A statement's plan as the planner chose it (``planned``, for its time) and with sequential and bitmap scans
    off (``forced``): only index scans are left, so a scan the statement cannot stop early reads every row it
    filters, whatever the table's size."""

    sql: str
    planned: list[dict[str, Any]]
    forced: list[dict[str, Any]]
    line: str

    @property
    def indexes(self) -> set[str]:
        return {node["Index Name"] for node in self.forced if node.get("Index Name")}

    def described(self) -> list[str]:
        return [f"{n['Node Type']} {n.get('Index Name') or n.get('Relation Name') or ''}" for n in self.forced]


def scanned(nodes: list[dict[str, Any]]) -> set[str]:
    """The journal and claim tables (or their partitions) a plan reads with a sequential scan."""
    seq = {node.get("Relation Name", "") for node in nodes if node["Node Type"] in {"Seq Scan", "Parallel Seq Scan"}}
    return {name for name in seq if name.startswith(TABLES)}


def read_from(nodes: list[dict[str, Any]], table: str) -> int:
    """The rows a plan's scans of ``table`` and its history (partitions included) produce, every loop counted."""
    return sum(
        int(node.get("Actual Rows", 0)) * int(node.get("Actual Loops", 1))
        for node in nodes
        if "Scan" in node["Node Type"]
        and re.match(rf"^{table}(_history(_y\d{{4}}m\d{{2}})?)?$", node.get("Relation Name", ""))
    )


def claims_read(nodes: list[dict[str, Any]]) -> int:
    return read_from(nodes, "claims")


async def explained(connection: Any, sql: str, arguments: tuple[Any, ...]) -> dict[str, Any]:
    document = await connection.fetchval(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {sql}", *arguments)
    return json.loads(document)[0]


async def plans(baton: Any, org_id: uuid.UUID, sent: list[tuple[str, tuple[Any, ...]]]) -> list[Plan]:
    """The plan of each read the adapters sent, after one warm run, as baton_app with the tenant policy on."""
    found: list[Plan] = []
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SET LOCAL jit = off")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(org_id))
        for sql, arguments in sent:
            if not sql.lstrip().upper().startswith(("SELECT", "WITH")):
                continue
            await connection.fetch(sql, *arguments)
            planned = await explained(connection, sql, arguments)
            await connection.execute("SET LOCAL enable_seqscan = off")
            await connection.execute("SET LOCAL enable_bitmapscan = off")
            forced = await explained(connection, sql, arguments)
            await connection.execute("SET LOCAL enable_seqscan = on")
            await connection.execute("SET LOCAL enable_bitmapscan = on")
            nodes = walk(forced["Plan"])
            indexes = ", ".join(sorted({node["Index Name"] for node in nodes if node.get("Index Name")}))
            line = f"{planned['Execution Time']:.2f} ms planned, {forced['Execution Time']:.2f} ms on {indexes}"
            found.append(Plan(sql, walk(planned["Plan"]), nodes, line))
    return found


async def test_the_claims_pages_read_on_indexes_and_scan_no_large_table(
    context: ApplicationContext, baton: Any, organization: Any, record_property: Callable[[str, object], None]
) -> None:
    await seeded(baton, organization)
    fold, state, positions = SqlStateFold(), SqlVerifiedState(), SqlPositions()
    settings = TransactionSettings(organization.id, organization.member_id, "state-verification-plans")

    async def two_pages() -> tuple[int, int]:
        moment = await positions.resolve(organization.id, await positions.head(organization.id))
        first, cursor = await fold.folded(organization.id, "claim", moment, project_id=None, after=None, limit=LIMIT)
        second, _ = await fold.folded(organization.id, "claim", moment, project_id=None, after=cursor, limit=LIMIT)
        rows = await state.stated(organization.id, "claim", moment, project_id=None, after=None, limit=LIMIT)
        more = await state.stated(
            organization.id, "claim", moment, project_id=None, after=rows[-1].subject, limit=LIMIT
        )
        assert [f.subject for f in first] == [r.subject for r in rows]  # one order on both sides
        assert [f.subject for f in second] == [r.subject for r in more]
        return len(first) + len(second), len(rows) + len(more)

    with captured() as sent:
        counted = await in_unit(settings, two_pages, read_only=True, snapshot=True)

    assert counted == (2 * LIMIT, 2 * LIMIT)
    found = await plans(baton, organization.id, sent)
    for plan in found:
        assert not scanned(plan.forced), (plan.sql[:400], plan.described())
        if "journal_entries" in plan.sql:
            assert any(SUBJECT_INDEX.match(name) for name in plan.indexes), (plan.sql[:400], plan.indexes)
        if CLAIMS_TABLE.search(plan.sql):
            assert {"claims_pkey", "claims_as_of_ix"} & plan.indexes, (plan.sql[:400], plan.indexes)
            # each half of the as_of read stops at the page's limit: a page never reads the claims after it
            assert claims_read(plan.forced) <= 2 * LIMIT, (plan.sql[:400], claims_read(plan.forced))
    record_property("statements", " | ".join(plan.line for plan in found))
    print("\n".join(plan.line for plan in found))  # noqa: T201 - the numbers for the report


async def test_a_page_narrowed_to_a_project_or_to_no_project_is_a_full_page_of_its_subjects_on_its_indexes(
    context: ApplicationContext, baton: Any, organization: Any, record_property: Callable[[str, object], None]
) -> None:
    await seeded(baton, organization)
    fold, state, positions = SqlStateFold(), SqlVerifiedState(), SqlPositions()
    settings = TransactionSettings(organization.id, organization.member_id, "state-verification-plans")

    async def pages() -> dict[uuid.UUID, tuple[list[str], str | None, list[str]]]:
        moment = await positions.resolve(organization.id, await positions.head(organization.id))
        found = {}
        for project in (OTHER_PROJECT, NO_PROJECT):
            folded, cursor = await fold.folded(
                organization.id, "claim", moment, project_id=project, after=None, limit=LIMIT
            )
            rows = await state.stated(organization.id, "claim", moment, project_id=project, after=None, limit=LIMIT)
            found[project] = ([f.subject for f in folded], cursor, [r.subject for r in rows])
        return found

    with captured() as sent:
        found = await in_unit(settings, pages, read_only=True, snapshot=True)

    for project, (folded, cursor, stated) in found.items():
        assert (len(folded), cursor) == (LIMIT, folded[-1]), project  # a full page: the walk goes on after its last
        assert folded == stated, project  # the same subjects, in one order, on both sides
    assert not set(found[OTHER_PROJECT][0]) & set(found[NO_PROJECT][0])
    explained_plans = await plans(baton, organization.id, sent)
    for plan in explained_plans:
        assert not scanned(plan.forced), (plan.sql[:400], plan.described())
        if plan.sql.lstrip().upper().startswith("WITH RECURSIVE"):  # the project's subjects, one probe each
            assert any(PROJECT_SUBJECT_INDEX.match(name) for name in plan.indexes), (plan.sql[:400], plan.indexes)
            # each probe reads the index in order and stops at its first subject, no project included
            assert not [node for node in plan.forced if node["Node Type"] == "Sort"], plan.described()
        if CLAIMS_TABLE.search(plan.sql):
            assert "claims_project_id_ix" in plan.indexes, (plan.sql[:400], plan.indexes)
            assert claims_read(plan.forced) <= 2 * LIMIT, (plan.sql[:400], claims_read(plan.forced))
    record_property("statements", " | ".join(plan.line for plan in explained_plans))


def rows_of(nodes: list[dict[str, Any]], relation: re.Pattern[str]) -> int:
    """The rows a plan's scans of the relations ``relation`` matches produce, every loop counted."""
    return sum(
        int(node.get("Actual Rows", 0)) * int(node.get("Actual Loops", 1))
        for node in nodes
        if "Scan" in node["Node Type"] and relation.match(node.get("Relation Name", ""))
    )


JOURNAL_RELATION = re.compile(r"^journal_entries(_y\d{4}m\d{2})?$")
CLAIMS_RELATION = re.compile(r"^claims$")


async def test_the_projects_of_a_family_are_read_one_probe_per_project_on_their_indexes(
    context: ApplicationContext, baton: Any, organization: Any, record_property: Callable[[str, object], None]
) -> None:
    await seeded(baton, organization)
    fold, state = SqlStateFold(), SqlVerifiedState()
    settings = TransactionSettings(organization.id, organization.member_id, "state-verification-plans")

    async def projects() -> tuple[list[uuid.UUID], list[uuid.UUID]]:
        return list(await fold.projects(organization.id, "claim")), list(await state.projects(organization.id, "claim"))

    with captured() as sent:
        of_entries, of_rows = await in_unit(settings, projects, read_only=True)

    both = sorted([organization.project_id, OTHER_PROJECT])
    assert (of_entries, of_rows) == (both, both)  # the claims of no project name none
    found = [plan for plan in await plans(baton, organization.id, sent) if "projects (project_id)" in plan.sql]
    assert len(found) == 2
    for plan in found:
        assert not scanned(plan.forced), (plan.sql[:400], plan.described())
        if "journal_entries" in plan.sql:
            assert any(PROJECT_SUBJECT_INDEX.match(name) for name in plan.indexes), (plan.sql[:400], plan.indexes)
            # a probe per project and partition, and one per project for the type: not the 40,000 entries
            assert rows_of(plan.forced, JOURNAL_RELATION) <= 20, (
                plan.sql[:400],
                rows_of(plan.forced, JOURNAL_RELATION),
            )
        else:
            assert "claims_project_id_ix" in plan.indexes, (plan.sql[:400], plan.indexes)
            assert rows_of(plan.forced, CLAIMS_RELATION) <= 3, (plan.sql[:400], rows_of(plan.forced, CLAIMS_RELATION))
    record_property("statements", " | ".join(plan.line for plan in found))
    print("\n".join(plan.line for plan in found))  # noqa: T201 - the numbers for the report
