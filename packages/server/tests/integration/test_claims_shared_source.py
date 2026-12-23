"""Others' claims in a source that two projects share, on PostgreSQL 17 with row-level security (R29.4, D185).

Payments and Billing are bound to the same repository. A Payments session's briefing lists the claims of others in
that source, and only those of Payments: a Billing claim in the same source is neither shown nor counted, as the
waiters of a project the reader may not see are not (least disclosure, the Security engineer's view).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.coordination.application.ports import ClaimFilter
from baton_server.shared.kernel.pagination import PageRequest
from packages.server.tests.integration.test_claim_reads_live import path_claim, session_in, settings
from packages.server.tests.integration.units import in_unit, slice_of

claims = ClaimRepository()


@pytest.fixture
async def coordination(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, ClaimRepository, pool_size=3) as context:
        yield context


async def billing_shares_the_source(baton: Any, org: Any) -> uuid.UUID:
    """A second project, Billing, of the organization's team, bound to the same source as the first."""
    billing = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Billing', $4)",
            org.id,
            billing,
            f"{org.slug}/billing",
            org.team_id,
        )
    return billing


async def moved_to(baton: Any, org: Any, claim_id: uuid.UUID, project_id: uuid.UUID) -> None:
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE claims SET project_id = $3 WHERE org_id = $1 AND id = $2", org.id, claim_id, project_id
        )


async def test_a_briefing_lists_and_counts_only_the_claims_of_its_own_project_in_a_shared_source(
    baton: Any, coordination: Any, organization: Any
) -> None:
    org = organization
    billing = await billing_shares_the_source(baton, org)
    me = await session_in(baton, org)
    ben = await session_in(baton, org)
    payments_claim = await path_claim(baton, org, ben, "src/payments/**")
    billing_claim = await path_claim(baton, org, ben, "src/billing/**")
    await moved_to(baton, org, billing_claim, billing)

    async def others_of(project_id: uuid.UUID) -> tuple[list[uuid.UUID], dict[str, int]]:
        async def read() -> tuple[list[uuid.UUID], dict[str, int]]:
            shown = await claims.others_in_source(
                org.id, org.source_id, besides_session=me, branch_keys=None, limit=10, project_id=project_id
            )
            counted = await claims.others_by_branch(org.id, org.source_id, besides_session=me, project_id=project_id)
            return [claim.id for claim in shown], counted

        return await in_unit(settings(org), read)

    assert await others_of(org.project_id) == ([payments_claim], {"**": 1}), (
        "Billing's claim is neither shown nor counted"
    )
    assert await others_of(billing) == ([billing_claim], {"**": 1}), "each project reads its own claims of the source"


async def test_a_claim_list_reads_only_the_claims_of_the_projects_its_reader_may_see(
    baton: Any, coordination: Any, organization: Any
) -> None:
    """listClaims filters the reader's projects in the read: a page, and the cursor after its last row, hold only
    claims the reader may see, and claims of no project (D185)."""
    org = organization
    billing = await billing_shares_the_source(baton, org)
    ben = await session_in(baton, org)
    payments_claim = await path_claim(baton, org, ben, "src/payments/**", age=dt.timedelta(minutes=2))
    billing_claim = await path_claim(baton, org, ben, "src/billing/**", age=dt.timedelta(minutes=1))
    await moved_to(baton, org, billing_claim, billing)

    async def listed(visible: frozenset[uuid.UUID] | None) -> list[uuid.UUID]:
        page = await in_unit(
            settings(org),
            lambda: claims.list(org.id, ClaimFilter(visible_projects=visible), PageRequest(limit=10)),
        )
        return [claim.id for claim in page.items]

    assert await listed(frozenset({org.project_id})) == [payments_claim]
    assert await listed(frozenset()) == []
    assert await listed(None) == [billing_claim, payments_claim], "newest first"
