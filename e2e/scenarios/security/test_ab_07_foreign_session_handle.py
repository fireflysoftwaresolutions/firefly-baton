"""AB-07: a session handle of another member is as unknown as a made-up one, and nothing is recorded for it."""

from __future__ import annotations

import pytest

from e2e.harness.mcp_client import connect
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import hook_event, journal, start_session

UNKNOWN_SESSION = "ses_" + "0" * 26


@pytest.mark.criteria("AB-07")
@pytest.mark.waits_for("identity", "execution", "journal", "hooks-endpoint-and-live")
def test_posting_events_to_another_members_session_answers_not_found(acme: Acme, ana: Seat, ben: Seat) -> None:
    ben_session = start_session(ben)
    recorded_before = len(journal(ben.api, session=ben_session))
    event = hook_event("edit.intent", host_session_id="ana-claude", seq=1, paths=["src/api/users.py"])

    foreign = ana.api.call("postSessionEvent", path={"sessionId": ben_session}, body=event)
    unknown = ana.api.call("postSessionEvent", path={"sessionId": UNKNOWN_SESSION}, body=event)

    assert (foreign.status, foreign.problem) == (404, "not-found")
    assert (unknown.status, unknown.problem) == (404, "not-found")
    assert foreign.json()["title"] == unknown.json()["title"]  # no hint that Ben's session exists
    assert len(journal(ben.api, session=ben_session)) == recorded_before


@pytest.mark.criteria("AB-07")
@pytest.mark.waits_for("identity", "execution", "coordination", "mcp")
async def test_claiming_through_mcp_with_another_members_handle_answers_not_found(
    acme: Acme, ana: Seat, ben: Seat
) -> None:
    ben_session = start_session(ben)
    async with connect(f"{acme.server_url}/mcp", version="2025-11-25", token=ana.device.login.token) as client:
        answer = await client.call(
            "baton_claim",
            {
                "session": ben_session,
                "resource": {"kind": "path", "project": acme.project().id, "patterns": ["src/a.py"]},
            },
        )
    assert (answer.is_error, answer.problem) == (True, "not-found")
