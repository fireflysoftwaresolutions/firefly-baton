"""What an erasure leaves of the erased member in the views other people read, through the running server on
PostgreSQL 17 (ADR 0016, R9.10): baton words a person's name, and the name of her device, into inbox summaries it
stores, and an approved erasure rewrites each of them to her pseudonyms in every member's inbox, however the summary
spelled them."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from baton_server.privacy.application.work import DataRequestWork, Outcome
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_erasure_inbox_summaries import notice, summaries
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def rename(baton: Any, org: Organization, member_id: uuid.UUID, display_name: str) -> None:
    """The member's new name, in a unit of its own: the name before it becomes a version in her history."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET display_name = $3, version = version + 1 WHERE org_id = $1 AND id = $2",
            org.id,
            member_id,
            display_name,
        )


async def erase(application: Running, baton: Any, org: Organization, member_id: uuid.UUID) -> str:  # noqa: F811
    """Deactivate the member, approve her erasure and run it as the job does; answers the pseudonym it gave her."""
    request = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET status = 'deactivated' WHERE org_id = $1 AND id = $2", org.id, member_id
        )
        await connection.execute(
            "INSERT INTO baton.data_requests (org_id, id, kind, member_id, requested_by_member_id, state, "
            "approved_by_member_id, due_at) VALUES ($1, $2, 'erasure', $3, $3, 'approved', $4, now())",
            org.id,
            request,
            member_id,
            org.member_id,
        )
    work = application.bean(DataRequestWork)
    assert await application.in_unit(org.id, None, lambda: work.process(org.id, request)) is Outcome.ERASED
    async with baton.transaction("baton_app", org.id, journaled=False) as connection:
        return str(
            await connection.fetchval(
                "SELECT display_name FROM baton.members WHERE org_id = $1 AND id = $2", org.id, member_id
            )
        )


async def test_an_erasure_rewrites_the_names_she_had_before_in_other_members_inbox_summaries(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    baton: Any,
) -> None:
    """Lea Svensson breaks a claim of Ben's, and his inbox reads "Lea Svensson broke your claim on …". She renames
    herself Lea Park, then takes DOC-3 from him ("… changed by Lea Park"). Her erasure leaves neither name in his
    inbox: both read her pseudonym, though her member record held only the second name when she was erased."""
    lea = await add_member(baton, organization, "Lea Svensson")
    ben = await add_member(baton, organization, "Ben Okafor")
    await notice(baton, organization, ben.member_id, "Lea Svensson broke your claim on report/market-sizing/germany.md")
    await rename(baton, organization, lea.member_id, "Lea Park")
    await notice(baton, organization, ben.member_id, "DOC-3 is no longer yours, changed by Lea Park")

    gone = await erase(application, baton, organization, lea.member_id)

    assert [summary for member, summary in await summaries(baton, organization) if member == ben.member_id] == [
        f"{gone} broke your claim on report/market-sizing/germany.md",
        f"DOC-3 is no longer yours, changed by {gone}",
    ]
