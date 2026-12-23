# ruff: noqa: E501
# The data set and the reads are SQL, written as data-model.md writes them.
"""The sign-in lookups and the identity reads stay index probes as people and domains grow.

A data set of 50 organizations, 5,000 members, 7,500 identities, 2,000 domains and 5,000 team memberships is loaded
as a restore loads it, then analyzed. The bodies of ``baton_sign_in_route`` and ``baton_memberships_for_identity``
are read from the catalog and planned as ``baton_resolver`` runs them, and the tenant reads of the callback, the
member page and a group mapping's removal as ``baton_app`` with the tenant policy on. Every plan is the generic one
(``plan_cache_mode = force_generic_plan``), the plan a prepared statement or a SQL function keeps whatever its
arguments: none may scan a table that grows with people, and each must probe the index written for it.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from packages.server.tests.integration.conftest import BatonDatabase

DATA = r"""
DO $data$
DECLARE
  nil uuid := '00000000-0000-0000-0000-000000000000';
  began timestamptz := now() - interval '400 days';
  deployment text := 'https://sign-in.baton.test/realms/baton';
BEGIN
  INSERT INTO baton.organizations (id, slug, name, default_team_id, sys_from_txn, sys_from_at)
  SELECT md5('org' || o)::uuid, 'plans-org-' || o, 'Organization ' || o, md5('team' || o)::uuid, nil, began
    FROM generate_series(1, 50) o;
  INSERT INTO baton.teams (org_id, id, name, sys_from_txn, sys_from_at)
  SELECT md5('org' || o)::uuid, md5('team' || o)::uuid, 'Core', nil, began FROM generate_series(1, 50) o;
  INSERT INTO baton.members (org_id, id, kind, status, display_name, email, oidc_issuer, oidc_subject, sys_from_txn, sys_from_at)
  SELECT md5('org' || o)::uuid, md5('member' || o || ':' || m)::uuid, 'person', CASE WHEN m % 20 = 0 THEN 'deactivated' ELSE 'active' END,
         'Member ' || m, 'm' || m || '@org' || o || '.example', deployment, 'subject-' || o || '-' || m, nil, began
    FROM generate_series(1, 50) o, generate_series(1, 100) m;
  INSERT INTO baton.identity_providers (org_id, id, kind, name, status, issuer, client_id, secret_ciphertext, secret_nonce,
                                        secret_key_id, secret_last4, secret_set_at, groups_from, created_by_member_id,
                                        sys_from_txn, sys_from_at)
  SELECT md5('org' || o)::uuid, md5('provider' || o)::uuid, 'oidc', 'Company sign-in', CASE WHEN o % 2 = 0 THEN 'on' ELSE 'off' END,
         'https://login.org' || o || '.example', 'baton', '\x00'::bytea, '\x000000000000000000000000'::bytea, 'k1', 'wxyz',
         began, 'none', md5('member' || o || ':1')::uuid, nil, began
    FROM generate_series(1, 50) o;
  -- every member's deployment identity, and an identity at the organization's provider for half of them
  INSERT INTO baton.member_identities (org_id, id, member_id, provider_id, issuer, subject, subject_hash, linked_via,
                                       linked_at, sys_from_txn, sys_from_at)
  SELECT md5('org' || o)::uuid, md5('identity' || o || ':' || m)::uuid, md5('member' || o || ':' || m)::uuid, NULL,
         deployment, 'subject-' || o || '-' || m, sha256(convert_to('identity' || o || ':' || m, 'UTF8')), 'backfill',
         began, nil, began
    FROM generate_series(1, 50) o, generate_series(1, 100) m;
  INSERT INTO baton.member_identities (org_id, id, member_id, provider_id, issuer, subject, subject_hash, linked_via,
                                       linked_at, last_sign_in_at, sys_from_txn, sys_from_at)
  SELECT md5('org' || o)::uuid, md5('own' || o || ':' || m)::uuid, md5('member' || o || ':' || m)::uuid,
         md5('provider' || o)::uuid, 'https://login.org' || o || '.example', 'oid-' || o || '-' || m,
         sha256(convert_to('own' || o || ':' || m, 'UTF8')), 'link', began, now() - interval '1 day', nil, began
    FROM generate_series(1, 50) o, generate_series(1, 50) m;
  INSERT INTO baton.verified_domains (org_id, id, domain, status, challenge, verified_at, failing_since, sys_from_txn, sys_from_at)
  SELECT md5('org' || o)::uuid, md5('domain' || o || ':' || k)::uuid, 'd' || k || '.org' || o || '.example',
         CASE WHEN k <= 10 THEN 'verified' WHEN k <= 15 THEN 'failing' WHEN k <= 35 THEN 'pending' ELSE 'lapsed' END,
         repeat('c', 43), CASE WHEN k <= 15 THEN began END, CASE WHEN k BETWEEN 11 AND 15 THEN now() END, nil, began
    FROM generate_series(1, 50) o, generate_series(1, 40) k;
  INSERT INTO baton.identity_group_mappings (org_id, id, provider_id, group_value, team_id, team_role, sys_from_txn, sys_from_at)
  SELECT md5('org' || o)::uuid, md5('mapping' || o || ':' || g)::uuid, md5('provider' || o)::uuid, 'group-' || g,
         md5('team' || o)::uuid, 'member', nil, began
    FROM generate_series(1, 50) o, generate_series(1, 10) g;
  INSERT INTO baton.team_members (org_id, team_id, member_id, role, source, mapping_id, sys_from_txn, sys_from_at)
  SELECT md5('org' || o)::uuid, md5('team' || o)::uuid, md5('member' || o || ':' || m)::uuid, 'member',
         CASE WHEN m <= 50 THEN 'mapping' ELSE 'manual' END,
         CASE WHEN m <= 50 THEN md5('mapping' || o || ':' || (m % 10 + 1))::uuid END, nil, began
    FROM generate_series(1, 50) o, generate_series(1, 100) m;
