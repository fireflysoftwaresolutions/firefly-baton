"""Revision 0056 on a database at 0054 whose agent worked on two devices: an agent names its device (R46.9, D528).

1. The expand changes no row: the agent seen on two devices stays one agent with no device, and both its sessions
   keep it, until the revision that splits agents by device; the key to devices and the new index are valid.
2. An agent names a device of its own organization, at most one agent per person or service account, host kind and
   device; the label key stays, since the running server's insert names it as its conflict target.
3. Renaming an agent keeps its id and its device, and its history keeps the earlier label (AC-436).
4. Finding the agent of a person, host kind and device reads one entry of ``agents_device_uq``.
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

BEFORE = "0054"

DEVICE_KEY = (
    "CREATE UNIQUE INDEX agents_device_uq ON baton.agents USING btree "
    "(org_id, COALESCE(member_id, service_account_id), host_kind, device_id) WHERE (device_id IS NOT NULL)"
)

RUNNING_INSERT = (
    "INSERT INTO baton.agents (org_id, id, member_id, service_account_id, host_kind, label, created_at, version, "
    "capacity, surfaces) VALUES ($1, $2, $3, NULL, $4, $5, now(), 1, 3, '{}'::text[]) "
    "ON CONFLICT (org_id, coalesce(member_id, service_account_id), host_kind, label) DO NOTHING RETURNING id"
)
"""``SqlAgents.add`` of the server at 0054: its conflict target is the label key, so that key must stay."""

SESSION = (
    "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, source_id, host_kind, "
    "liveness, trust, lease_end) VALUES ($1, $2, $3, $4, $5, $6, $7, 'claude-code', 'heartbeat', 'device_hook', "
    "now() + interval '1 hour')"
)


@dataclasses.dataclass(frozen=True)
class Upgraded:
    database: BatonDatabase
    org: Organization
    second_device_id: uuid.UUID
    session_ids: tuple[uuid.UUID, uuid.UUID]


async def write_before(database: BatonDatabase) -> Upgraded:
    """What a database at 0054 holds: Ana's one Claude Code agent, which worked on her laptop and her desktop."""
    org = await create_organization(database)
    second_device_id, first_session_id, second_session_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.devices (org_id, id, member_id, kind, name, platform) "
            "VALUES ($1, $2, $3, 'local', 'ana-desktop', 'windows')",
            org.id,
            second_device_id,
            org.member_id,
        )
        for session_id, device_id in ((first_session_id, org.device_id), (second_session_id, second_device_id)):
            await connection.execute(
                SESSION,
                org.id,
                session_id,
                org.member_id,
                org.agent_id,
                device_id,
                org.project_id,
                org.source_id,
            )
    return Upgraded(database, org, second_device_id, (first_session_id, second_session_id))


@pytest.fixture(scope="module")
def upgraded(database_factory: Callable[..., BatonDatabase]) -> Upgraded:
    database = database_factory("baton_revision_0056", BEFORE)
    before = database.run(write_before(database))
    migrate(database, "0056")
    return before


async def set_device(database: BatonDatabase, org: Organization, agent_id: uuid.UUID, device_id: uuid.UUID) -> None:
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.agents SET device_id = $3, version = version + 1 WHERE org_id = $1 AND id = $2",
            org.id,
            agent_id,
            device_id,
        )


# -- the expand changes no row --------------------------------------------------------------------------------------
async def test_the_agent_seen_on_two_devices_stays_one_agent_with_both_sessions_until_the_split(
    upgraded: Upgraded,
) -> None:
    org = upgraded.org
    async with upgraded.database.transaction("baton_readonly", org.id, journaled=False) as connection:
        agents = await connection.fetch(
            "SELECT id, device_id, version FROM baton.agents WHERE org_id = $1 AND member_id = $2",
            org.id,
            org.member_id,
        )
        sessions = await connection.fetch(
            "SELECT id, agent_id FROM baton.sessions WHERE org_id = $1 ORDER BY id", org.id
        )
        history = await connection.fetchval("SELECT count(*) FROM baton.agents_history WHERE org_id = $1", org.id)

    assert [(row["id"], row["device_id"], row["version"]) for row in agents] == [(org.agent_id, None, 1)]
    assert {row["id"]: row["agent_id"] for row in sessions} == dict.fromkeys(upgraded.session_ids, org.agent_id)
    assert history == 0  # the revision rewrote no version


