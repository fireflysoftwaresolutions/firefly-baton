# ruff: noqa: E501
# SQL statements, one per line.
"""The scheduled maintenance at the v1 scale of NFR-6: every cleanup batch's plan, and each job's run on a backlog
against the ttl of its lock (a run still going at the ttl is cancelled and counts as failed, data-model.md,
"Retention, partitions and erasure").

The data set (nfr6_data.sql) is loaded with a backlog that no daily run would leave: organization A keeps the
shortest retention an organization may choose (3 months), so 150,767 of its 200,000 inbox items are past it; its
50,000 live events are two hours older than the data set made them; its year of history and positions, moved four
months back with every position, is past the cutoff but for its last three months (most of 13.6 million claim and
6.7 million pattern versions, and 3 million positions); and the month four months back and the month that holds the
cutoff hold a version of every claim and three of every work item more (1.25 million rows a month). Organization B
keeps the default 13 months, so nothing of it goes.

Each batch, planned on these rows as baton_app with the tenant policy on, must read no large table whole and read
its own table only by row address or on an index whose condition bounds the age column. Each job must clear its
backlog in at most half its lock's ttl, and keep every row inside the retention.

The data set takes a few minutes to load, so these run only with ``BATON_NFR6=1``.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest

from baton_server.execution.application.jobs import SessionRetention
from baton_server.journal.adapters.persistence import JournalRepository
from baton_server.journal.application.api import Journal
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from baton_server.shared.persistence.maintenance import CLEANUPS, EndedSessions, MaintenanceJobs, batch_statement
from packages.server.tests.integration.test_maintenance import jobs_slice
from packages.server.tests.integration.units import slice_of

pytestmark = [
    pytest.mark.nfr6,
    pytest.mark.skipif(os.environ.get("BATON_NFR6") != "1", reason="loads the NFR-6 data set: set BATON_NFR6=1"),
]

A = uuid.UUID("0193f000-0000-7000-8000-00000000000a")
B = uuid.UUID("0193f000-0000-7000-8000-00000000000b")
DATA = Path(__file__).with_name("nfr6_data.sql")
LARGE = 10_000
BATCH = MaintenanceJobs.BATCH_SIZE
BATCH_MS = 100  # a warm batch of 5,000 rows, or a pass that finds none
BUFFERS_PER_ROW = 4  # a batch read 2.0 (live events) to 3.2 (inbox items) buffers per row it deleted, warm or cold
PROBE_BUFFERS = 10  # a pass that finds none read 0 to 3
MARGIN = dt.timedelta(minutes=10)  # rows this close to a cutoff may cross it while a job runs: on neither side

BACKLOG = r"""
SET search_path = baton, extensions, pg_catalog;
SET session_replication_role = replica;
UPDATE organizations SET retention_months = 3 WHERE id = '0193f000-0000-7000-8000-00000000000a';
UPDATE live_events SET created_at = created_at - interval '2 hours';
UPDATE journal_transactions SET committed_at = committed_at - interval '4 months'
 WHERE org_id = '0193f000-0000-7000-8000-00000000000a';
DO $$
DECLARE
  months_back int;
  month_start timestamptz;
  t text;
  columns text;
