"""Identity links follow the organization's journal retention (the Compliance reviewer's finding on sign-in records;
data-model.md, "Retention, partitions and erasure"): the nightly ``IdentityLinkRetention`` removes the links whose
7 days ended before the cutoff, used, revoked or expired, and journals each batch as ``retention.state_removed``.
A link is tracked state, so its last version stays in history for ``as_of`` reads; a legal hold removes nothing.
A batch reads the organization's ended links on ``identity_links_age_ix`` (revision 0068), never the table whole.
"""

from __future__ import annotations

import dataclasses
import json
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest

from baton_server.identity.application.sign_in_jobs import IdentityLinkRetention
from baton_server.journal.adapters.persistence import JournalRepository
from baton_server.journal.application.api import Journal
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from baton_server.shared.persistence.maintenance import _IDENTITY_LINK_RETENTION, EndedIdentityLinks
from packages.server.tests.integration.conftest import BatonDatabase, Organization
from packages.server.tests.integration.test_sign_in_repositories_query_plans import LINKS, assert_probes
from packages.server.tests.integration.test_sign_in_schema import add_identity, add_provider, add_text
from packages.server.tests.integration.test_sign_in_schema_query_plans import DATA, generic_plan
from packages.server.tests.integration.units import slice_of


@pytest.fixture
async def retention(baton: BatonDatabase) -> AsyncIterator[IdentityLinkRetention]:
    async with slice_of(baton, JournalRepository, pool_size=3):
        yield IdentityLinkRetention(EndedIdentityLinks(), Journal(JournalRepository(), PostgresDatabaseClock()))


@dataclasses.dataclass(frozen=True)
class Links:
    used: uuid.UUID  # used four months ago
    revoked: uuid.UUID  # revoked four months ago
    expired: uuid.UUID  # nobody used it, its 7 days ended four months ago
    inside: uuid.UUID  # used two months ago
    open: uuid.UUID  # still open


async def keep_three_months(baton: BatonDatabase, org: Organization, *, legal_hold: bool = False) -> None:
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.organizations SET retention_months = 3, legal_hold = $2 WHERE id = $1", org.id, legal_hold
        )


async def links_of(baton: BatonDatabase, org: Organization) -> Links:
    """Ana's links to the company sign-in as they ended (one open link per person and provider at a time), then dated
    by the superuser."""
    ids = Links(*(uuid.uuid4() for _ in dataclasses.fields(Links)))
    ended = (
        (ids.used, "used", "4 months"),
        (ids.revoked, "revoked", "4 months"),
        (ids.expired, "expired", "4 months"),
        (ids.inside, "used", "2 months"),
        (ids.open, "open", None),
    )
    async with baton.transaction("baton_app", org.id) as connection:
        provider = await add_provider(connection, org)
        identity = await add_identity(connection, org, org.member_id, f"https://login.{org.slug}.test/oidc", "ana")
        for link, state, _ in ended:
            await connection.execute(
                "INSERT INTO baton.identity_links (org_id, id, member_id, provider_id, state, created_by_member_id, "
                "reason_text_id, expires_at, used_at, identity_id) VALUES ($1, $2, $3, $4, $5::text, $3, $6, "
                "now() + interval '7 days', CASE WHEN $5::text = 'used' THEN now() END, "
                "CASE WHEN $5::text = 'used' THEN $7::uuid END)",
                org.id,
                link,
                org.member_id,
                provider,
                state,
                await add_text(connection, org, "Move Ana to the company sign-in"),
                identity,
            )
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")  # dating rows back, as a restore would
        for link, _, ago in ended:
            if ago is None:
                continue
            await connection.execute(
                "UPDATE baton.identity_links SET created_at = now() - $3::text::interval - interval '7 days', "
                "expires_at = now() - $3::text::interval, used_at = used_at - $3::text::interval - interval '6 days' "
                "WHERE org_id = $1 AND id = $2",
                org.id,
                link,
                ago,
            )
    return ids


async def remaining(baton: BatonDatabase, org: Organization) -> set[uuid.UUID]:
    async with baton.connect() as connection:
        rows = await connection.fetch("SELECT id FROM baton.identity_links WHERE org_id = $1", org.id)
    return {row["id"] for row in rows}


async def test_links_that_ended_before_the_cutoff_go_journaled_and_their_last_versions_stay_in_history(
    baton: BatonDatabase, retention: IdentityLinkRetention, organization: Organization
) -> None:
    await keep_three_months(baton, organization)
    links = await links_of(baton, organization)

    removed = await retention.remove_past_retention()
    async with baton.connect() as connection:
        entry = await connection.fetchrow(
            "SELECT payload, trust FROM baton.journal_entries WHERE org_id = $1 AND type = 'retention.state_removed'",
            organization.id,
        )
        history = await connection.fetch(
            "SELECT id, state FROM baton.identity_links_history WHERE org_id = $1 AND id = ANY($2::uuid[])",
            organization.id,
            [links.used, links.revoked, links.expired],
        )

    assert await remaining(baton, organization) == {links.inside, links.open}
    assert removed == 3
    assert entry is not None
    payload = json.loads(entry["payload"])
    assert (payload["table"], payload["rows"], entry["trust"]) == ("identity_links", 3, "system")
    assert {row["id"]: row["state"] for row in history} == {
        links.used: "used",
        links.revoked: "revoked",
        links.expired: "expired",
    }