END
$data$;
"""

GROWING = {"member_identities", "verified_domains", "members", "team_members", "identity_group_mappings"}
"""Tables whose rows grow with people and domains; organizations and providers hold one row per organization."""

ORG = "md5('org2')::uuid"


def walk(node: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = [node]
    for child in node.get("Plans", []):
        nodes.extend(walk(child))
    return nodes


@pytest.fixture(scope="module")
def loaded(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    database = database_factory("baton_sign_in_plans")

    async def load() -> None:
        async with database.connect() as connection:
            async with connection.transaction():
                await connection.execute("SET LOCAL session_replication_role = replica")
                await connection.execute(DATA)
            await connection.execute(
                "ANALYZE baton.organizations, baton.members, baton.identity_providers, baton.member_identities, "
                "baton.verified_domains, baton.identity_group_mappings, baton.team_members"
            )

    database.run(load())
    return database


async def body(database: BatonDatabase, signature: str, parameters: dict[str, str]) -> str:
    """A lookup's SQL body as the catalog holds it, its named parameters replaced by typed positional ones."""
    async with database.connect() as connection:
        source = str(await connection.fetchval("SELECT prosrc FROM pg_proc WHERE oid = $1::regprocedure", signature))
    for name, placeholder in parameters.items():
        assert name in source, f"{signature} no longer reads {name}"
        source = source.replace(name, placeholder)
    return source