BEGIN
  FOREACH months_back IN ARRAY ARRAY[4, 3] LOOP
    month_start := date_trunc('month', now() - make_interval(months => months_back));
    FOREACH t IN ARRAY ARRAY['claims', 'work_items'] LOOP
      -- a month of history as journal partition maintenance creates it (the data set made the year's of claims and
      -- work items), owned by the role that prunes it
      EXECUTE format('CREATE TABLE IF NOT EXISTS baton.%I PARTITION OF baton.%I FOR VALUES FROM (%L) TO (%L)',
                     t || '_history_' || to_char(month_start, '"y"YYYY"m"MM'), t || '_history',
                     month_start, month_start + interval '1 month');
      EXECUTE format('ALTER TABLE baton.%I OWNER TO baton_owner', t || '_history_' || to_char(month_start, '"y"YYYY"m"MM'));
      -- every column the history table shares with its state table, in the history table's order
      SELECT string_agg(quote_ident(h.attname), ', ' ORDER BY h.attnum) INTO columns
        FROM pg_attribute h JOIN pg_attribute s ON s.attrelid = format('baton.%I', t)::regclass AND s.attname = h.attname
       WHERE h.attrelid = format('baton.%I', t || '_history')::regclass AND h.attnum > 0 AND NOT h.attisdropped
         AND NOT s.attisdropped;
      -- versions ended over the month's first 27 days, one per claim and three per work item, each version of a
      -- row in its own slice of them, so no two share an end
      EXECUTE format('INSERT INTO baton.%1$I (%2$s, sys_to_txn, sys_to_at) SELECT %2$s, %3$L::uuid, '
                     '%4$L::timestamptz + ((v - 1) * 1000000 + abs(hashtext(id::text)) %% 1000000) '
                     '* interval ''27 days'' / (%6$s * 1000000) '
                     'FROM baton.%5$I CROSS JOIN generate_series(1, %6$s) v',
                     t || '_history', columns, '00000000-0000-0000-0000-000000000001', month_start, t,
                     CASE t WHEN 'claims' THEN 1 ELSE 3 END);
    END LOOP;
  END LOOP;
END $$;
RESET session_replication_role;
"""


@pytest.fixture(scope="module")
def nfr6(database_factory: Any) -> Any:
    database = database_factory("baton_nfr6_maintenance")

    async def load() -> None:
        async with database.connect() as connection:
            await connection.execute(DATA.read_text(encoding="utf-8"), timeout=1800)
            await connection.execute(BACKLOG, timeout=1800)
            await connection.execute("VACUUM ANALYZE", timeout=1800)

    database.run(load())
    return database


@pytest.fixture
async def jobs(nfr6: Any) -> AsyncIterator[MaintenanceJobs]:
    async with jobs_slice(nfr6) as jobs:
        yield jobs


def ttl_of(job: Any) -> float:
    """The ttl of a job's lock, in seconds: pyfly's 60-second default when the job declares none."""
    ttl = getattr(job, "__pyfly_scheduled_lock_ttl__", None)
    assert ttl is not None, f"{job.__name__} declares no lock_ttl, so its lock ends after pyfly's default 60 seconds"
    return float(ttl)


def nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    found = [node]
    for child in node.get("Plans", []):
        found.extend(nodes(child))
    return found


def reads_only_expired_rows(node: dict[str, Any], age_column: str) -> bool:
    """A read of the cleanup's own table by row address, on an index whose condition bounds the age column (a
    bitmap heap scan by its bitmap index scan's), or one that read no more rows than a batch, as an organization
    with almost none does on the organization's index: a read past that grows with the table, not the expired rows."""
    if node["Node Type"] in {"ModifyTable", "Tid Scan"}:
        return True
    conditions = [node.get("Index Cond", "")] + [child.get("Index Cond", "") for child in node.get("Plans", [])]
    if any(age_column in condition for condition in conditions):
        return True
    return (node["Actual Rows"] + node.get("Rows Removed by Filter", 0)) * max(node["Actual Loops"], 1) <= BATCH


