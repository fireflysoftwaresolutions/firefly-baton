"""Revision 0066 on a database at 0065: a member's data export reads their sessions and journal entries on an index
each, made by them or on their behalf, and an export can end failed after bounded tries (D647).

1. ``sessions_member_ix``, ``sessions_on_behalf_ix`` and ``journal_entries_on_behalf_ix`` (on every partition) are
   valid, built concurrently after the commit.
2. The export's two reads (``privacy/adapters/persistence/sources.py``: what the member did, then what was done on
   their behalf) read those indexes, and neither table whole.
3. ``data_requests.attempts`` starts at 0 for the requests that exist and is never negative; ``failed`` is a state,
   and not an open one, so a member whose export failed may ask again.
"""

from __future__ import annotations

import dataclasses
import json
import uuid
from collections.abc import Callable
from typing import Any

import asyncpg
import pytest

from packages.server.tests.integration.conftest import BatonDatabase, Organization, create_organization, migrate
from packages.server.tests.integration.test_board_query_plans import walk

BEFORE = "0065"

INDEXES = {
    "sessions_member_ix": (
        "CREATE INDEX sessions_member_ix ON baton.sessions USING btree (org_id, member_id, started_at)"
    ),
    "sessions_on_behalf_ix": (
        "CREATE INDEX sessions_on_behalf_ix ON baton.sessions USING btree (org_id, on_behalf_member_id, started_at) "
        "WHERE (on_behalf_member_id IS NOT NULL)"
    ),
    "journal_entries_on_behalf_ix": (
        "CREATE INDEX journal_entries_on_behalf_ix ON ONLY baton.journal_entries USING btree "
        "(org_id, on_behalf_member_id, recorded_at) WHERE (on_behalf_member_id IS NOT NULL)"
    ),
}

DATA = r"""
DO $data$
BEGIN
  -- 200 people and Ben, who works for Ana; 6,000 sessions of the 200, 50 of Ben's on Ana's behalf, 30 of Ana's own
  INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name, email, sys_from_txn, sys_from_at)
  SELECT '@ORG@', md5('export-member' || n)::uuid, 'person', 'active', 'member', 'Member ' || n,
         'member' || n || '@export.test', gen_random_uuid(), now() - interval '90 days'
    FROM generate_series(0, 200) n;
  INSERT INTO baton.sessions (org_id, id, member_id, on_behalf_member_id, agent_id, device_id, project_id, source_id,
                              host_kind, liveness, trust, state, started_at, lease_end, ended_at, end_reason,
                              sys_from_txn, sys_from_at)
  SELECT '@ORG@', gen_random_uuid(),
         CASE WHEN g <= 6000 THEN md5('export-member' || (1 + g % 200))::uuid
              WHEN g <= 6050 THEN md5('export-member0')::uuid ELSE '@ANA@'::uuid END,
         CASE WHEN g > 6000 AND g <= 6050 THEN '@ANA@'::uuid END,
         '@AGENT@', '@DEVICE@', '@PROJECT@', '@SOURCE@', 'claude-code', 'heartbeat', 'device_hook', 'ended',
         now() - interval '60 days' + g * interval '10 minutes', now(),
         now() - interval '60 days' + g * interval '10 minutes' + interval '1 hour',
         'host_end', gen_random_uuid(), now() - interval '60 days'
    FROM generate_series(1, 6080) g;
  -- 30,000 journal entries of the 200 this month, 40 of Ben's on Ana's behalf, 25 of Ana's own
  INSERT INTO baton.journal_chains (org_id, id, kind, project_id)
  VALUES ('@ORG@', md5('export-chain')::uuid, 'project', '@PROJECT@');
  INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, trust,
                                     payload, prev_hash, hash, member_id, on_behalf_member_id)
  SELECT '@ORG@', md5('export-chain')::uuid, g, date_trunc('month', now()) + g * interval '1 second',
         gen_random_uuid(), 'fixture.state_written', 'organization', '@ORG@', 'system', '{}'::jsonb,
         sha256(int8send(g - 1)), sha256(int8send(g)),
         CASE WHEN g <= 30000 THEN md5('export-member' || (1 + g % 200))::uuid
              WHEN g <= 30040 THEN md5('export-member0')::uuid ELSE '@ANA@'::uuid END,
         CASE WHEN g > 30000 AND g <= 30040 THEN '@ANA@'::uuid END
    FROM generate_series(1, 30065) g;
  -- an export the previous version left asked for
  INSERT INTO baton.data_requests (org_id, id, kind, member_id, requested_by_member_id, due_at)
  VALUES ('@ORG@', md5('export-request')::uuid, 'export', '@ANA@', '@ANA@', now() + interval '30 days');
END
$data$;
"""
"""Loaded with triggers and keys off, as a restore loads it. Member 0 is Ben."""