async def test_the_key_to_devices_and_the_device_key_are_valid_and_history_keeps_the_column(
    upgraded: Upgraded,
) -> None:
    async with upgraded.database.connect() as connection:
        key = await connection.fetchrow(
            "SELECT convalidated, pg_get_constraintdef(oid) AS definition FROM pg_constraint "
            "WHERE conrelid = 'baton.agents'::regclass AND conname = 'agents_device_id_fk'"
        )
        index = await connection.fetchrow(
            "SELECT x.indisvalid, pg_get_indexdef(x.indexrelid) AS definition FROM pg_index x "
            "WHERE x.indexrelid = to_regclass('baton.agents_device_uq')"
        )
        history = await connection.fetchval(
            "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
            "WHERE attrelid = 'baton.agents_history'::regclass AND attname = 'device_id' AND NOT attisdropped"
        )

    assert key is not None
    assert (key["convalidated"], key["definition"]) == (
        True,
        "FOREIGN KEY (org_id, device_id) REFERENCES baton.devices(org_id, id)",
    )
    assert index is not None
    assert (index["indisvalid"], index["definition"]) == (True, DEVICE_KEY)
    assert history == "uuid"


# -- one agent per person, host kind and device ---------------------------------------------------------------------
async def test_an_agent_names_a_device_of_its_own_organization(upgraded: Upgraded, make_organization: Any) -> None:
    org, other = upgraded.org, await make_organization(upgraded.database)
    for device_id in (uuid.uuid4(), other.device_id):  # no such device; a device of another organization
        async with upgraded.database.transaction("baton_app", org.id, journaled=False) as connection:
            with pytest.raises(asyncpg.ForeignKeyViolationError, match="agents_device_id_fk"):
                await connection.execute(
                    "UPDATE baton.agents SET device_id = $3 WHERE org_id = $1 AND id = $2",
                    org.id,
                    org.agent_id,
                    device_id,
                )


async def test_a_person_has_one_agent_of_a_host_kind_per_device(upgraded: Upgraded, make_organization: Any) -> None:
    org = await make_organization(upgraded.database)
    await set_device(upgraded.database, org, org.agent_id, org.device_id)
    other_host = uuid.uuid4()
    async with upgraded.database.transaction("baton_app", org.id) as connection:
        await connection.execute(  # another host kind on the same device is another agent
            "INSERT INTO baton.agents (org_id, id, member_id, host_kind, device_id) VALUES ($1, $2, $3, 'codex', $4)",
            org.id,
            other_host,
            org.member_id,
            org.device_id,
        )
    async with upgraded.database.transaction("baton_app", org.id, journaled=False) as connection:
        with pytest.raises(asyncpg.UniqueViolationError, match="agents_device_uq"):
            await connection.execute(  # a second label on the same device is not a second agent
                "INSERT INTO baton.agents (org_id, id, member_id, host_kind, label, device_id) "
                "VALUES ($1, $2, $3, 'claude-code', 'research', $4)",
                org.id,
                uuid.uuid4(),
                org.member_id,
                org.device_id,
            )


async def test_the_running_servers_insert_still_finds_its_conflict_target(
    upgraded: Upgraded, make_organization: Any
) -> None:
    org = await make_organization(upgraded.database)
    first, again = uuid.uuid4(), uuid.uuid4()
    async with upgraded.database.transaction("baton_app", org.id) as connection:
        added = await connection.fetchval(RUNNING_INSERT, org.id, first, org.member_id, "codex", "")
        concurrent = await connection.fetchval(RUNNING_INSERT, org.id, again, org.member_id, "codex", "")
        agents = await connection.fetchval(
            "SELECT count(*) FROM baton.agents WHERE org_id = $1 AND host_kind = 'codex'", org.id
        )

    assert (added, concurrent, agents) == (first, None, 1)