async def test_every_cleanup_batch_reads_only_its_expired_rows(
    nfr6: Any, record_property: Callable[[str, object], None]
) -> None:
    async with nfr6.connect("baton_app") as connection:
        large = {
            row["relname"]
            for row in await connection.fetch(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'baton' AND c.relkind = 'r' AND c.reltuples > $1",
                LARGE,
            )
        }
        assert {"inbox_items", "live_events", "members"} & large == {"inbox_items", "live_events"}
        for org in (A, B):
            for cleanup in CLEANUPS:
                transaction = connection.transaction()
                await transaction.start()
                try:
                    await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(org))
                    cutoff = await connection.fetchval(
                        "SELECT CASE WHEN o.legal_hold THEN NULL ELSE now() - make_interval(months => o.retention_months) END "
                        "FROM baton.organizations o WHERE o.id = $1"
                        if cleanup.keep is None
                        else "SELECT now() - $1::interval",
                        *([org] if cleanup.keep is None else [cleanup.keep]),
                    )
                    statement = batch_statement(cleanup).replace(":cutoff", "$1").replace(":batch_size", "$2")
                    explain = f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {statement}"
                    # A warm-up run, rolled back to its savepoint, so the time below is of the batch, not of the cold
                    # pages it reads first (147 ms cold against 10 ms warm for the inbox items, same plan and buffers)
                    warm_up = connection.transaction()
                    await warm_up.start()
                    await connection.fetchval(explain, cutoff, BATCH)
                    await warm_up.rollback()
                    plan = json.loads(await connection.fetchval(explain, cutoff, BATCH))[0]
                finally:
                    await transaction.rollback()
                where = f"{cleanup.table} of {org}"
                for node in nodes(plan["Plan"]):
                    relation = node.get("Relation Name")
                    assert not (node["Node Type"] == "Seq Scan" and relation in large), (
                        f"{where}: reads {relation} whole"
                    )
                    # a small table is scanned when that is cheaper; the unit-size suite checks its index
                    if relation == cleanup.table and relation in large:
                        assert reads_only_expired_rows(node, cleanup.age_column), f"{where}: {node}"
                deleted = sum(node["Actual Rows"] for node in nodes(plan["Plan"]) if node["Node Type"] == "Tid Scan")
                buffers = plan["Plan"]["Shared Hit Blocks"] + plan["Plan"]["Shared Read Blocks"]
                record_property(f"{cleanup.table}_{'a' if org == A else 'b'}_ms", round(plan["Execution Time"], 2))
                record_property(f"{cleanup.table}_{'a' if org == A else 'b'}_buffers", buffers)
                assert buffers <= BUFFERS_PER_ROW * deleted + PROBE_BUFFERS, (
                    f"{where}: {buffers} buffers for {deleted} rows"
                )
                assert plan["Execution Time"] < BATCH_MS, f"{where}: {plan['Execution Time']:.1f} ms warm"


async def moment(nfr6: Any) -> Any:
    async with nfr6.connect() as connection:
        return await connection.fetchval("SELECT now()")


async def counts(nfr6: Any, at: Any) -> dict[str, int]:
    """Organization A's inbox items past and well inside its retention at ``at``, B's items, the expired events."""
    async with nfr6.connect() as connection:
        row = await connection.fetchrow(
            "SELECT count(*) FILTER (WHERE i.org_id = $1 AND i.created_at < $3::timestamptz - interval '3 months') AS a_past, "
            "count(*) FILTER (WHERE i.org_id = $1 AND i.created_at >= $3::timestamptz - interval '3 months' + $4::interval) AS a_inside, "
            "count(*) FILTER (WHERE i.org_id = $2) AS b_items, "
            "(SELECT count(*) FROM baton.live_events WHERE created_at < $3::timestamptz - interval '2 hours') AS expired_events "
            "FROM baton.inbox_items i",
            A,
            B,
            at,
            MARGIN,
        )
    return dict(row)


async def test_the_hourly_cleanup_clears_the_inbox_backlog_well_inside_its_lock(
    nfr6: Any, jobs: MaintenanceJobs, record_property: Callable[[str, object], None]
) -> None:
    at = await moment(nfr6)
    before = await counts(nfr6, at)
    started = time.monotonic()
    await jobs.remove_expired_rows()
    elapsed = time.monotonic() - started
    assert await counts(nfr6, at) == {**before, "a_past": 0, "expired_events": 0}
    ttl = ttl_of(MaintenanceJobs.remove_expired_rows)
    record_property("seconds", round(elapsed, 2))
    record_property("inbox_items", before["a_past"])
    record_property("live_events", before["expired_events"])
    assert elapsed < ttl / 2


