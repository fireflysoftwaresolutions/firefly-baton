# ruff: noqa: E501
# The data set and the reads are SQL, written as data-model.md writes them.
"""Revision 0050 on a database that holds data requests: the export's artifact and the indexes of the privacy flow.

A database at 0049 is loaded with 50 organizations of 200 members each and five requests per member (50,000 rows:
mostly completed or refused, at most one open request of each kind per member, a few exports in their download
window), then migrated to 0050. ``data_requests.artifact`` arrives without rewriting the table and its check is
validated after the commit; the four indexes are built concurrently on the rows that exist, so a second open request
of a kind is refused; and the reads of the privacy flow, planned generically as ``baton_app`` runs them with the
tenant policy on, probe the index written for each instead of scanning the table.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

import asyncpg
import pytest

from packages.server.tests.integration.conftest import BatonDatabase, create_organization, migrate

BEFORE = "0049"

DATA = r"""
DO $data$
DECLARE
  nil uuid := '00000000-0000-0000-0000-000000000000';
  began timestamptz := now() - interval '400 days';
BEGIN
  INSERT INTO baton.organizations (id, slug, name, default_team_id, sys_from_txn, sys_from_at)
  SELECT md5('org' || o)::uuid, 'requests-org-' || o, 'Organization ' || o, md5('team' || o)::uuid, nil, began
    FROM generate_series(1, 50) o;
  INSERT INTO baton.teams (org_id, id, name, sys_from_txn, sys_from_at)
  SELECT md5('org' || o)::uuid, md5('team' || o)::uuid, 'Core', nil, began FROM generate_series(1, 50) o;
  INSERT INTO baton.members (org_id, id, kind, status, display_name, email, sys_from_txn, sys_from_at)
  SELECT md5('org' || o)::uuid, md5('member' || o || ':' || m)::uuid, 'person', 'active', 'Member ' || m,
         'm' || m || '@org' || o || '.example', nil, began
    FROM generate_series(1, 50) o, generate_series(1, 200) m;
  -- five requests per member over the last year: 1 an export, open for one member in ten (one in three of those
  -- running), completed and in its download window for another one in ten, completed and downloaded otherwise;
  -- 2 an erasure, approved for one member in fifty, refused otherwise; 3 to 5 completed exports and refused erasures
  INSERT INTO baton.data_requests (org_id, id, kind, member_id, requested_by_member_id, state, approved_by_member_id,
                                   due_at, completed_at, artifact_ref_hash, download_until, downloaded_at, created_at)
  SELECT md5('org' || o)::uuid, md5('request' || o || ':' || m || ':' || r)::uuid,
         CASE WHEN r % 2 = 1 THEN 'export' ELSE 'erasure' END,
         md5('member' || o || ':' || m)::uuid, md5('member' || o || ':' || m)::uuid,
         CASE WHEN r = 1 AND m % 10 = 0 THEN CASE WHEN m % 30 = 0 THEN 'running' ELSE 'requested' END
              WHEN r = 2 AND m % 50 = 0 THEN 'approved'
              WHEN r % 2 = 1 THEN 'completed' ELSE 'refused' END,
         CASE WHEN r = 2 AND m % 50 = 0 THEN md5('member' || o || ':1')::uuid END,
         created + interval '30 days',
         CASE WHEN r % 2 = 1 AND NOT (r = 1 AND m % 10 = 0) THEN created + interval '1 hour' END,
         CASE WHEN r = 1 AND m % 10 = 1 THEN sha256(convert_to('ref' || o || ':' || m, 'UTF8')) END,
         CASE WHEN r = 1 AND m % 10 = 1 THEN created + interval '25 hours' END,
         CASE WHEN r % 2 = 1 AND NOT (r = 1 AND m % 10 IN (0, 1)) THEN created + interval '2 hours' END,
         created
    FROM generate_series(1, 50) o, generate_series(1, 200) m, generate_series(1, 5) r,
         LATERAL (SELECT CASE WHEN r = 1 THEN now() - interval '1 hour' ELSE began + (r * 70 + m % 60) * interval '1 day' END AS created) c;