SESSIONS = (
    "SELECT s.id, s.started_at FROM baton.sessions s WHERE s.org_id = $1 AND s.member_id = $2 "
    "UNION ALL SELECT s.id, s.started_at FROM baton.sessions s WHERE s.org_id = $1 AND s.on_behalf_member_id = $2 "
    "AND s.member_id IS DISTINCT FROM $2 ORDER BY started_at, id"
)
ENTRIES = (
    "SELECT e.id, e.recorded_at FROM baton.journal_entries e WHERE e.org_id = $1 AND e.member_id = $2 "
    "UNION ALL SELECT e.id, e.recorded_at FROM baton.journal_entries e WHERE e.org_id = $1 "
    "AND e.on_behalf_member_id = $2 AND e.member_id IS DISTINCT FROM $2 ORDER BY recorded_at, id"
)
"""The export's two reads as ``SessionRecords`` and ``CoordinationRecords`` send them, with fewer columns."""


@dataclasses.dataclass(frozen=True)
class Loaded:
    database: BatonDatabase
    org: Organization


@pytest.fixture(scope="module")
def loaded(database_factory: Callable[..., BatonDatabase]) -> Loaded:
    database = database_factory("baton_revision_0066", BEFORE)

    async def load() -> Organization:
        org = await create_organization(database)
        values = {
            "@ORG@": org.id,
            "@ANA@": org.member_id,
            "@AGENT@": org.agent_id,
            "@DEVICE@": org.device_id,
            "@PROJECT@": org.project_id,
            "@SOURCE@": org.source_id,
        }
        script = DATA
        for key, value in values.items():
            script = script.replace(key, str(value))
        async with database.connect() as connection, connection.transaction():
            await connection.execute("SET LOCAL session_replication_role = replica")
            await connection.execute(script)
        return org

    org = database.run(load())
    migrate(database, "0066")
    database.run(vacuumed(database))
    return Loaded(database, org)


async def vacuumed(database: BatonDatabase) -> None:
    async with database.connect() as connection:
        await connection.execute("VACUUM ANALYZE baton.sessions, baton.journal_entries")


async def test_the_three_indexes_are_valid_and_the_journals_is_on_every_partition(loaded: Loaded) -> None:
    async with loaded.database.connect() as connection:
        found = {
            row["name"]: (row["valid"], row["definition"])
            for row in await connection.fetch(
                "SELECT c.relname AS name, x.indisvalid AS valid, pg_get_indexdef(x.indexrelid) AS definition "
                "FROM pg_index x JOIN pg_class c ON c.oid = x.indexrelid WHERE c.relname = ANY($1::text[])",
                list(INDEXES),
            )
        }
        unindexed = await connection.fetch(
            "SELECT child.relname FROM pg_inherits i JOIN pg_class child ON child.oid = i.inhrelid "
            "WHERE i.inhparent = 'baton.journal_entries'::regclass AND NOT EXISTS ("
            "  SELECT 1 FROM pg_inherits ii JOIN pg_index pi ON pi.indexrelid = ii.inhrelid"
            "   WHERE ii.inhparent = 'baton.journal_entries_on_behalf_ix'::regclass AND pi.indrelid = child.oid"
            "     AND pi.indisvalid)"
        )

    assert found == {name: (True, definition) for name, definition in INDEXES.items()}
    assert [row["relname"] for row in unindexed] == []


