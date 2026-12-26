# ruff: noqa: E501
# The seed is SQL, written as the NFR-6 data set writes its journal.
"""A journal read by path that names no source (R9.6, AC-48), as its adapter sends it, on 200,000 entries and their
paths in one month: every statement of a first page probes ``journal_paths_path_key_ix`` (revision 0048) and scans
no partition of ``journal_entries`` or ``journal_paths``, for a file's path with no filter but the path, with a
project, and with the second key of a read that names no project. Before that index the only key index led with the
source, so a file's path read the month's partition whole.

A folder's read (one in 40 entries under it) reads only the positions of its page's window: its keys statement walks
the positions downward, and without a lower bound it read every position of the organization looking for one more
row after the page.

On a database of its own: the seed writes entries with the triggers off (their hashes are not a chain)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_server.journal.adapters.persistence.journal import (
    LOOK_BACK,
    earliest_statement,
    positioned_keys_statement,
    unpositioned_keys_statement,
)
from baton_server.journal.application.ports import EntryQuery
from baton_server.shared.persistence.positions import WINDOW as COMMIT_WINDOW
from packages.server.tests.integration.conftest import BatonDatabase, Organization, create_organization
from packages.server.tests.integration.test_query_plans import compiled, walk

ENTRIES = 200_000
FILE = "src/m1/s18/f41.py"
"""Named by 2 of the entries (g = 41 and 115,041): the rare path a full scan of the partition was for."""

SEED = """
SET LOCAL session_replication_role = replica;
INSERT INTO baton.journal_chains (org_id, id, kind, project_id) VALUES ($1, $2, 'project', $3);
INSERT INTO baton.journal_heads (org_id, chain_id) VALUES ($1, $2);
CREATE TEMP TABLE seeded ON COMMIT DROP AS
SELECT g, date_trunc('month', now()) + (now() - date_trunc('month', now())) * (g::float8 / $5) AS t,
       gen_random_uuid() AS txn_id,
       'src/m' || (g % 40) || '/s' || (g % 23) || '/f' || (g % 5000) || '.py' AS path
  FROM generate_series(1, $5::int) g;
INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, project_id, trust,
                                   member_id, payload, prev_hash, hash, txn_id)
SELECT $1, $2, g, t, gen_random_uuid(), 'edit.done', 'session', 'ses_' || g, $3, 'device_hook', $6, '{"tool":"Edit"}',
       sha256(convert_to($2::text || (g - 1), 'UTF8')), sha256(convert_to($2::text || g, 'UTF8')), txn_id
  FROM seeded;
INSERT INTO baton.journal_paths (org_id, recorded_at, chain_id, seq, source_id, path, path_key, role)
SELECT $1, t, $2, g, $4, path, path, 'edited' FROM seeded;
INSERT INTO baton.journal_transactions (org_id, position, txn_id, committed_at)
SELECT $1, g + (SELECT coalesce(max(position), 0) FROM baton.journal_transactions WHERE org_id = $1), txn_id,
       t + interval '20 milliseconds'
  FROM seeded;
