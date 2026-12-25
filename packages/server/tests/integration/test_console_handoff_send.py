"""A claim handed over from the console inbox through the running server on PostgreSQL 17 (R35.1, R35.5): Ana,
signed in to the console, answers Ben's request for the quarterly report's drafts, which her laptop session holds,
with Hand it over. The console's request names the receiver, the project, the claim with its fencing token and the
current state, and no sending session: the person sends it from the console, so the handoff is hers, and the claim
rides in it until it expires. A console that names her laptop session as the sending session answers 404 like an
unknown session (``createHandoff``, D613) and proposes nothing, which is why the console leaves it out."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_console_claim_release import console_headers, laptop_claim, post
from packages.server.tests.integration.test_delegated_session import laptop_session
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Member,
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def held_by_laptop(
    served: Running, org: Organization, issued: Callable[..., Any], baton: Any
) -> tuple[uuid.UUID, uuid.UUID, int, Member]:
    """Ana's laptop session holding the drafts, its claim and fencing token, and Ben, who asked for them."""
    device = await issued(org)
    laptop = await laptop_session(served, device, org)
    claim_id, token = await laptop_claim(served, org, device, laptop)
    return laptop, claim_id, token, await add_member(baton, org, "Ben")


def hand_over(org: Organization, ben: Member, claim_id: uuid.UUID, token: int) -> dict[str, Any]:
    """The body the console's Hand it over posts, as the inbox's detail builds it."""
    return {
        "receiver": {"kind": "member", "member": encode("mbr", ben.member_id)},
        "project": encode("prj", org.project_id),
        "claims": [{"claim": encode("clm", claim_id), "fencing_token": token}],
        "context": {"current_state": "The drafts of sections 1 to 3 are written."},
    }


async def carried(baton: Any, org: Organization, claim_id: uuid.UUID) -> tuple[Any, ...]:
    """The claim's state, its holder session, the handoff carrying it, and how many handoffs exist."""
    async with baton.transaction("baton_app", org.id) as connection:
        claim = await connection.fetchrow(
            "SELECT state, holder_session_id, carried_by_handoff_id FROM claims WHERE org_id = $1 AND id = $2",
            org.id,
            claim_id,
        )
        handoffs = await connection.fetchval("SELECT count(*) FROM handoffs WHERE org_id = $1", org.id)
    assert claim is not None
    return claim["state"], claim["holder_session_id"], claim["carried_by_handoff_id"], handoffs


async def test_the_console_hands_over_a_claim_its_members_laptop_session_holds_without_naming_that_session(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    laptop, claim_id, token, ben = await held_by_laptop(application, organization, issue, baton)
    headers = await console_headers(application, organization)

    answer = await post(application, "/v1/handoffs", hand_over(organization, ben, claim_id, token), headers)

    assert answer.status_code == 201, answer.text
    handoff = answer.json()
    sender = handoff["sender"]
    assert (handoff["state"], handoff["sender_kind"], sender["member"]["id"], sender.get("session")) == (
        "proposed",
        "member",
        encode("mbr", organization.member_id),
        None,
    ), "Ana sends it from the console herself, so the handoff names no sending session"
    assert handoff["receiver"]["member"]["id"] == encode("mbr", ben.member_id)
    state, holder, carrier, _ = await carried(baton, organization, claim_id)
    assert (state, holder, encode("hof", carrier) if carrier else None) == ("granted", laptop, handoff["id"]), (
        "the laptop session keeps the claim, carried by the handoff until Ben accepts"
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        told = await connection.fetchval(
            "SELECT count(*) FROM inbox_items WHERE org_id = $1 AND member_id = $2 AND ref_type = 'handoff'",
            organization.id,
            ben.member_id,
        )
    assert told == 1, "Ben's inbox holds the handoff"


async def test_a_console_naming_its_members_laptop_session_as_the_sender_is_refused_and_carries_nothing(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    laptop, claim_id, token, ben = await held_by_laptop(application, organization, issue, baton)
    headers = await console_headers(application, organization)
    before = await carried(baton, organization, claim_id)

    answer = await post(
        application,
        "/v1/handoffs",
        {**hand_over(organization, ben, claim_id, token), "session": encode("ses", laptop)},
        headers,
    )

    assert answer.status_code == 404, answer.text
    assert answer.json()["type"].endswith("/not-found")
    assert await carried(baton, organization, claim_id) == before == ("granted", laptop, None, before[3]), (
        "nothing is proposed and the laptop session keeps the claim, carried by nothing"
    )
