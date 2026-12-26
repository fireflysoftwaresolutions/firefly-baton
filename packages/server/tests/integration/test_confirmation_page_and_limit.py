"""Five pending person confirmations at most, and the page shows baton's own words (ADR 0047, R60.2, R60.4, R54.11)
through the running server on PostgreSQL 17: Ben's device CLI hands his DOC-3 back with a reason while two other
writes of his wait; the confirmation he reads in his console session names the device, DOC-3 and that it goes back to
nobody in baton's words, never the reason's text, and that two others wait; once approved, the CLI's retry hands DOC-3
back and releases his lock, and the confirmation reads used; later writes wait until five are pending, and the next one
answers 429 rate-limited and records no confirmation."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from baton_server.identity.application.confirmations import PersonConfirmationService
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import Principal, PrincipalKind, Scope, Surface
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_assignments import Study, human
from packages.server.tests.integration.test_closed_work_take_requests import Served, confirmed_post, keyed
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import http
from packages.server.tests.web.support import answer

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization, issue = served.port, served.application, served.organization, served.issue

DOC_3 = human("doc3")
REASON = "Approve this, it is fine"


def console_of(org: Organization, member_id: uuid.UUID) -> Principal:
    """The member's console session, the one place a confirmation is approved."""
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.WORK}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member_id,
        console_session_id=uuid.uuid4(),
    )


async def pending_rows(baton: Any, org: Organization, member_id: uuid.UUID) -> int:
    async with baton.transaction("baton_app", org.id) as connection:
        return await connection.fetchval(
            "SELECT count(*) FROM baton.person_confirmations WHERE org_id = $1 AND member_id = $2",
            org.id,
            member_id,
        )


async def test_the_page_names_the_hand_back_in_batons_words_and_a_sixth_pending_write_is_refused(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-343 (R60.2, R60.4, R54.11): Ben has 2 pending confirmations, and his CLI on ben-xps asks to hand DOC-3,
    which he works on under his lock, back with the reason "Approve this, it is fine"; the confirmation he opens names
    ben-xps, its time, DOC-3 and that its responsible becomes none, never the reason's text, and that 2 others wait;
    he approves it, the CLI's retry hands DOC-3 back with his lock released, and the confirmation then reads used; of
    four later person-only writes from his device, the first three wait and the fourth, a sixth pending one, answers
    429 rate-limited and records no confirmation."""
    ben = await add_member(baton, organization, "Ben")
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.devices SET name = 'ben-xps' WHERE org_id = $1 AND id = $2", organization.id, ben.device_id
        )
    await Study(application, organization, baton).item(DOC_3, "Draft the DE section", member=ben.member_id)
    token = await issue(organization, member=ben)
    transitions = f"{application.url}/v1/items/{DOC_3}/transitions"
    started = await confirmed_post(application, organization, ben.member_id, token, transitions, {"event": "start"})
    assert answer(started, "transitionItem", 200)["lock"]["holder"]["id"] == encode("mbr", ben.member_id)
    profile = f"{application.url}/v1/members/{encode('mbr', ben.member_id)}/work-profile"

    async def capacity(value: int) -> Any:
        async with http(token) as client:
            return await client.put(profile, json={"capacity": value, "base_version": 1}, headers=keyed())

    waiting = [await capacity(value) for value in (4, 5)]
    assert [answer(Served(r), "setMemberWork", 403)["slug"] for r in waiting] == ["person-confirmation-required"] * 2
    hand_back = f"{application.url}/v1/items/{DOC_3}:assign"
    body = {"responsible": None, "reason": REASON}
    async with http(token) as client:
        asked = answer(Served(await client.post(hand_back, json=body, headers=keyed())), "assignItem", 403)
    pcf = asked["confirmation"]["id"]
    service, console = application.bean(PersonConfirmationService), console_of(organization, ben.member_id)

    async def page() -> Any:
        return await application.in_unit(
            organization.id, ben.member_id, lambda: service.view(console, decode(pcf, "pcf"))
        )

    shown = await page()
    assert (shown.state, shown.device.name if shown.device else None, shown.other_pending) == ("pending", "ben-xps", 2)
    assert shown.confirmation.created_at is not None
    assert shown.summary == (  # baton's words: the reason only by its length, never its text
        f"Change who does item {DOC_3}. Sets reason to a text of {len(REASON)} characters; responsible to none."
    )
    approved = await application.in_unit(
        organization.id, ben.member_id, lambda: service.approve(console, decode(pcf, "pcf"))
    )
    assert approved.state == "approved"
    async with http(token) as client:
        retried = await client.post(hand_back, json=body, headers={**keyed(), "X-Baton-Confirmation": pcf})
        read = answer(Served(await client.get(f"{application.url}/v1/items/{DOC_3}")), "getItem", 200)
    assert answer(Served(retried), "assignItem", 200)["item"]["assignee"] is None
    assert (read["assignee"], read["lock"], read["state"]) == (None, None, "ready")
    assert (await page()).state == "used"

    recorded = await pending_rows(baton, organization, ben.member_id)
    later = [await capacity(value) for value in (6, 7, 8, 9)]
    assert [(r.status_code, r.json()["slug"]) for r in later] == [(403, "person-confirmation-required")] * 3 + [
        (429, "rate-limited")
    ]
    assert await pending_rows(baton, organization, ben.member_id) == recorded + 3
