"""A handoff accepted from the console inbox through the running server on PostgreSQL 17 (R16.3, R35.12): the
console names the receiver's live coding session, that session gets the claims, and the journal tells the two
apart: the acceptance came from the web console, the claims went to the coding session."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_console_claim_release import console_headers, post
from packages.server.tests.integration.test_handoff_accept_named_session import handed_to_ana
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def test_a_handoff_accepted_from_the_console_gives_the_coding_session_the_claim_with_a_new_token(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-147: A handoff is accepted from the console inbox: the receiver, signed in to the console, accepts it
    naming her live Claude Code session; that session holds the claim with a new token, and the journal names the
    web console for the acceptance and the Claude Code session as the one that got the claim."""
    laptop, _, claim, handoff = await handed_to_ana(application, organization, issue, baton)
    headers = await console_headers(application, organization)

    answer = await post(application, f"/v1/handoffs/{handoff}:accept", {"session": laptop}, headers)

    assert answer.status_code == 200, answer.text
    async with baton.transaction("baton_app", organization.id) as connection:
        successor = await connection.fetchrow(
            "SELECT id, fencing_token FROM claims WHERE org_id = $1 AND holder_session_id = $2 AND state = 'granted' "
            "AND id <> $3",
            organization.id,
            decode(laptop, "ses"),
            decode(claim["id"], "clm"),
        )
        entry = await connection.fetchrow(
            "SELECT e.device_id, e.device_label, e.trust, e.payload, s.host_kind FROM journal_entries e "
            "JOIN sessions s ON s.org_id = e.org_id AND s.id = e.session_id "
            "WHERE e.org_id = $1 AND e.type = 'handoff.accepted' AND e.subject_id = $2",
            organization.id,
            str(decode(handoff, "hof")),
        )
        laptop_host = await connection.fetchval(
            "SELECT host_kind FROM sessions WHERE org_id = $1 AND id = $2", organization.id, decode(laptop, "ses")
        )
    assert successor is not None, "the Claude Code session holds the claim's successor"
    assert successor["fencing_token"] != claim["fencing_token"]
    assert entry is not None
    assert (entry["device_id"], entry["device_label"], entry["trust"], entry["host_kind"]) == (
        None,
        "web_console",
        "console",
        "direct",
    ), "the acceptance came from the console's own session on the web console"
    payload = entry["payload"] if isinstance(entry["payload"], dict) else json.loads(entry["payload"])
    assert payload["session"] == str(decode(laptop, "ses"))
    assert payload["new_claims"] == [str(successor["id"])]
    assert laptop_host == "claude-code"
