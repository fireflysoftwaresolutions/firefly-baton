"""Revision 0069 on a database at 0068 that holds journal entries: a member's export finds the entries whose payload
names her through ``baton_member_payload_entries`` on ``journal_entries_payload_member_ix`` (D705, D708, D711, D714).

1. The index is valid on the parent and on every partition, built concurrently after the commit.
2. The function answers the organization's entries whose payload names the member and whose attribution does not,
   with each text reference's field and id and never its commitment, and nothing when ``baton.org_id`` is unset or
   names another organization.
3. Its read, planned as its owner ``baton_search`` runs it (a generic plan), takes the index and reads no populated
   partition whole. As ``baton_app`` under the tenant policy the same read scans every partition: ``->>`` is not
   leakproof, so the policy is applied first.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from typing import Any

import pytest

from packages.server.tests.integration.conftest import BatonDatabase, Organization, create_organization, migrate
from packages.server.tests.integration.test_board_query_plans import walk

BEFORE = "0068"
INDEX = "journal_entries_payload_member_ix"
DEFINITION = (
    "CREATE INDEX journal_entries_payload_member_ix ON ONLY baton.journal_entries USING btree "
    "(org_id, ((payload ->> 'member'::text)), recorded_at) WHERE ((payload ->> 'member'::text) IS NOT NULL)"
)

DATA = r"""
DO $data$
BEGIN
  INSERT INTO baton.journal_chains (org_id, id, kind, project_id)
  VALUES ('@ORG@', md5('payload-chain')::uuid, 'project', '@PROJECT@');
  -- 60,000 entries of this month and the next; one in ten names one of 200 people in its payload. 30 name Ana, the
  -- first with a reason; 5 more name her and are hers (member_id), so her own read finds them
  INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, trust,
                                     payload, prev_hash, hash, member_id, text_refs)
  SELECT '@ORG@', md5('payload-chain')::uuid, g,
         date_trunc('month', now()) + interval '20 days' + g * interval '30 seconds', md5('payload-entry' || g)::uuid,
         CASE WHEN g % 10 = 0 OR g <= 35 THEN 'member.role_changed' ELSE 'claim.granted' END, 'organization',
         '@ORG@', 'system',
         CASE WHEN g <= 35 THEN jsonb_build_object('member', '@ANA@')
              WHEN g % 10 = 0 THEN jsonb_build_object('member', md5('payload-member' || (g % 200))::uuid::text)
              ELSE '{}'::jsonb END,
         sha256(int8send(g - 1)), sha256(int8send(g)),
         CASE WHEN g > 30 AND g <= 35 THEN '@ANA@'::uuid END,
         CASE WHEN g = 1 THEN jsonb_build_array(jsonb_build_object('field', 'reason', 'text_id',
                                md5('payload-reason')::uuid::text, 'commitment', repeat('ab', 32)))
              ELSE '[]'::jsonb END
    FROM generate_series(1, 60000) g;
  -- another organization's 10 entries whose payload names the same member id
  INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, trust,
                                     payload, prev_hash, hash)
  SELECT md5('payload-other-org')::uuid, md5('payload-other-chain')::uuid, g,
         date_trunc('month', now()) + interval '20 days' + g * interval '1 minute', gen_random_uuid(),
         'member.role_changed', 'organization', md5('payload-other-org')::uuid::text, 'system',
         jsonb_build_object('member', '@ANA@'), sha256(int8send(g - 1)), sha256(int8send(g))
    FROM generate_series(1, 10) g;