"""


@pytest.fixture(scope="module")
def own_database(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    return database_factory("baton_journal_path_plans")


@pytest.fixture(scope="module")
def seeded(own_database: BatonDatabase) -> Organization:
    async def seed() -> Organization:
        org = await create_organization(own_database)
        async with own_database.connect() as connection, connection.transaction():
            await connection.execute(
                SEED.replace("$5", str(ENTRIES))
                .replace("$1", f"'{org.id}'::uuid")
                .replace("$2", f"'{uuid.uuid4()}'::uuid")
                .replace("$3", f"'{org.project_id}'::uuid")
                .replace("$4", f"'{org.source_id}'::uuid")
                .replace("$6", f"'{org.member_id}'::uuid")
            )
        async with own_database.connect() as connection:
            await connection.execute(
                "ANALYZE baton.journal_entries; ANALYZE baton.journal_paths; ANALYZE baton.journal_transactions"
            )
        return org

    return own_database.run(seed())


async def explained(database: BatonDatabase, org: Organization, statement: Any) -> dict[str, Any]:
    async with database.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SET LOCAL jit = off")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(org.id))
        sql, arguments = compiled(statement)
        await connection.fetch(sql, *arguments)  # warm the cache once: the bounds are for a working set in memory
        explained = await connection.fetchval(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {sql}", *arguments)
    assert explained is not None
    return json.loads(explained)[0]


async def fetched(database: BatonDatabase, org: Organization, statement: Any) -> list[Any]:
    async with database.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(org.id))
        sql, arguments = compiled(statement)
        return list(await connection.fetch(sql, *arguments))


async def first_page(database: BatonDatabase, org: Organization, query: EntryQuery) -> list[Any]:
    """The statements ``ChainRepository.entries`` sends for a first page of 50, in order: the newest times over
    each look back until one holds a page (``LOOK_BACK``), the keys by position, and the keys of entries without a
    position when the page is short."""
    async with database.connect() as connection:
        bounds = await connection.fetchrow(
            "SELECT max(committed_at), min(committed_at) FROM baton.journal_transactions WHERE org_id = $1", org.id
        )
    assert bounds is not None
    upper, oldest = bounds
    sent: list[Any] = []
    keys = 0
    for look_back in LOOK_BACK:
        since = upper - look_back if look_back is not None else None
        times = earliest_statement(org.id, query, 51, after=None, as_of=None, upper=upper, since=since)
        sent.append(times)
        found_earliest, counted = (await fetched(database, org, times))[0]
        if counted < 51 and since is not None:
            continue
        if found_earliest is not None:
            positioned = positioned_keys_statement(
                org.id, query, 51, after=None, as_of=None, upper=upper, floor=found_earliest - COMMIT_WINDOW
            )
            sent.append(positioned)
            keys = len(await fetched(database, org, positioned))
        break
    if keys <= 50:
        sent.append(unpositioned_keys_statement(org.id, query, 51 - keys, after=None, oldest=oldest))
    return sent


QUERIES: dict[str, Callable[[Organization], EntryQuery]] = {
    "a file's path, no other filter": lambda org: EntryQuery(path_key=FILE),
    "a file's path in a project": lambda org: EntryQuery(project_id=org.project_id, path_key=FILE),
    "a file's path in both cases, no project": lambda org: EntryQuery(path_key=FILE, exact_path_key=FILE.upper()),
}


@pytest.mark.parametrize("name", list(QUERIES))
async def test_a_read_by_path_without_a_source_probes_the_path_key_index_and_scans_no_partition(
    own_database: BatonDatabase, seeded: Organization, name: str, record_property: Callable[[str, object], None]
) -> None:
    org = seeded
    sent = await first_page(own_database, org, QUERIES[name](org))

    probed: set[str] = set()
    for statement in sent:
        plan = await explained(own_database, org, statement)
        nodes = walk(plan["Plan"])
        scanned = [
            node.get("Relation Name", "")
            for node in nodes
            if "Seq Scan" in node["Node Type"]
            and node.get("Actual Rows", 0) + node.get("Rows Removed by Filter", 0) > 0
        ]
        indexes = sorted({node.get("Index Name", "") for node in nodes if node.get("Index Name")})
        probed.update(indexes)
        record_property("execution_ms", round(plan["Execution Time"], 2))
        assert not [table for table in scanned if table.startswith(("journal_entries", "journal_paths"))], (
            scanned,
            indexes,
        )
        assert plan["Execution Time"] < 50, (plan["Execution Time"], indexes)
    assert any(index.startswith("journal_paths_path_key_ix") for index in probed), probed


FOLDER = "src/m1"
"""A folder 1 in 40 of the entries name a file under: a page of them is among the newest 2,100 positions."""
WINDOW_ROWS = 5_000
"""At most how many positions a folder read's statements may read: its window, never the organization's every one."""


@pytest.mark.parametrize("project", [False, True], ids=["no other filter", "in a project"])
async def test_a_folder_read_reads_only_its_window_of_positions(
    own_database: BatonDatabase, seeded: Organization, project: bool, record_property: Callable[[str, object], None]
) -> None:
    org = seeded
    query = EntryQuery(project_id=org.project_id if project else None, path_key=FOLDER)
    sent = await first_page(own_database, org, query)

    for statement in sent:
        plan = await explained(own_database, org, statement)
        nodes = walk(plan["Plan"])
        positions_read = sum(
            node.get("Actual Rows", 0) * node.get("Actual Loops", 1)
            for node in nodes
            if node.get("Relation Name") == "journal_transactions"
        )
        scanned = [
            node.get("Relation Name", "")
            for node in nodes
            if "Seq Scan" in node["Node Type"]
            and node.get("Actual Rows", 0) + node.get("Rows Removed by Filter", 0) > 0
        ]
        record_property("execution_ms", round(plan["Execution Time"], 2))
        assert positions_read <= WINDOW_ROWS, (positions_read, plan["Execution Time"])
        assert not [table for table in scanned if table.startswith(("journal_entries", "journal_paths"))], scanned
        assert plan["Execution Time"] < 50, plan["Execution Time"]