@pytest.mark.parametrize(
    ("read", "table", "indexes", "rows"),
    [
        (SESSIONS, "sessions", {"sessions_member_ix", "sessions_on_behalf_ix"}, 80),
        (ENTRIES, "journal_entries", {"_member_id_recorded_at_", "journal_entries_on_behalf_ix"}, 65),
    ],
    ids=["sessions", "journal entries"],
)
async def test_the_exports_two_reads_use_an_index_each_and_read_no_table_whole(
    loaded: Loaded, read: str, table: str, indexes: set[str], rows: int
) -> None:
    async with loaded.database.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(loaded.org.id))
        found = await connection.fetch(read, loaded.org.id, loaded.org.member_id)
        document = json.loads(
            str(
                await connection.fetchval(f"EXPLAIN (ANALYZE, FORMAT JSON) {read}", loaded.org.id, loaded.org.member_id)
            )
        )
    nodes = walk(document[0]["Plan"])
    used = {node.get("Index Name", "") for node in nodes if "Index Name" in node}
    scanned = {node.get("Relation Name") for node in nodes if node["Node Type"] in {"Seq Scan", "Parallel Seq Scan"}}
    async with loaded.database.connect() as connection:
        holding = {  # the table or the journal's partitions that hold rows; a coming month's is empty
            row["relname"]
            for row in await connection.fetch(
                "SELECT c.relname FROM pg_class c WHERE c.relnamespace = 'baton'::regnamespace "
                "AND (c.relname = $1 OR c.relname LIKE $1 || '\\_y%') AND c.reltuples > 0",
                table,
            )
        }

    assert len(found) == rows  # hers and those made on her behalf, each once
    assert holding, table
    assert not scanned & holding, (scanned, holding)
    # a partition's index carries the name 0066 gave it, or the columns PostgreSQL named 0004's after
    assert {wanted for wanted in indexes if any(wanted in name for name in used)} == indexes, used


async def test_a_request_the_previous_version_left_has_made_no_attempt(loaded: Loaded) -> None:
    async with loaded.database.transaction("baton_readonly", loaded.org.id, journaled=False) as connection:
        attempts = await connection.fetchval(
            "SELECT attempts FROM baton.data_requests WHERE org_id = $1 AND id = md5('export-request')::uuid",
            loaded.org.id,
        )

    assert attempts == 0


async def test_attempts_are_never_negative(loaded: Loaded) -> None:
    async with loaded.database.transaction("baton_app", loaded.org.id, journaled=False) as connection:
        with pytest.raises(asyncpg.CheckViolationError, match="data_requests_attempts_ck"):
            await connection.execute(
                "UPDATE baton.data_requests SET attempts = -1 WHERE org_id = $1 AND id = md5('export-request')::uuid",
                loaded.org.id,
            )


async def test_a_failed_export_is_not_open_so_the_member_may_ask_again(loaded: Loaded, make_organization: Any) -> None:
    org = await make_organization(loaded.database)
    failed, again = uuid.uuid4(), uuid.uuid4()
    async with loaded.database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.data_requests (org_id, id, kind, member_id, requested_by_member_id, state, attempts, "
            "due_at) VALUES ($1, $2, 'export', $3, $3, 'failed', 5, now() + interval '30 days')",
            org.id,
            failed,
            org.member_id,
        )
        await connection.execute(
            "INSERT INTO baton.data_requests (org_id, id, kind, member_id, requested_by_member_id, due_at) "
            "VALUES ($1, $2, 'export', $3, $3, now() + interval '30 days')",
            org.id,
            again,
            org.member_id,
        )
        states = dict(await connection.fetch("SELECT id, state FROM baton.data_requests WHERE org_id = $1", org.id))

    assert states == {failed: "failed", again: "requested"}


async def test_a_state_outside_the_list_is_refused_and_the_state_check_is_valid(loaded: Loaded) -> None:
    async with loaded.database.transaction("baton_app", loaded.org.id, journaled=False) as connection:
        with pytest.raises(asyncpg.CheckViolationError, match="data_requests_state_check"):
            await connection.execute(
                "UPDATE baton.data_requests SET state = 'lost' WHERE org_id = $1 AND id = md5('export-request')::uuid",
                loaded.org.id,
            )
    async with loaded.database.connect() as connection:
        check = await connection.fetchrow(
            "SELECT convalidated, pg_get_constraintdef(oid) AS definition FROM pg_constraint "
            "WHERE conrelid = 'baton.data_requests'::regclass AND conname = 'data_requests_state_check'"
        )

    assert check is not None
    assert (check["convalidated"], check["definition"]) == (
        True,
        "CHECK ((state = ANY (ARRAY['requested'::text, 'approved'::text, 'running'::text, 'completed'::text, "
        "'refused'::text, 'failed'::text])))",
    )
