"""What an erasure leaves of the erased member in the views other people read, through the running server on
PostgreSQL 17 (ADR 0016, R9.10): baton words a person's name, and the name of her device, into inbox summaries it
stores, and an approved erasure rewrites each of them to her pseudonyms in every member's inbox, however the summary
spelled them."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from baton_server.handoffs.application.services import released_notice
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

MARIA = "Maria Fernanda Gonzalez de la Vega Rodriguez y Alvarez-Montenegro"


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


async def test_an_erasure_rewrites_her_name_where_a_notice_cut_it_to_fit(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    baton: Any,
) -> None:
    """The token of Maria's session on her work laptop is revoked while her handoff of five study folders waits for
    Ben. His notice names the five claims it lost, so it cuts her 65-character name to 40 to fit ("Maria Fernanda
    Gonzalez de la Vega Rodr…"). Her erasure leaves no part of her name in his inbox: the cut name reads her
    pseudonym."""
    maria = await add_member(baton, organization, MARIA)
    ben = await add_member(baton, organization, "Ben Okafor")
    lost = released_notice([f"docs/area-{n}/study/**" for n in range(5)], MARIA, "work laptop", token=True, lost=False)
    cut = "Maria Fernanda Gonzalez de la Vega Rodr\u2026"
    assert f"{cut}'s handoff" in lost
    await notice(baton, organization, ben.member_id, lost)

    gone = await erase(application, baton, organization, maria.member_id)

    after = [summary for member, summary in await summaries(baton, organization) if member == ben.member_id]
    assert after == [lost.replace(cut, gone)]


async def test_an_erasure_leaves_another_members_name_that_starts_with_hers(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    baton: Any,
) -> None:
    """Ana, one word, is erased while Ana Ruiz is another member. Ben's inbox reads "Ana Ruiz broke your claim on …"
    and "DOC-3 is no longer yours, changed by Ana": the first is about Ana Ruiz and stays as it is, the second reads
    Ana's pseudonym."""
    ana = await add_member(baton, organization, "Ana")
    await add_member(baton, organization, "Ana Ruiz")
    ben = await add_member(baton, organization, "Ben Okafor")
    broke = "Ana Ruiz broke your claim on report/market-sizing/germany.md"
    await notice(baton, organization, ben.member_id, broke)
    await notice(baton, organization, ben.member_id, "DOC-3 is no longer yours, changed by Ana")

    gone = await erase(application, baton, organization, ana.member_id)

    assert [summary for member, summary in await summaries(baton, organization) if member == ben.member_id] == [
        broke,
        f"DOC-3 is no longer yours, changed by {gone}",
    ]


async def rename_device(baton: Any, org: Organization, device_id: uuid.UUID, name: str) -> None:
    """The device's new name, in a unit of its own: the name before it becomes a version in the device's history."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.devices SET name = $3 WHERE org_id = $1 AND id = $2", org.id, device_id, name
        )


async def test_an_erasure_rewrites_her_device_names_in_other_members_inbox_summaries(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    baton: Any,
) -> None:
    """Lea Park's handoff to Ben waits while her device, named Lea's MacBook Pro then, is revoked, and his inbox
    reads "… because Lea Park's device Lea's MacBook Pro was revoked"; she renames it "studio laptop", whose session's
    token is revoked later. Her erasure leaves neither device name in his inbox: each reads the device's pseudonym."""
    lea = await add_member(baton, organization, "Lea Park")
    ben = await add_member(baton, organization, "Ben Okafor")
    await rename_device(baton, organization, lea.device_id, "Lea's MacBook Pro")
    revoked = released_notice(["report/germany/**"], "Lea Park", "Lea's MacBook Pro", token=False, lost=False)
    assert "Lea Park's device Lea's MacBook Pro was revoked" in revoked
    await notice(baton, organization, ben.member_id, revoked)
    await rename_device(baton, organization, lea.device_id, "studio laptop")
    token = released_notice(["report/france/**"], "Lea Park", "studio laptop", token=True, lost=False)
    await notice(baton, organization, ben.member_id, token)

    gone = await erase(application, baton, organization, lea.member_id)

    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        device = await connection.fetchval(
            "SELECT name FROM baton.devices WHERE org_id = $1 AND id = $2", organization.id, lea.device_id
        )
    assert [summary for member, summary in await summaries(baton, organization) if member == ben.member_id] == [
        revoked.replace("Lea Park", gone).replace("Lea's MacBook Pro", device),
        token.replace("Lea Park", gone).replace("studio laptop", device),
    ]
    assert device == "former device 1"