async def test_the_minute_cleanup_clears_two_hours_of_live_events_well_inside_its_lock(
    nfr6: Any, jobs: MaintenanceJobs, record_property: Callable[[str, object], None]
) -> None:
    async with nfr6.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        await connection.execute(
            "INSERT INTO baton.live_events (id, org_id, audience, type, event, created_at) "
            "SELECT nextval('baton.live_event_seq'), $1, 'org:', 'claim.granted', '{}', now() - interval '4 hours' + g * interval '144 ms' "
            "FROM generate_series(1, 50000) g",
            A,
        )
    at = await moment(nfr6)
    started = time.monotonic()
    removed = await jobs.remove_expired_live_events()
    elapsed = time.monotonic() - started
    assert removed >= 50_000
    assert (await counts(nfr6, at))["expired_events"] == 0
    ttl = ttl_of(MaintenanceJobs.remove_expired_live_events)
    record_property("seconds", round(elapsed, 2))
    record_property("live_events", removed)
    assert elapsed < ttl / 2


HISTORY = (
    "SELECT (SELECT count(*) FROM baton.claims_history WHERE org_id = $1 AND sys_to_at < $2) "
    "+ (SELECT count(*) FROM baton.work_items_history WHERE org_id = $1 AND sys_to_at < $2) AS past, "
    "(SELECT count(*) FROM baton.claims_history WHERE org_id = $1 AND sys_to_at >= $2 + $3::interval) "
    "+ (SELECT count(*) FROM baton.work_items_history WHERE org_id = $1 AND sys_to_at >= $2 + $3::interval) AS inside, "
    "(SELECT count(*) FROM baton.journal_transactions WHERE org_id = $1 AND committed_at < $2) AS positions"
)


RETENTION = "SELECT baton.baton_history_apply_retention($1, $2)"
HISTORY_BUFFERS_PER_ROW = 6  # a batch read 4.1 a version and 3.0 a position it removed (range, row by address, delete)
MARK = "SELECT partition_name FROM baton.history_retention_marks WHERE org_id = $1"
RETENTION_INDEXES = (
    "SELECT child.relname AS index, parent.relname AS parent FROM pg_inherits i "
    "JOIN pg_class child ON child.oid = i.inhrelid JOIN pg_class parent ON parent.oid = i.inhparent "
    "WHERE parent.relkind = 'I' AND parent.relname LIKE '%\\_history\\_retention\\_ix'"
)
"""Each history partition's index and the retention index it is attached to."""
PARTITION = re.compile(r"\b([a-z_]+_history)_y(\d{4}m\d{2})\b")


def explained(message: str) -> dict[str, Any] | None:
    """The plan auto_explain sent as JSON, or None for another notice."""
    start = message.find("{")
    return json.loads(message[start:]) if start >= 0 else None


def reads_retention(query: str) -> bool:
    """A statement of the batch that reads a history partition or the positions."""
    return PARTITION.search(query) is not None or "journal_transactions" in query


