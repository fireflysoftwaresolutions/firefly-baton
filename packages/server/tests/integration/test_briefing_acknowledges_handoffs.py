"""A session start's briefing acknowledges the pending handoffs it shows their receiver (the handoff state
machine's "briefing shown", contracts/events.md ``handoff.acknowledged``), through the whole served application on
PostgreSQL 17.

Ana hands Lea the survey chapter in the study's project. Lea's next session there starts with a briefing that lists
the handoff, and the handoff moves from proposed to acknowledged, journaled once, by Lea. A read of the briefing
afterwards writes nothing.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_direct_record import checked
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def acknowledgements(baton: Any, org: Organization, handoff: str) -> list[str]:
    """The members named by the ``handoff.acknowledged`` entries journaled for the handoff, oldest first."""
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT payload->>'by' AS by FROM journal_entries "
            "WHERE org_id = $1 AND type = 'handoff.acknowledged' AND subject_id = $2 ORDER BY recorded_at, seq",
            org.id,
            handoff,
        )
    return [row["by"] for row in rows]


async def test_the_receivers_session_start_shows_the_pending_handoff_and_acknowledges_it_once(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    lea = await add_member(baton, organization, "Lea Park")
    lea_token, sender = await issue(organization, member=lea), await issue(organization)
    context = {"current_state": "The survey chapter is drafted.", "next_steps": "Check the panel weights."}
    async with http(sender) as client:
        sent = await client.post(
            f"{application.url}/v1/handoffs",
            json={
                "receiver": {"kind": "member", "member": encode("mbr", lea.member_id)},
                "project": encode("prj", organization.project_id),
                "context": context,
            },
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
    handoff = checked(sent, "createHandoff", 201)
    assert handoff["state"] == "proposed"
    handoff_id = str(handoff["id"])
    async with baton.transaction("baton_app", organization.id) as connection:
        stored = str(await connection.fetchval("SELECT id FROM handoffs WHERE org_id = $1", organization.id))

    start = {
        "host_kind": "claude-code",
        "host_session_id": uuid.uuid4().hex,
        "hooks": "active",
        "repo": {"remote": f"github.com/{organization.slug}/repo", "branch": "main"},
    }
    async with http(lea_token) as client:
        answer = await client.post(
            f"{application.url}/v1/sessions", json=start, headers={"Idempotency-Key": uuid.uuid4().hex}
        )
        started = checked(answer, "startSession", 201)
        session = started["session"]["id"]
        read = checked(await client.get(f"{application.url}/v1/handoffs/{handoff_id}"), "getHandoff", 200)
        briefing = await client.get(f"{application.url}/v1/sessions/{session}/briefing")
        again = checked(await client.get(f"{application.url}/v1/handoffs/{handoff_id}"), "getHandoff", 200)

    assert [shown["id"] for shown in started["briefing"]["pending_handoffs"]] == [handoff_id]
    assert "Pending handoffs for you:" in started["briefing"]["text"]
    assert read["state"] == "acknowledged"
    assert briefing.status_code == 200, briefing.text
    assert (again["state"], again["version"]) == ("acknowledged", read["version"])
    assert await acknowledgements(baton, organization, stored) == [str(lea.member_id)]
