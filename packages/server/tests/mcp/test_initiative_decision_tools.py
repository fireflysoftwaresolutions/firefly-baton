"""A decision asked in an initiative through the MCP tools, against the running server on PostgreSQL 17 on both
protocol versions (contracts/mcp.md, AC-135): ``baton_inbox`` names the initiative where an inbox line names where
its item is, the name through ``sanitize_inline()``, and answers ``listInbox``'s page; ``baton_answer`` answers the
decision with its initiative."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_direct_record import checked
from packages.server.tests.integration.test_initiative_decisions import asked, keyed, refunds
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import VERSIONS, connected, http, text_of

pytestmark = pytest.mark.asyncio(loop_scope="module")


@pytest.mark.parametrize("version", VERSIONS)
async def test_the_inbox_names_the_initiative_and_an_answer_carries_it(
    version: str, application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """Ben asks Ana a guided decision in the refunds initiative and takes one himself; Ana's agent reads its inbox,
    whose decision line names the initiative, and Ben's agent changes his own decision's option."""
    place = await refunds(baton, organization)
    anas, bens = await issue(organization), await issue(organization, member=place.ben)
    initiative, url = encode("ini", place.initiative), application.url
    async with http(bens) as rest:
        waiting = checked(
            await rest.post(
                f"{url}/v1/decisions",
                json=asked(initiative=initiative, mode="guided", addressee=encode("mbr", organization.member_id)),
                headers=keyed(),
            ),
            "createDecision",
            201,
        )
        taken = checked(
            await rest.post(f"{url}/v1/decisions", json=asked(initiative=initiative), headers=keyed()),
            "createDecision",
            201,
        )
    async with connected(url, anas, version) as client:
        inbox = await client.call_tool("baton_inbox", {})
    async with http(anas) as rest:
        listed = checked(await rest.get(f"{url}/v1/inbox"), "listInbox", 200)
    async with connected(url, bens, version) as client:
        handle = ((await client.call_tool("baton_session", {})).structured_content or {})["session"]["id"]
        changed = await client.call_tool("baton_answer", {"session": handle, "decision": taken["id"], "chosen": "A"})

    assert not inbox.is_error, text_of(inbox)
    assert [line for line in text_of(inbox).split("\n") if waiting["id"] in line] == [
        f"- decision {waiting['id']}: A decision waits for you; the options are on it. (actions: open, decide, done) "
        "(in initiative Refunds)"
    ]
    assert inbox.structured_content == listed
    assert not changed.is_error, text_of(changed)
    answer = changed.structured_content or {}
    assert (answer["id"], answer["initiative"], answer["project"], answer["chosen"]) == (
        taken["id"],
        initiative,
        None,
        "A",
    )