async def test_a_resumed_history_batch_reads_only_the_rows_it_removes(
    nfr6: Any, record_property: Callable[[str, object], None]
) -> None:
    """Two batches of organization A's history retention in one transaction, rolled back: the first removes 50,000
    versions and 50,000 positions from the oldest and moves the organization's mark; the second starts where the mark
    says. To the second, the rows the first removed are dead, as rows that vacuum has not reclaimed are to a later
    batch, in the same run or the next. It reads no partition before the one the first stopped in, reads the history
    partitions on their retention index and the positions on their time index, each range starting where the first
    stopped, and reads a few buffers per row it removes, not the rows before them."""
    plans: list[dict[str, Any]] = []
    async with nfr6.connect() as connection:
        large = {
            row["relname"]
            for row in await connection.fetch(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'baton' AND c.relkind = 'r' AND c.reltuples > $1",
                LARGE,
            )
        }
        # each partition's index of <history>_retention_ix, as env.py names it or PostgreSQL does for a partition
        # attached later (the data set's months)
        retention_indexes = {row["index"]: row["parent"] for row in await connection.fetch(RETENTION_INDEXES)}
        transaction = connection.transaction()
        await transaction.start()
        try:
            await connection.execute("LOAD 'auto_explain'")
            for setting in (
                "log_min_duration = -1",
                "log_nested_statements = on",
                "log_analyze = on",
                "log_buffers = on",
                "log_format = json",
                "log_level = notice",
            ):
                await connection.execute(f"SET LOCAL auto_explain.{setting}")
            await connection.execute("SET LOCAL ROLE baton_app")
            await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(A))
            first = await connection.fetchval(RETENTION, A, 50_000)
            stopped_in = await connection.fetchval(MARK, A)
            # only the superuser sets auto_explain's parameters: back to it, then the runtime role again
            await connection.execute(
                "RESET ROLE; SET LOCAL auto_explain.log_min_duration = 0; SET LOCAL ROLE baton_app"
            )
            connection.add_log_listener(lambda _, message: plans.append(explained(message.message) or {}))
            second = await connection.fetchval(RETENTION, A, BATCH)
        finally:
            await transaction.rollback()
    resumed_at = PARTITION.search(stopped_in)
    assert resumed_at is not None
    stopped = (resumed_at[2], resumed_at[1])  # the order the batch reads them in: month, then table
    reads = [plan for plan in plans if plan and reads_retention(plan["Query Text"])]
    read_partitions = {(m[2], m[1]) for plan in reads for m in PARTITION.finditer(plan["Query Text"])}
    position_ranges = []
    for plan in reads:
        for node in nodes(plan["Plan"]):
            relation = node.get("Relation Name", "")
            if relation in large:  # an empty or small partition is scanned when that is cheaper
                assert node["Node Type"] != "Seq Scan", f"reads {relation} whole"
            history = PARTITION.search(relation)
            if node["Node Type"] in {"Index Scan", "Index Only Scan"} and history and relation in large:
                assert retention_indexes.get(node["Index Name"]) == f"{history[1]}_retention_ix", node
                assert "sys_to_at >=" in node["Index Cond"], node
            if relation == "journal_transactions" and "committed_at" in node.get("Index Cond", ""):
                position_ranges.append((node["Index Name"], "committed_at >=" in node["Index Cond"]))
    buffers = sum(plan["Plan"]["Shared Hit Blocks"] + plan["Plan"]["Shared Read Blocks"] for plan in reads)
    record_property("first_removed", first)
    record_property("second_removed", second)
    record_property("second_buffers", buffers)
    assert first == second * 10 == 100_000  # versions and positions, 50,000 and 5,000 of each
    assert min(read_partitions) == stopped  # nothing before the partition the first batch stopped in
    assert position_ranges == [("journal_transactions_time_ix", True)]
    assert buffers <= HISTORY_BUFFERS_PER_ROW * second + PROBE_BUFFERS * len(reads)


async def test_the_history_retention_clears_its_backlog_well_inside_its_lock(
    nfr6: Any, jobs: MaintenanceJobs, record_property: Callable[[str, object], None]
) -> None:
    async with nfr6.connect() as connection:
        cutoff = await connection.fetchval("SELECT now() - interval '3 months'")
        before = dict(await connection.fetchrow(HISTORY, A, cutoff, MARGIN))
        kept_b = dict(await connection.fetchrow(HISTORY, B, cutoff, MARGIN))
    started = time.monotonic()
    removed = await jobs.remove_expired_history()
    elapsed = time.monotonic() - started
    started = time.monotonic()
    again = await jobs.remove_expired_history()  # nothing left: the pass that ends every daily run
    idle = time.monotonic() - started
    async with nfr6.connect() as connection:
        assert dict(await connection.fetchrow(HISTORY, A, cutoff, MARGIN)) == {**before, "past": 0, "positions": 0}
        assert dict(await connection.fetchrow(HISTORY, B, cutoff, MARGIN)) == kept_b
    assert removed >= before["past"] + before["positions"]
    assert again == 0
    ttl = ttl_of(MaintenanceJobs.remove_expired_history)
    record_property("seconds", round(elapsed, 2))
    record_property("rows", removed)
    record_property("idle_seconds", round(idle, 2))
    assert elapsed < ttl / 2
    assert idle < 5