END
$data$;
"""
"""Loaded with triggers and keys off, as a restore loads it, over two monthly partitions."""

FUNCTION = "baton.baton_member_payload_entries(uuid)"


@dataclasses.dataclass(frozen=True)
class Loaded:
    database: BatonDatabase
    org: Organization


@pytest.fixture(scope="module")
def loaded(database_factory: Callable[..., BatonDatabase]) -> Loaded:
    database = database_factory("baton_revision_0069", BEFORE)

    async def load() -> Organization:
        org = await create_organization(database)
        script = DATA.replace("@ORG@", str(org.id)).replace("@ANA@", str(org.member_id))
        script = script.replace("@PROJECT@", str(org.project_id))
        async with database.connect() as connection:
            async with connection.transaction():
                await connection.execute("SET LOCAL session_replication_role = replica")
                await connection.execute(script)
            await connection.execute("VACUUM ANALYZE baton.journal_entries")
        return org

    org = database.run(load())
    migrate(database, "0069")
    database.run(analyzed(database))
    return Loaded(database, org)


async def analyzed(database: BatonDatabase) -> None:
    async with database.connect() as connection:
        await connection.execute("ANALYZE baton.journal_entries")


async def test_the_index_is_valid_on_the_journal_and_on_every_partition(loaded: Loaded) -> None:
    async with loaded.database.connect() as connection:
        parent = await connection.fetchrow(
            "SELECT x.indisvalid AS valid, pg_get_indexdef(x.indexrelid) AS definition FROM pg_index x "
            "WHERE x.indexrelid = to_regclass($1)",
            f"baton.{INDEX}",
        )
        unindexed = await connection.fetch(
            "SELECT child.relname FROM pg_inherits i JOIN pg_class child ON child.oid = i.inhrelid "
            "WHERE i.inhparent = 'baton.journal_entries'::regclass AND NOT EXISTS ("
            "  SELECT 1 FROM pg_inherits ii JOIN pg_index pi ON pi.indexrelid = ii.inhrelid"
            "   WHERE ii.inhparent = to_regclass($1) AND pi.indrelid = child.oid AND pi.indisvalid)",
            f"baton.{INDEX}",
        )

    assert parent is not None, "0069 built no index"
    assert (parent["valid"], parent["definition"]) == (True, DEFINITION)
    assert [row["relname"] for row in unindexed] == []


async def test_the_function_answers_the_entries_whose_payload_alone_names_her_without_commitments(
    loaded: Loaded,
) -> None:
    org, ana = loaded.org, loaded.org.member_id

    async def read(setting: str | None) -> list[Any]:
        async with loaded.database.connect() as connection, connection.transaction():
            await connection.execute("SET LOCAL ROLE baton_app")
            if setting is not None:
                await connection.execute("SELECT set_config('baton.org_id', $1, true)", setting)
            return await connection.fetch(
                "SELECT * FROM baton.baton_member_payload_entries($1) ORDER BY recorded_at, id", ana
            )

    rows = await read(str(org.id))
    expected = await expected_ids(loaded.database)

    assert [row["id"] for row in rows] == expected
    assert list(rows[0].keys()) == [
        "id", "type", "subject_type", "subject_id", "project_id", "session_id", "agent_id", "device_id",
        "on_behalf_member_id", "trust", "payload", "recorded_at", "member_id", "text_refs",
    ]  # fmt: skip
    assert json.loads(rows[0]["text_refs"]) == [{"field": "reason", "text_id": await reason_id(loaded.database)}]
    assert {row["member_id"] for row in rows} == {None}
    assert await read(None) == []
    other = await read(await other_org(loaded.database))
    assert len(other) == 10, "the setting, not the member, decides the organization"


async def test_only_the_application_role_may_run_the_function_never_public_or_the_read_only_role(
    loaded: Loaded,
) -> None:
    """The function reads every organization's entries as its owner and filters by ``baton.org_id`` itself: only
    ``baton_app`` may call it; PUBLIC and ``baton_readonly`` may not."""
    async with loaded.database.connect() as connection:
        allowed = {
            role: await connection.fetchval("SELECT has_function_privilege($1, $2, 'EXECUTE')", role, FUNCTION)
            for role in ("baton_app", "baton_readonly", "public")
        }

    assert allowed == {"baton_app": True, "baton_readonly": False, "public": False}


async def other_org(database: BatonDatabase) -> str:
    async with database.connect() as connection:
        return str(await connection.fetchval("SELECT md5('payload-other-org')::uuid::text"))


async def expected_ids(database: BatonDatabase) -> list[Any]:
    async with database.connect() as connection:
        return [
            row["id"]
            for row in await connection.fetch(
                "SELECT md5('payload-entry' || g)::uuid AS id FROM generate_series(1, 30) g ORDER BY g"
            )
        ]


async def reason_id(database: BatonDatabase) -> str:
    async with database.connect() as connection:
        return str(await connection.fetchval("SELECT md5('payload-reason')::uuid::text"))


async def plan_of(loaded: Loaded, role: str, sql: str) -> list[dict[str, Any]]:
    """The generic plan of ``sql`` (one ``uuid`` parameter, the member) as ``role``, with the organization set."""
    async with loaded.database.connect() as connection, connection.transaction():
        await connection.execute(f"SET LOCAL ROLE {role}")
        await connection.execute("SET LOCAL search_path = pg_catalog, baton, pg_temp")
        await connection.execute("SET LOCAL plan_cache_mode = force_generic_plan")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(loaded.org.id))
        await connection.execute(f"PREPARE payload_read (uuid) AS {sql}")
        document = json.loads(str(await connection.fetchval("EXPLAIN (FORMAT JSON) EXECUTE payload_read (NULL)")))
    return walk(document[0]["Plan"])


async def populated_partitions(loaded: Loaded) -> set[str]:
    async with loaded.database.connect() as connection:
        return {
            row["relname"]
            for row in await connection.fetch(
                "SELECT c.relname FROM pg_class c WHERE c.relnamespace = 'baton'::regnamespace "
                "AND c.relkind = 'r' AND c.relname LIKE 'journal\\_entries\\_y%' AND c.reltuples > 0"
            )
        }


def scans(nodes: list[dict[str, Any]]) -> tuple[set[str], set[str]]:
    used = {node["Index Name"] for node in nodes if "Index Name" in node}
    scanned = {node["Relation Name"] for node in nodes if node["Node Type"] in {"Seq Scan", "Parallel Seq Scan"}}
    return used, scanned


async def test_the_functions_read_takes_the_index_as_its_owner_runs_it(loaded: Loaded) -> None:
    async with loaded.database.connect() as connection:
        source = str(await connection.fetchval("SELECT prosrc FROM pg_proc WHERE oid = $1::regprocedure", FUNCTION))
    assert "p_member" in source
    holding = await populated_partitions(loaded)

    used, scanned = scans(await plan_of(loaded, "baton_search", source.replace("p_member", "$1")))

    assert len(holding) == 2, holding  # the data set spans two populated months
    assert not scanned & holding, (scanned, holding)
    assert any(INDEX in name for name in used), used


async def test_the_same_read_under_the_tenant_policy_scans_every_partition(loaded: Loaded) -> None:
    """Why the read is a function: as ``baton_app`` the policy goes first and ``->>`` is no index condition."""
    async with loaded.database.connect() as connection:
        source = str(await connection.fetchval("SELECT prosrc FROM pg_proc WHERE oid = $1::regprocedure", FUNCTION))
    holding = await populated_partitions(loaded)

    used, scanned = scans(await plan_of(loaded, "baton_app", source.replace("p_member", "$1")))

    assert holding <= scanned, (scanned, holding)
    assert not any(INDEX in name for name in used), used