async def generic_plan(
    database: BatonDatabase, sql: str, types: tuple[str, ...], *, role: str, org: bool
) -> list[dict[str, Any]]:
    """The generic plan of ``sql`` (parameters of ``types``) as ``role``, with the tenant policy's organization set
    when ``org``: prepared and explained in the simple protocol, so no value of a parameter reaches the planner."""
    async with database.connect() as connection, connection.transaction():
        await connection.execute(f"SET LOCAL ROLE {role}")
        await connection.execute("SET LOCAL search_path = pg_catalog, baton, pg_temp")
        await connection.execute("SET LOCAL plan_cache_mode = force_generic_plan")
        if org:
            await connection.execute(f"SELECT set_config('baton.org_id', {ORG}::text, true)")
        await connection.execute(f"PREPARE lookup ({', '.join(types)}) AS {sql}")
        unknown = ", ".join("NULL" for _ in types)
        document = json.loads(str(await connection.fetchval(f"EXPLAIN (FORMAT JSON) EXECUTE lookup ({unknown})")))
    return walk(document[0]["Plan"])


def assert_probes(nodes: list[dict[str, Any]], *indexes: str) -> None:
    """No full scan of a growing table, and a probe of one of ``indexes``."""
    scanned = [
        node["Relation Name"] for node in nodes if node["Node Type"] == "Seq Scan" and node["Relation Name"] in GROWING
    ]
    assert scanned == [], f"full scans of {scanned}"
    assert set(indexes) & {node.get("Index Name") for node in nodes}, [
        (node["Node Type"], node.get("Index Name") or node.get("Relation Name")) for node in nodes
    ]


async def test_routing_an_email_probes_the_deployment_wide_domain_index(loaded: BatonDatabase) -> None:
    sql = await body(loaded, "baton.baton_sign_in_route(text)", {"p_domain": "$1::text"})
    nodes = await generic_plan(loaded, sql, ("text",), role="baton_resolver", org=False)
    assert_probes(nodes, "verified_domains_deployment_uq")


async def test_the_chooser_probes_the_deployment_identities_across_organizations(loaded: BatonDatabase) -> None:
    sql = await body(
        loaded, "baton.baton_memberships_for_identity(text, text)", {"p_issuer": "$1::text", "p_subject": "$2::text"}
    )
    nodes = await generic_plan(loaded, sql, ("text", "text"), role="baton_resolver", org=False)
    assert_probes(nodes, "member_identities_lookup_ix")
    assert "members_pkey" in {node.get("Index Name") for node in nodes}


@pytest.mark.parametrize(
    ("sql", "types", "indexes"),
    [
        pytest.param(
            "SELECT id, member_id FROM baton.member_identities WHERE org_id = $1::uuid AND provider_id = $2::uuid "
            "AND issuer = $3::text AND subject = $4::text AND unlinked_at IS NULL",
            ("uuid", "uuid", "text", "text"),
            ("member_identities_uq",),
            id="the callback through the organization's provider",
        ),
        pytest.param(
            "SELECT id, member_id FROM baton.member_identities WHERE org_id = $1::uuid AND provider_id IS NULL "
            "AND issuer = $2::text AND subject = $3::text AND unlinked_at IS NULL",
            ("uuid", "text", "text"),
            ("member_identities_uq", "member_identities_lookup_ix"),  # an issuer and subject is nearly unique
            id="the callback through the deployment provider",
        ),
        pytest.param(
            "SELECT id, provider_id, linked_via, last_sign_in_at FROM baton.member_identities "
            "WHERE org_id = $1::uuid AND member_id = $2::uuid AND unlinked_at IS NULL",
            ("uuid", "uuid"),
            ("member_identities_member_ix",),
            id="a member's identities",
        ),
        pytest.param(
            "SELECT member_id FROM baton.team_members WHERE org_id = $1::uuid AND mapping_id = $2::uuid",
            ("uuid", "uuid"),
            ("team_members_mapping_ix",),
            id="the memberships a deleted mapping leaves",
        ),
    ],
)
async def test_tenant_reads_of_identities_and_mappings_probe_their_index(
    loaded: BatonDatabase, sql: str, types: tuple[str, ...], indexes: tuple[str, ...]
) -> None:
    nodes = await generic_plan(loaded, sql, types, role="baton_app", org=True)
    assert_probes(nodes, *indexes)
