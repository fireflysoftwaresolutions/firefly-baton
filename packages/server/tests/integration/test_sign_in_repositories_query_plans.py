# ruff: noqa: E501
# The data set and the statements are SQL, written as the repositories send them.
"""The sign-in repositories' reads and writes stay index probes as people, domains and links grow.

The data set of the sign-in schema's plans (50 organizations, 5,000 members, 7,500 identities, 2,000 domains, 5,000
team memberships) is loaded with 5,000 identity links, then analyzed. Each statement is the one
``identity.adapters.persistence.sign_in`` (and ``SqlTeams``' source-aware reads) sends, with the parameters it binds,
planned as ``baton_app`` with the tenant policy on, as its generic plan: none may scan a table that grows with
people, and each must probe the index written for it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from packages.server.tests.integration.conftest import BatonDatabase
from packages.server.tests.integration.test_sign_in_schema_query_plans import DATA, generic_plan

LINKS = r"""
DO $links$
DECLARE
  nil uuid := '00000000-0000-0000-0000-000000000000';
  began timestamptz := now() - interval '400 days';
BEGIN
  INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment)
  SELECT md5('org' || o)::uuid, md5('reason' || o)::uuid, 'reason', md5('member' || o || ':1')::uuid,
         'Moving to the company provider', '\x00000000000000000000000000000000'::bytea, sha256(convert_to('reason' || o, 'UTF8'))
    FROM generate_series(1, 50) o;
  -- a link per member: used by the half with an identity at the provider, expired or open for the rest
  INSERT INTO baton.identity_links (org_id, id, member_id, provider_id, state, created_by_member_id, reason_text_id,
                                    created_at, expires_at, used_at, identity_id, sys_from_txn, sys_from_at)
  SELECT md5('org' || o)::uuid, md5('link' || o || ':' || m)::uuid, md5('member' || o || ':' || m)::uuid,
         md5('provider' || o)::uuid, CASE WHEN m <= 50 THEN 'used' WHEN m <= 80 THEN 'expired' ELSE 'open' END,
         md5('member' || o || ':1')::uuid, md5('reason' || o)::uuid, began + m * interval '1 hour',
         began + m * interval '1 hour' + interval '7 days', CASE WHEN m <= 50 THEN began + m * interval '1 hour' END,
         CASE WHEN m <= 50 THEN md5('own' || o || ':' || m)::uuid END, nil, began
    FROM generate_series(1, 50) o, generate_series(1, 100) m;
