"""Work that closes withdraws its take requests (R56.8) through the running server on PostgreSQL 17: Ben asks from
his CLI to take Ana's section of the market study, approving the request in the console as a device token's person-only
write needs; Ana starts the section and closes it done; baton withdraws Ben's request with the reason ``unit_closed``,
journaled by the system, tells Ben the section is done and closes Ana's inbox copy of it; a new take request for the
closed section is refused naming its state."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode
from baton_server.identity.application.confirmations import PersonConfirmationService
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import Principal, PrincipalKind, Scope, Surface
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_assignments import Study, human
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import http
from packages.server.tests.web.support import answer

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization, issue = served.port, served.application, served.organization, served.issue

DOC_3 = human("doc3")


class Served:
    """A served answer in the shape the contract check reads."""

    def __init__(self, response: Any) -> None:
        self.status_code, self.headers, self.body = response.status_code, response.headers, response.content


def keyed() -> dict[str, str]:
    return {"Idempotency-Key": uuid.uuid4().hex}


async def confirmed_post(
    application: Running, org: Organization, member_id: uuid.UUID, token: str, url: str, body: dict[str, Any]
) -> Served:
    """A device CLI's write: sent once, and when only the person may make it, approved by that person in a console
    session and sent again with its confirmation (ADR 0047)."""
    async with http(token) as client:
        first = await client.post(url, json=body, headers=keyed())
        problem = first.json() if first.status_code == 403 else {}
        if problem.get("slug") != "person-confirmation-required":
            return Served(first)
        console = Principal(
            org_id=org.id,
            kind=PrincipalKind.MEMBER,
            scopes=frozenset({Scope.READ, Scope.WORK, Scope.INBOX}),
            trust=TrustLevel.CONSOLE,
            surface=Surface.CONSOLE,
            member_id=member_id,
            console_session_id=uuid.uuid4(),
        )
        confirmation = decode(problem["confirmation"]["id"], "pcf")
        service = application.bean(PersonConfirmationService)
        await application.in_unit(org.id, member_id, lambda: service.approve(console, confirmation))
        headers = {**keyed(), "X-Baton-Confirmation": problem["confirmation"]["id"]}
        return Served(await client.post(url, json=body, headers=headers))


async def test_closing_work_withdraws_its_take_requests_and_a_new_one_is_refused_naming_its_state(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-339 (R56.8): Ben's take request for DOC-3 is open; Ana closes DOC-3 as done; Ben's request is withdrawn by
    baton with the reason ``unit_closed``, Ben is told "DOC-3 is done." and Ana's inbox copy of it closes; a new take
    request for DOC-3 is refused naming its state."""
    ben, study = await add_member(baton, organization, "Ben"), Study(application, organization, baton)
    await study.sql(  # Ana leads the study's team, so she maintains its project and decides take requests there
        "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES (:o, :t, :m, 'lead')",
        o=organization.id,
        t=organization.team_id,
        m=organization.member_id,
    )
    await study.item(DOC_3, "Draft the DE section", member=organization.member_id)
    ana_token, ben_token = await issue(organization), await issue(organization, member=ben)
    take = f"{application.url}/v1/items/{DOC_3}:take"
    asked = answer(await confirmed_post(application, organization, ben.member_id, ben_token, take, {}), "takeItem", 200)
    assert asked["outcome"] == "requested"
    request_ref = asked["request"]["id"]
    request_id = decode(request_ref, "req")

    transitions = f"{application.url}/v1/items/{DOC_3}/transitions"
    for event, state in (("start", "in_progress"), ("done", "done")):
        moved = await confirmed_post(
            application, organization, organization.member_id, ana_token, transitions, {"event": event}
        )
        assert answer(moved, "transitionItem", 200)["state"] == state

    async with http(ben_token) as client:
        read = answer(Served(await client.get(f"{application.url}/v1/requests/{request_ref}")), "getRequest", 200)
        inbox = answer(Served(await client.get(f"{application.url}/v1/inbox")), "listInbox", 200)
    again = answer(await confirmed_post(application, organization, ben.member_id, ben_token, take, {}), "takeItem", 422)
    assert read["state"] == "withdrawn"
    async with baton.transaction("baton_app", organization.id) as connection:
        withdrawn = await connection.fetch(
            "SELECT trust, member_id, payload FROM baton.journal_entries "
            "WHERE org_id = $1 AND type = 'request.withdrawn' AND subject_id = $2",
            organization.id,
            str(request_id),
        )
        copies = await connection.fetch(
            "SELECT member_id, done_at IS NOT NULL AS done FROM baton.inbox_items "
            "WHERE org_id = $1 AND kind = 'request' AND ref_type = 'request' AND ref_id = $2",
            organization.id,
            request_ref,
        )
    [entry] = withdrawn
    assert (entry["trust"], entry["member_id"]) == ("system", None)
    assert json.loads(entry["payload"]) == {"by": None, "reason": "unit_closed"}
    assert [(copy["member_id"], copy["done"]) for copy in copies] == [(organization.member_id, True)]
    told = [(item["kind"], item["summary"]) for item in inbox["items"] if item["ref"] == request_ref]
    assert told == [("notice", f"Your take request was withdrawn: {DOC_3} is done.")]
    assert (again["detail"], again["errors"]) == (
        f"{DOC_3} is done; reopen it first.",
        [{"pointer": "/item", "message": "done"}],
    )
