"""Revision 0077: the sweeper hears of a connector claim at its own end (claims.md, "Leases and effective expiry").

- ``baton_due_organizations`` lists an organization whose only due work is a connector claim past its lease or its
  maximum hold while the chat's session lives, and not one whose connector claim still lives: the sweeper then ends
  the claim, and a waiter behind it is granted.
- ``claims_connector_end_ix`` indexes a connector claim's own end per organization, as the probe and the sweep read
  it, built after the commit; the index on ``lease_end`` alone is gone.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from packages.server.tests.integration.test_claim_reads_live import path_claim, session_in


async def due_organizations(baton: Any) -> set[Any]:
    async with baton.connect("baton_app") as connection:
        return {row[0] for row in await connection.fetch("SELECT baton.baton_due_organizations()")}


async def test_an_organization_whose_connector_claim_ran_out_is_due(
    baton: Any, organization: Any, other_organization: Any
) -> None:
    chat = await session_in(baton, organization)
    await path_claim(baton, organization, chat, "agenda/**", connector_lease=dt.timedelta(seconds=-1))
    others = await session_in(baton, other_organization)
    await path_claim(baton, other_organization, others, "agenda/**", connector_lease=dt.timedelta(minutes=30))

    due = await due_organizations(baton)

    assert organization.id in due
    assert other_organization.id not in due


async def test_an_organization_whose_connector_claim_passed_its_maximum_hold_is_due(
    baton: Any, organization: Any
) -> None:
    chat = await session_in(baton, organization)
    await path_claim(
        baton,
        organization,
        chat,
        "agenda/**",
        hold=dt.timedelta(seconds=-1),
        connector_lease=dt.timedelta(minutes=30),
    )

    assert organization.id in await due_organizations(baton)


async def test_a_connector_claims_own_end_is_indexed_per_organization(baton: Any) -> None:
    async with baton.connect() as connection:
        indexes = {
            row["indexname"]: row["indexdef"]
            for row in await connection.fetch(
                "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'baton' AND tablename = 'claims' "
                "AND indexname IN ('claims_connector_end_ix', 'claims_connector_due_ix')"
            )
        }
        valid = await connection.fetchval(
            "SELECT indisvalid FROM pg_index WHERE indexrelid = 'baton.claims_connector_end_ix'::regclass"
        )
    assert list(indexes) == ["claims_connector_end_ix"]
    assert "(org_id, LEAST(lease_end, hold_until))" in indexes["claims_connector_end_ix"]
    assert "lease_class = 'connector'" in indexes["claims_connector_end_ix"]
    assert valid
