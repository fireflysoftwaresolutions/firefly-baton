"""A team assignment in every member's inbox until one takes it (R37.1), through the running server on PostgreSQL 17:
Lea assigns T-10 of the market study to the team, Ana, Ben and Cara each find it in their inbox, and Ben takes it.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import Principal, PrincipalKind, Scope, Surface
from baton_server.work.application.services import NewItem, WorkService
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_closed_work_take_requests import confirmed_post
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http
from packages.server.tests.mcp.test_reports import join_team

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def assignments(url: str, token: str, item: str) -> list[dict[str, Any]]:
    """The open team assignments of ``item`` in the token's person's inbox."""
    async with http(token) as rest:
        answer = await rest.get(f"{url}/v1/inbox")
    assert answer.status_code == 200, answer.text
    return [
        entry
        for entry in answer.json()["items"]
        if entry["kind"] == "team_assignment" and entry["ref"] == item and entry.get("done_at") is None
    ]


async def test_a_team_assignment_waits_in_each_members_inbox_and_leaves_the_others_when_ben_takes_it(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-132: T-10 is assigned to the team; it is in Ana's, Ben's and Cara's inboxes; Ben takes it from his inbox;
    it leaves Ana's and Cara's, and Ben is its assignee."""
    await join_team(baton, organization)
    lea = await issue(organization)
    people = {name: await add_member(baton, organization, name) for name in ("Ana", "Ben", "Cara")}
    tokens = {name: await issue(organization, member=member) for name, member in people.items()}
    url = application.url
    lea_in_the_console = Principal(
        org_id=organization.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.WORK, Scope.INBOX}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=organization.member_id,
        console_session_id=uuid.uuid4(),
    )
    work = application.bean(WorkService)
    assigned = NewItem(
        type="task",
        title="Benchmark the installers' fees",
        project_id=organization.project_id,
        assignee_team_id=organization.team_id,
    )
    created = await application.in_unit(
        organization.id, organization.member_id, lambda: work.create_item(lea_in_the_console, assigned)
    )
    item = {"id": created.item.human_id}
    waiting = {name: await assignments(url, token, item["id"]) for name, token in tokens.items()}
    assert {name: len(found) for name, found in waiting.items()} == {"Ana": 1, "Ben": 1, "Cara": 1}

    taken = await confirmed_post(
        application,
        organization,
        people["Ben"].member_id,
        tokens["Ben"],
        f"{url}/v1/inbox/{waiting['Ben'][0]['id']}:take",
        {},
    )
    assert taken.status_code == 200, taken.body

    assert await assignments(url, tokens["Ana"], item["id"]) == []
    assert await assignments(url, tokens["Cara"], item["id"]) == []
    async with http(lea) as rest:
        read = await rest.get(f"{url}/v1/items/{item['id']}")
    assert read.status_code == 200, read.text
    assignee = read.json()["assignee"]
    assert (assignee["kind"], assignee["member"]["id"]) == ("person", encode("mbr", people["Ben"].member_id))