END
$data$;
"""

ORG = "md5('org2')::uuid"
INDEXES = ("data_requests_open_uq", "data_requests_created_ix", "data_requests_member_ix", "data_requests_due_ix")


def walk(node: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = [node]
    for child in node.get("Plans", []):
        nodes.extend(walk(child))
    return nodes


async def filenode(connection: asyncpg.Connection) -> int:
    found = await connection.fetchval("SELECT pg_relation_filenode('baton.data_requests')")
    assert found is not None
    return int(found)


@pytest.fixture(scope="module")
def migrated(database_factory: Callable[..., BatonDatabase]) -> tuple[BatonDatabase, int, int]:
    """The database at 0049 with the data set, migrated to 0050: the table's file before and after the upgrade."""
    database = database_factory("baton_revision_0050", BEFORE)

    async def load() -> int:
        async with database.connect() as connection:
            async with connection.transaction():
                await connection.execute("SET LOCAL session_replication_role = replica")
                await connection.execute(DATA)
            return await filenode(connection)

    stored_in = database.run(load())
    migrate(database, "0050")

    async def analyze() -> int:
        async with database.connect() as connection:
            await connection.execute("ANALYZE baton.data_requests, baton.members")
            return await filenode(connection)

    return database, stored_in, database.run(analyze())


async def test_0050_adds_the_artifact_to_the_requests_that_exist_without_rewriting_the_table(
    migrated: tuple[BatonDatabase, int, int],
) -> None:
    database, stored_in, stored_after = migrated
    async with database.connect() as connection:
        column = await connection.fetchrow(
            "SELECT data_type, is_nullable, column_default FROM information_schema.columns "
            "WHERE table_schema = 'baton' AND table_name = 'data_requests' AND column_name = 'artifact'"
        )
        rows = await connection.fetchrow(
            "SELECT count(*) AS total, count(artifact) AS with_artifact FROM baton.data_requests"
        )
        validated = await connection.fetchval(
            "SELECT convalidated FROM pg_constraint WHERE conrelid = 'baton.data_requests'::regclass "
            "AND conname = 'data_requests_artifact_ck'"
        )

    assert column is not None
    assert rows is not None
    assert tuple(column) == ("bytea", "YES", None)
    assert (rows["total"], rows["with_artifact"]) == (50_000, 0)
    assert validated is True  # added NOT VALID in the revision, validated after its commit
    assert stored_after == stored_in  # the catalog changed, the table's file did not: no rewrite


async def test_0050_builds_every_index_valid_on_the_rows_that_exist(migrated: tuple[BatonDatabase, int, int]) -> None:
    database, _, _ = migrated
    async with database.connect() as connection:
        found = await connection.fetch(
            "SELECT c.relname, i.indisvalid, i.indisunique, pg_get_expr(i.indpred, i.indrelid) AS predicate "
            "FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
            "WHERE i.indrelid = 'baton.data_requests'::regclass AND c.relname = ANY($1::text[])",
            list(INDEXES),
        )

    by_name = {row["relname"]: row for row in found}
    assert set(by_name) == set(INDEXES)
    assert all(row["indisvalid"] for row in found)
    assert [name for name, row in by_name.items() if row["indisunique"]] == ["data_requests_open_uq"]
    assert "running" in by_name["data_requests_open_uq"]["predicate"]


async def request(
    connection: asyncpg.Connection, org: Any, kind: str, *, state: str = "requested", artifact: bytes | None = None
) -> uuid.UUID:
    request_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.data_requests (org_id, id, kind, member_id, requested_by_member_id, state, due_at, "
        "artifact) VALUES ($1, $2, $3, $4, $4, $5, now() + interval '30 days', $6)",
        org.id,
        request_id,
        kind,
        org.member_id,
        state,
        artifact,
    )
    return request_id


async def test_an_artifact_belongs_to_an_export_only(migrated: tuple[BatonDatabase, int, int]) -> None:
    database, _, _ = migrated
    org = await create_organization(database)
    document = b'{"member": {"display_name": "Ana"}}'
    async with database.transaction("baton_app", org.id) as connection:
        export = await request(connection, org, "export", state="completed", artifact=document)
    with pytest.raises(asyncpg.CheckViolationError, match="data_requests_artifact_ck"):
        async with database.transaction("baton_app", org.id) as connection:
            await request(connection, org, "erasure", state="completed", artifact=document)
    async with database.transaction("baton_app", org.id) as connection:
        stored = await connection.fetchval("SELECT artifact FROM baton.data_requests WHERE id = $1", export)

    assert stored is not None
    assert bytes(stored) == document