async def test_partition_maintenance_finishes_well_inside_its_lock(
    jobs: MaintenanceJobs, record_property: Callable[[str, object], None]
) -> None:
    started = time.monotonic()
    created, dropped = await jobs.maintain_journal_partitions()
    elapsed = time.monotonic() - started
    ttl = ttl_of(MaintenanceJobs.maintain_journal_partitions)
    record_property("seconds", round(elapsed, 2))
    record_property("dropped", dropped)
    assert created >= 0
    assert elapsed < ttl / 2


ENDED = (
    "SELECT count(*) FILTER (WHERE s.ended_at < $2 AND NOT EXISTS (SELECT 1 FROM baton.progress_runs r "
    "WHERE r.org_id = s.org_id AND r.session_id = s.id)) AS past, "
    "count(*) FILTER (WHERE s.ended_at < $2 AND EXISTS (SELECT 1 FROM baton.progress_runs r "
    "WHERE r.org_id = s.org_id AND r.session_id = s.id)) AS run_named, "
    "count(*) FILTER (WHERE s.ended_at >= $2 + $3::interval) AS inside "
    "FROM baton.sessions s WHERE s.org_id = $1 AND s.state = 'ended'"
)
"""A's ended sessions past its cutoff that no run names, those a run names (they stay, D573), and those inside it."""
SEQ_SCAN = re.compile(r"Seq Scan on (\w+)")


def session_retention() -> SessionRetention:
    return SessionRetention(EndedSessions(), Journal(JournalRepository(), PostgresDatabaseClock()))


async def test_a_session_retention_batch_reads_every_table_it_touches_on_an_index(
    nfr6: Any, record_property: Callable[[str, object], None]
) -> None:
    """Every statement of one batch, the checks of its deletes included, as ``auto_explain`` sends them to the client:
    no sequential scan of a large table. The batch is rolled back, so the backlog stays for the run below."""
    plans: list[str] = []
    async with nfr6.connect() as connection:
        large = {
            row["relname"]
            for row in await connection.fetch(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'baton' AND c.relkind = 'r' AND c.reltuples > $1",
                LARGE,
            )
        }
        transaction = connection.transaction()
        await transaction.start()
        try:
            await connection.execute("LOAD 'auto_explain'")
            for setting in ("log_min_duration = 0", "log_nested_statements = on", "log_level = notice"):
                await connection.execute(f"SET LOCAL auto_explain.{setting}")
            await connection.execute("SET LOCAL ROLE baton_app")
            await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(A))
            connection.add_log_listener(lambda _, message: plans.append(message.message))
            removed = await connection.fetchval(
                "SELECT r.removed FROM baton.baton_sessions_apply_retention($1, 1000) r", A
            )
        finally:
            await transaction.rollback()
    scanned = sorted({table for plan in plans for table in SEQ_SCAN.findall(plan) if table in large})
    record_property("statements", len(plans))
    assert removed == 1000
    assert len(plans) > 30  # the batch's own statements and the checks of its deletes
    assert scanned == []


