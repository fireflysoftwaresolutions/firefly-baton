"""Revision 0064 on a database at 0063 whose claims have mostly ended: whether a member ever held or waited for a claim
(the board's first time) is one probe of ``claims_member_ix``, whatever the claims' state or project.

1. ``claims_member_ix`` ``(org_id, holder_member_id)`` is valid, built concurrently after the commit.
2. The read of a member whose claims all ended, and of a member who never held one, reads that index and no claim
   row: ``claims_member_live_ix`` holds only granted and waiting claims, so without it the read scanned the table.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable

import pytest

from packages.server.tests.integration.conftest import BatonDatabase, Organization, create_organization, migrate
from packages.server.tests.integration.test_board_query_plans import walk

BEFORE = "0063"

MEMBER_KEY = "CREATE INDEX claims_member_ix ON baton.claims USING btree (org_id, holder_member_id)"

ENDED_CLAIMS = r"""
DO $data$
BEGIN
  -- 30,000 claims of 200 people over 60 days, every one of them ended: released, expired or denied
  INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name, email, sys_from_txn, sys_from_at)
  SELECT '@ORG@', md5('first-time-member' || n)::uuid, 'person', 'active', 'member', 'Member ' || n,
         'member' || n || '@first-time.test', gen_random_uuid(), now() - interval '90 days'
    FROM generate_series(1, 201) n;
  INSERT INTO baton.claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id,
                            holder_member_id, mode, state, source_id, created_via, auto, fencing_token, requested_at,
                            granted_at, hold_until, ended_at, ended_reason, version, sys_from_txn, sys_from_at)
  SELECT '@ORG@', gen_random_uuid(), 'path', 'path:@SOURCE@',
         hashtextextended('baton:claim-scope:@ORG@:path:@SOURCE@', 0), '@PROJECT@', 'session', gen_random_uuid(),
         md5('first-time-member' || (1 + g % 200))::uuid, 'exclusive', x.state, '@SOURCE@', 'hook', true,
         CASE WHEN x.state <> 'denied' THEN 10000000 + g END, x.t, CASE WHEN x.state <> 'denied' THEN x.t END,
         CASE WHEN x.state <> 'denied' THEN x.t + interval '8 hours' END,
         CASE WHEN x.state = 'denied' THEN x.t ELSE x.t + interval '20 minutes' END,
         CASE x.state WHEN 'released' THEN 'released' WHEN 'expired' THEN 'lease' ELSE 'denied' END,
         CASE WHEN x.state = 'denied' THEN 1 ELSE 2 END, gen_random_uuid(), x.t
    FROM (SELECT g, now() - interval '60 days' + g * interval '172 seconds' AS t,
                 CASE WHEN g % 20 = 0 THEN 'denied' WHEN g % 20 < 4 THEN 'expired' ELSE 'released' END AS state
            FROM generate_series(1, 30000) g) x;
END
$data$;
"""
"""Loaded with triggers and keys off, as a restore loads it; member 201 never held a claim."""

FIRST_TIME = "SELECT EXISTS (SELECT 1 FROM baton.claims WHERE org_id = $1 AND holder_member_id = $2)"
"""The board's first-time read (the AI engineer's ``first_time``): no state or project filter."""


@dataclasses.dataclass(frozen=True)
class Loaded:
    database: BatonDatabase
    org: Organization


@pytest.fixture(scope="module")
def loaded(database_factory: Callable[..., BatonDatabase]) -> Loaded:
    database = database_factory("baton_revision_0064", BEFORE)

    async def load() -> Organization:
        org = await create_organization(database)
        async with database.connect() as connection, connection.transaction():
            await connection.execute("SET LOCAL session_replication_role = replica")
            await connection.execute(
                ENDED_CLAIMS.replace("@ORG@", str(org.id))
                .replace("@SOURCE@", str(org.source_id))
                .replace("@PROJECT@", str(org.project_id))
            )
        return org

    org = database.run(load())
    migrate(database, "0064")
    database.run(analyzed(database))
    return Loaded(database, org)


async def analyzed(database: BatonDatabase) -> None:
    async with database.connect() as connection:
        await connection.execute("VACUUM ANALYZE baton.claims")  # the visibility map an index-only read needs


async def test_the_member_key_is_valid(loaded: Loaded) -> None:
    async with loaded.database.connect() as connection:
        index = await connection.fetchrow(
            "SELECT x.indisvalid, pg_get_indexdef(x.indexrelid) AS definition FROM pg_index x "
            "WHERE x.indexrelid = to_regclass('baton.claims_member_ix')"
        )

    assert index is not None
    assert (index["indisvalid"], index["definition"]) == (True, MEMBER_KEY)


@pytest.mark.parametrize(("member", "found"), [(7, True), (201, False)])
async def test_whether_a_member_ever_held_a_claim_is_one_probe_of_the_member_key(
    loaded: Loaded, member: int, found: bool
) -> None:
    async with loaded.database.connect() as connection, connection.transaction():
        member_id = await connection.fetchval("SELECT md5('first-time-member' || $1::int)::uuid", member)
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SET LOCAL plan_cache_mode = force_generic_plan")
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(loaded.org.id))
        await connection.execute(f"PREPARE first_time (uuid, uuid) AS {FIRST_TIME}")
        execute = f"EXECUTE first_time ('{loaded.org.id}', '{member_id}')"
        answer = await connection.fetchval(execute)
        document = json.loads(str(await connection.fetchval(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {execute}")))
        await connection.execute("DEALLOCATE first_time")
    nodes = walk(document[0]["Plan"])
    claims = [node for node in nodes if node.get("Relation Name") == "claims"]

    assert answer is found
    assert [node["Node Type"] for node in claims] == ["Index Only Scan"], claims
    assert [node.get("Index Name") for node in claims] == ["claims_member_ix"]
    assert int(claims[0]["Actual Rows"]) == int(found)  # EXISTS stops at the first entry
    assert int(claims[0]["Heap Fetches"]) <= 1