@pytest.mark.parametrize("first_state", ["requested", "approved", "running"])
async def test_a_member_has_one_open_request_of_each_kind(
    migrated: tuple[BatonDatabase, int, int], first_state: str
) -> None:
    database, _, _ = migrated
    org = await create_organization(database)
    async with database.transaction("baton_app", org.id) as connection:
        first = await request(connection, org, "export", state=first_state)
        await request(connection, org, "erasure")  # another kind is not the same request
    with pytest.raises(asyncpg.UniqueViolationError, match="data_requests_open_uq"):
        async with database.transaction("baton_app", org.id) as connection:
            await request(connection, org, "export")
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.data_requests SET state = 'completed', completed_at = now() WHERE id = $1", first
        )
        await request(connection, org, "export")  # once the first ended, the member may ask again
        open_exports = await connection.fetchval(
            "SELECT count(*) FROM baton.data_requests WHERE org_id = $1 AND kind = 'export' "
            "AND state IN ('requested', 'approved', 'running')",
            org.id,
        )

    assert open_exports == 1


async def generic_plan(database: BatonDatabase, sql: str, types: tuple[str, ...]) -> list[dict[str, Any]]:
    """The generic plan of ``sql`` as ``baton_app`` with the tenant policy's organization set: prepared and explained
    in the simple protocol, so no value of a parameter reaches the planner."""
    async with database.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SET LOCAL plan_cache_mode = force_generic_plan")
        await connection.execute(f"SELECT set_config('baton.org_id', {ORG}::text, true)")
        await connection.execute(f"PREPARE read ({', '.join(types)}) AS {sql}")
        unknown = ", ".join("NULL" for _ in types)
        document = json.loads(str(await connection.fetchval(f"EXPLAIN (FORMAT JSON) EXECUTE read ({unknown})")))
    return walk(document[0]["Plan"])


@pytest.mark.parametrize(
    ("sql", "types", "indexes"),
    [
        pytest.param(
            "SELECT id, kind, state, created_at FROM baton.data_requests WHERE org_id = $1::uuid "
            "ORDER BY created_at DESC, id LIMIT $2::int",
            ("uuid", "int"),
            ("data_requests_created_ix",),
            id="listDataRequests for an admin, newest first",
        ),
        pytest.param(
            "SELECT id, kind, state, created_at FROM baton.data_requests WHERE org_id = $1::uuid "
            "AND created_at <= $2::timestamptz AND (created_at < $2::timestamptz OR id > $3::uuid) "
            "ORDER BY created_at DESC, id LIMIT $4::int",
            ("uuid", "timestamptz", "uuid", "int"),
            ("data_requests_created_ix",),
            id="listDataRequests for an admin, the page after a cursor",
        ),
        pytest.param(
            "SELECT id, kind, state, created_at FROM baton.data_requests WHERE org_id = $1::uuid "
            "AND member_id = $2::uuid ORDER BY created_at DESC, id LIMIT $3::int",
            ("uuid", "uuid", "int"),
            ("data_requests_member_ix",),
            id="listDataRequests for a member, their own",
        ),
        pytest.param(
            "SELECT id FROM baton.data_requests WHERE org_id = $1::uuid AND member_id = $2::uuid "
            "AND kind = $3::text AND state IN ('requested', 'approved', 'running') LIMIT 1",
            ("uuid", "uuid", "text"),
            ("data_requests_open_uq", "data_requests_member_ix"),  # one member's few requests either way
            id="the member's open request of a kind",
        ),
        pytest.param(
            "SELECT id FROM baton.data_requests WHERE org_id = $1::uuid "
            "AND ((kind = 'export' AND state = 'requested') OR (kind = 'erasure' AND state = 'approved') "
            "OR download_until <= $2::timestamptz) ORDER BY created_at, id LIMIT $3::int",
            ("uuid", "timestamptz", "int"),
            ("data_requests_due_ix",),
            id="the job's due exports, approved erasures and expiries",
        ),
    ],
)
async def test_the_reads_of_data_requests_probe_their_index(
    migrated: tuple[BatonDatabase, int, int], sql: str, types: tuple[str, ...], indexes: tuple[str, ...]
) -> None:
    database, _, _ = migrated
    nodes = await generic_plan(database, sql, types)

    shape = [(node["Node Type"], node.get("Index Name") or node.get("Relation Name")) for node in nodes]
    assert [node for node in nodes if node["Node Type"] == "Seq Scan"] == [], shape
    assert set(indexes) & {node.get("Index Name") for node in nodes}, shape
    assert "Sort" not in {node["Node Type"] for node in nodes}, shape  # the index gives the order: no sort per page