END
$links$;
"""

GROWING = {
    "member_identities",
    "verified_domains",
    "members",
    "team_members",
    "identity_group_mappings",
    "identity_links",
}
"""Tables whose rows grow with people, domains and links; organizations and providers hold one row per organization."""


def walk_names(nodes: list[dict[str, Any]]) -> list[tuple[str, str | None]]:
    return [(node["Node Type"], node.get("Index Name") or node.get("Relation Name")) for node in nodes]


def assert_probes(nodes: list[dict[str, Any]], *indexes: str) -> None:
    """No full scan of a growing table, and a probe of one of ``indexes``."""
    scanned = [
        node["Relation Name"] for node in nodes if node["Node Type"] == "Seq Scan" and node["Relation Name"] in GROWING
    ]
    assert scanned == [], f"full scans of {scanned}"
    assert set(indexes) & {node.get("Index Name") for node in nodes}, walk_names(nodes)


@pytest.fixture(scope="module")
def loaded(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    database = database_factory("baton_sign_in_repository_plans")

    async def load() -> None:
        async with database.connect() as connection:
            async with connection.transaction():
                await connection.execute("SET LOCAL session_replication_role = replica")
                await connection.execute(DATA)
                await connection.execute(LINKS)
            await connection.execute(
                "ANALYZE baton.organizations, baton.members, baton.identity_providers, baton.member_identities, "
                "baton.verified_domains, baton.identity_group_mappings, baton.team_members, baton.identity_links, "
                "baton.texts"
            )

    database.run(load())
    return database


@pytest.mark.parametrize(
    ("sql", "types", "indexes"),
    [
        pytest.param(
            "SELECT * FROM baton.member_identities WHERE org_id = $1 AND member_id = ANY ($2) AND unlinked_at IS NULL "
            "ORDER BY member_id, linked_at, id",
            ("uuid", "uuid[]"),
            ("member_identities_member_ix",),
            id="the identities of several members",
        ),
        pytest.param(
            "UPDATE baton.member_identities SET unlinked_at = now(), unlinked_reason = $3 "
            "WHERE org_id = $1 AND provider_id = $2 AND unlinked_at IS NULL RETURNING *",
            ("uuid", "uuid", "text"),
            ("member_identities_uq",),
            id="unlinking a removed provider's identities",
        ),
        pytest.param(
            "UPDATE baton.member_identities SET issuer = NULL, subject = NULL, pairwise_sub = NULL, "
            "unlinked_at = coalesce(unlinked_at, now()), unlinked_reason = $3 "
            "WHERE org_id = $1 AND member_id = $2 RETURNING id",
            ("uuid", "uuid", "text"),
            ("member_identities_member_ix",),
            id="erasing a member's identities, linked or not",
        ),
        pytest.param(
            "UPDATE baton.member_identities SET last_sign_in_at = now() WHERE org_id = $1 AND id = $2 AND unlinked_at IS NULL",
            ("uuid", "uuid"),
            ("member_identities_pkey",),
            id="recording a sign-in",
        ),
        pytest.param(
            "SELECT * FROM baton.identity_links WHERE org_id = $1 AND created_at <= $2 "
            "AND (created_at < $2 OR (created_at = $2 AND id > $3)) ORDER BY created_at DESC, id LIMIT 51",
            ("uuid", "timestamptz", "uuid"),
            ("identity_links_list_ix",),
            id="a page of identity links after a cursor",
        ),
        pytest.param(
            "SELECT * FROM baton.identity_links WHERE org_id = $1 AND state = $2 ORDER BY created_at DESC, id LIMIT 51",
            ("uuid", "text"),
            ("identity_links_list_ix",),
            id="the first page of identity links in one state",
        ),
        pytest.param(
            "SELECT * FROM baton.identity_links WHERE org_id = $1 AND member_id = $2 AND provider_id = $3 "
            "AND state = 'open'",
            ("uuid", "uuid", "uuid"),
            ("identity_links_open_uq",),
            id="a member's open link to the provider",
        ),
        pytest.param(
            "UPDATE baton.identity_links SET state = $2 WHERE org_id = $1 AND member_id = $3 AND state = 'open' "
            "RETURNING id",
            ("uuid", "text", "uuid"),
            ("identity_links_open_uq",),
            id="revoking a member's open links",
        ),
        pytest.param(
            "UPDATE baton.identity_links SET state = $2 WHERE org_id = $1 AND expires_at <= now() AND state = 'open' "
            "RETURNING id",
            ("uuid", "text"),
            ("identity_links_expiry_ix", "identity_links_open_uq", "identity_links_list_ix"),
            id="expiring the links that are due",
        ),
        pytest.param(
            "SELECT * FROM baton.verified_domains WHERE org_id = $1 AND removed_at IS NULL AND domain >= $2 "
            "AND (domain > $2 OR (domain = $2 AND id > $3)) ORDER BY domain, id LIMIT 51",
            ("uuid", "text", "uuid"),
            ("verified_domains_org_uq",),
            id="a page of verified domains after a cursor",
        ),
        pytest.param(
            "SELECT domain FROM baton.verified_domains WHERE org_id = $1 AND removed_at IS NULL "
            "AND status IN ($2, $3) AND join_on_verified_email IS true",
            ("uuid", "text", "text"),
            ("verified_domains_org_uq", "verified_domains_pkey"),
            id="the joinable domains",
        ),
        pytest.param(
            "SELECT * FROM baton.verified_domains WHERE org_id = $1 AND removed_at IS NULL "
            "AND (last_checked_at IS NULL OR last_checked_at < $2) ORDER BY last_checked_at NULLS FIRST, id",
            ("uuid", "timestamptz"),
            ("verified_domains_org_uq", "verified_domains_pkey"),
            id="the domains due for their daily lookup",
        ),
        pytest.param(
            "SELECT * FROM baton.identity_group_mappings WHERE org_id = $1 AND provider_id = $2 "
            "ORDER BY group_value, team_id, id",
            ("uuid", "uuid"),
            ("identity_group_mappings_org_id_provider_id_group_value_team_key",),  # the unique constraint's own name
            id="a provider's group mappings",
        ),
        pytest.param(
            "SELECT team_id, role, source FROM baton.team_members WHERE org_id = $1 AND member_id = $2 ORDER BY team_id",
            ("uuid", "uuid"),
            ("team_members_member_ix",),
            id="a member's memberships with their source",
        ),
        pytest.param(
            "SELECT team_id, count(*) FROM baton.team_members WHERE org_id = $1 AND team_id = ANY ($2) AND role = $3 "
            "GROUP BY team_id",
            ("uuid", "uuid[]", "text"),
            ("team_members_pkey",),
            id="the leads of several teams",
        ),
    ],
)
async def test_sign_in_repository_statements_probe_their_index(
    loaded: BatonDatabase, sql: str, types: tuple[str, ...], indexes: tuple[str, ...]
) -> None:
    nodes = await generic_plan(loaded, sql, types, role="baton_app", org=True)
    assert_probes(nodes, *indexes)