async def test_the_session_retention_clears_the_ended_sessions_past_retention_well_inside_its_lock(
    nfr6: Any, record_property: Callable[[str, object], None]
) -> None:
    async with nfr6.connect() as connection:
        cutoff = await connection.fetchval("SELECT now() - interval '3 months'")
        before = dict(await connection.fetchrow(ENDED, A, cutoff, MARGIN))
        kept_b = dict(await connection.fetchrow(ENDED, B, cutoff, MARGIN))
    async with slice_of(nfr6, JournalRepository, pool_size=3):
        job = session_retention()
        started = time.monotonic()
        removed = await job.remove_past_retention()
        elapsed = time.monotonic() - started
    async with nfr6.connect() as connection:
        assert dict(await connection.fetchrow(ENDED, A, cutoff, MARGIN)) == {**before, "past": 0}
        assert dict(await connection.fetchrow(ENDED, B, cutoff, MARGIN)) == kept_b
    ttl = ttl_of(SessionRetention.remove_past_retention)
    record_property("seconds", round(elapsed, 2))
    record_property("sessions", removed)
    assert before["past"] > 10_000
    assert removed >= before["past"]
    assert elapsed < ttl / 2


AUDIT_RECORDS = r"""
SET search_path = baton, extensions, pg_catalog;
SET session_replication_role = replica;
-- 20,000 imported devkit audit records of organization A, four for each of 5,000 items, in this month's partition
INSERT INTO journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, trust, payload,
                             text_refs, outage, prev_hash, hash)
SELECT c.org_id, c.chain_id, 100000000 + g, date_trunc('month', now()) + g * interval '1 second', gen_random_uuid(),
       'imported.audit_record', 'import', 'imp_nfr6', 'imported',
       jsonb_build_object('target', 'T-' || (g % 5000), 'hash_checked', g % 7 <> 0, 'link_checked', g % 11 <> 0),
       '[]'::jsonb, false, sha256(convert_to('p' || g, 'UTF8')), sha256(convert_to('h' || g, 'UTF8'))
  FROM generate_series(1, 20000) g,
       (SELECT org_id, chain_id FROM journal_heads WHERE org_id = '0193f000-0000-7000-8000-00000000000a'
         ORDER BY chain_id LIMIT 1) c;
RESET session_replication_role;
ANALYZE baton.journal_entries;
"""
IMPORTED_QUERY = (
    "SELECT e.payload ->> 'target' FROM baton.journal_entries e "
    "WHERE e.org_id = nullif(current_setting('baton.org_id', true), '')::uuid AND e.type = 'imported.audit_record' "
    "AND e.payload ->> 'target' = ANY ($1)"
)
"""The rows ``baton_imported_checks`` (0054) reads, as its owner ``baton_search`` reads them."""


async def test_the_imported_checks_read_each_target_on_its_index(
    nfr6: Any, record_property: Callable[[str, object], None]
) -> None:
    targets = ["T-1", "T-17", "T-4999", "T-x"]
    async with nfr6.connect() as connection:
        await connection.execute(AUDIT_RECORDS, timeout=600)
        async with connection.transaction():
            await connection.execute("SET LOCAL ROLE baton_search")
            await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(A))
            plan = json.loads(await connection.fetchval(f"EXPLAIN (ANALYZE, FORMAT JSON) {IMPORTED_QUERY}", targets))[0]
    read = [node for node in nodes(plan["Plan"]) if node.get("Actual Rows", 0) > 0 and node.get("Relation Name")]
    assert read, "the seeded records were found"
    for node in read:
        assert node.get("Index Name", "").startswith("journal_entries_imported_target_ix"), node
        assert "payload ->> 'target'" in node["Index Cond"], node
    assert sum(node["Actual Rows"] for node in read) == 12  # four records each of T-1, T-17 and T-4999
    async with nfr6.connect("baton_app") as connection, connection.transaction():
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(A))
        started = time.monotonic()
        found = await connection.fetch("SELECT * FROM baton.baton_imported_checks($1) ORDER BY 1", targets)
        elapsed_ms = (time.monotonic() - started) * 1000
    assert [tuple(row) for row in found] == [("T-1", False, True), ("T-17", False, True), ("T-4999", False, False)]
    record_property("execution_ms", round(plan["Execution Time"], 2))
    record_property("call_ms", round(elapsed_ms, 2))
    assert plan["Execution Time"] < 5