async def reasons(baton: BatonDatabase, org: Organization) -> dict[uuid.UUID, tuple[uuid.UUID, Any]]:
    """Each link of ``org`` (removed or not) with its reason text: body, salt, whether erased, commitment."""
    async with baton.connect() as connection:
        rows = await connection.fetch(
            "SELECT DISTINCT l.id, t.id AS text_id, t.body, t.salt, t.erased_at IS NOT NULL AS erased, t.commitment "
            "FROM (SELECT id, reason_text_id FROM baton.identity_links WHERE org_id = $1 "
            "UNION SELECT id, reason_text_id FROM baton.identity_links_history WHERE org_id = $1) l "
            "JOIN baton.texts t ON t.org_id = $1 AND t.id = l.reason_text_id",
            org.id,
        )
    return {row["id"]: (row["text_id"], (row["body"], row["salt"], row["erased"], row["commitment"])) for row in rows}


async def test_a_removed_links_reason_is_erased_and_its_commitment_kept(
    baton: BatonDatabase, retention: IdentityLinkRetention, organization: Organization
) -> None:
    """The reason an admin wrote names the person moved to the company sign-in: it goes with the link, erased as a
    member's erasure erases texts (body and salt cleared, ``erased_at`` set), so its journal entries still verify."""
    await keep_three_months(baton, organization)
    links = await links_of(baton, organization)
    before = await reasons(baton, organization)

    await retention.remove_past_retention()
    after = await reasons(baton, organization)

    erased = {links.used, links.revoked, links.expired}
    assert after.keys() == before.keys() == set(dataclasses.astuple(links))
    for link, (text_id, (body, salt, was_erased, commitment)) in before.items():
        assert not was_erased
        assert after[link] == (
            (text_id, (None, None, True, commitment)) if link in erased else (text_id, (body, salt, False, commitment))
        ), link


async def test_a_legal_hold_keeps_every_link_of_its_organization_only(
    baton: BatonDatabase, retention: IdentityLinkRetention, organization: Organization, other_organization: Organization
) -> None:
    await keep_three_months(baton, organization, legal_hold=True)
    await keep_three_months(baton, other_organization)
    held, other = await links_of(baton, organization), await links_of(baton, other_organization)

    await retention.remove_past_retention()

    assert await remaining(baton, organization) == set(dataclasses.astuple(held))
    assert await remaining(baton, other_organization) == {other.inside, other.open}


REASONS = r"""
-- each link its own reason, as an admin writes one per link, among 2,000 other texts of each organization
INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment)
SELECT l.org_id, md5('link reason' || l.id)::uuid, 'reason', l.created_by_member_id, 'Moving to the company provider',
       '\x00000000000000000000000000000000'::bytea, sha256(convert_to('link reason' || l.id, 'UTF8'))
  FROM baton.identity_links l;
UPDATE baton.identity_links SET reason_text_id = md5('link reason' || id)::uuid;
INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment)
SELECT md5('org' || o)::uuid, md5('note' || o || ':' || n)::uuid, 'body', md5('member' || o || ':1')::uuid, 'A note',
       '\x00000000000000000000000000000000'::bytea, sha256(convert_to('note' || o || ':' || n, 'UTF8'))
  FROM generate_series(1, 50) o, generate_series(1, 2000) n;
"""


@pytest.fixture(scope="module")
def links_at_scale(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    """The sign-in plans' data set (50 organizations, 5,000 members) with a link per member, each with its reason,
    among 105,000 texts, analyzed."""
    database = database_factory("baton_identity_link_retention_plans")

    async def load() -> None:
        async with database.connect() as connection:
            async with connection.transaction():
                await connection.execute("SET LOCAL session_replication_role = replica")
                await connection.execute(DATA)
                await connection.execute(LINKS)
                await connection.execute(REASONS)
            await connection.execute("ANALYZE baton.organizations, baton.members, baton.identity_links, baton.texts")

    database.run(load())
    return database


async def test_a_batch_reads_the_organizations_ended_links_and_their_reasons_on_their_indexes(
    links_at_scale: BatonDatabase,
) -> None:
    """The links on ``identity_links_age_ix``, and the reasons it erases on ``texts_pkey`` by the batch's ids, never
    the organization's texts whole."""
    statement = str(_IDENTITY_LINK_RETENTION).replace(":org_id", "$1").replace(":cutoff", "$2").replace(":limit", "$3")
    nodes = await generic_plan(
        links_at_scale, statement, ("uuid", "timestamptz", "integer"), role="baton_app", org=True
    )

    assert_probes(nodes, "identity_links_age_ix")
    assert [node for node in nodes if node["Node Type"] == "Seq Scan" and node["Relation Name"] == "texts"] == []
    assert "texts_pkey" in {node.get("Index Name") for node in nodes}