# -- renaming ---------------------------------------------------------------------------------------------------------
async def test_renaming_an_agent_keeps_its_id_and_device_and_history_keeps_the_old_label(
    upgraded: Upgraded, make_organization: Any
) -> None:
    org = await make_organization(upgraded.database)  # its agent is Claude Code on ana-mbp, its device
    async with upgraded.database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.agents SET label = 'Fact checker', version = version + 1 WHERE org_id = $1 AND id = $2",
            org.id,
            org.agent_id,
        )
    async with upgraded.database.transaction("baton_readonly", org.id, journaled=False) as connection:
        current = await connection.fetch(
            "SELECT id, label, device_id FROM baton.agents WHERE org_id = $1 AND member_id = $2", org.id, org.member_id
        )
        earlier = await connection.fetch(
            "SELECT version, label, device_id FROM baton.agents_history WHERE org_id = $1 AND id = $2 ORDER BY version",
            org.id,
            org.agent_id,
        )

    assert [(row["id"], row["label"], row["device_id"]) for row in current] == [
        (org.agent_id, "Fact checker", org.device_id)
    ]
    assert [(row["version"], row["label"], row["device_id"]) for row in earlier] == [(1, "", org.device_id)]


# -- the lookup by device ---------------------------------------------------------------------------------------------
PLAN_DATA = r"""
DO $data$
BEGIN
  -- 50 organizations of 200 members, each with a Claude Code and a Codex agent on a device of their own
  INSERT INTO baton.agents (org_id, id, member_id, host_kind, label, device_id, sys_from_txn, sys_from_at)
  SELECT md5('plan-org' || o)::uuid, md5('plan-agent' || o || ':' || n)::uuid,
         md5('plan-member' || o || ':' || (n % 200))::uuid,
         CASE WHEN n < 200 THEN 'claude-code' ELSE 'codex' END, '', md5('plan-device' || o || ':' || n)::uuid,
         gen_random_uuid(), now()
    FROM generate_series(1, 50) o, generate_series(0, 399) n;
END
$data$;
"""

FIND = (
    "SELECT id FROM baton.agents WHERE org_id = $1 AND coalesce(member_id, service_account_id) = $2 "
    "AND host_kind = $3 AND device_id = $4"
)


async def test_finding_the_agent_of_a_person_host_kind_and_device_reads_the_device_key(upgraded: Upgraded) -> None:
    async with upgraded.database.connect() as connection:
        async with connection.transaction():
            await connection.execute("SET LOCAL session_replication_role = replica")  # keys and history aside
            await connection.execute(PLAN_DATA)
        await connection.execute("ANALYZE baton.agents")
        async with connection.transaction():
            await connection.execute("SET LOCAL ROLE baton_app")
            await connection.execute("SET LOCAL plan_cache_mode = force_generic_plan")
            await connection.execute("SELECT set_config('baton.org_id', md5('plan-org7')::uuid::text, true)")
            await connection.execute(f"PREPARE find_agent (uuid, uuid, text, uuid) AS {FIND}")
            document = json.loads(
                str(
                    await connection.fetchval(
                        "EXPLAIN (ANALYZE, FORMAT JSON) EXECUTE find_agent (md5('plan-org7')::uuid, "
                        "md5('plan-member7:5')::uuid, 'codex', md5('plan-device7:205')::uuid)"
                    )
                )
            )
    nodes = walk(document[0]["Plan"])

    assert [node["Node Type"] for node in nodes if node["Node Type"] == "Seq Scan"] == []
    assert [node.get("Index Name") for node in nodes if "Index Name" in node] == ["agents_device_uq"]
    assert sum(int(node.get("Actual Rows", 0)) for node in nodes if "Index Name" in node) == 1
