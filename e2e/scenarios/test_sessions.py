"""A host's session start registers its session and briefs its agent (R12.1, R29.4): the session-start hook of Claude
Code, and separately of Codex, on Ana's ``ana-mbp`` makes a session for her agent there, and the text the host hands
the model fits in 2,000 characters with the session handle, the line on what baton checks, and the team's work."""

from __future__ import annotations

import pytest

from e2e.harness.hosts import HostKind
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import claim, release, session_handle

CHECKS_LINE = "shell commands that write files are not checked before they run; the git hooks catch them at commit."


@pytest.mark.criteria("AC-56")
@pytest.mark.parametrize("kind", ["claude-code", "codex"])
def test_a_session_start_registers_anas_agent_and_briefs_it_with_bens_claims_and_leas_item(
    acme: Acme, ana: Seat, ben: Seat, kind: HostKind
) -> None:
    """AC-56: Ben holds 2 claims and Lea one item; Ana's host starts and its session-start text lists them."""
    lea, project = acme.members["lea"], acme.project()
    bens_host = ben.host("claude-code")
    bens_session = session_handle(bens_host.start())
    held = [claim(ben.api, project, [pattern], session=bens_session) for pattern in ("src/ledger/**", "docs/fees.md")]
    item = lea.api.call(
        "createItem", body={"project": project.id, "type": "task", "title": "Reconcile the payout ledger"}
    ).expect(201)
    lea.api.call("transitionItem", path={"itemId": item.json()["id"]}, body={"event": "start"}).expect(200)
    anas_host = ana.host(kind)
    try:
        runs = anas_host.start()
        text = "\n".join(line for run in runs for line in run.model_text)
        handle = session_handle(runs)
        sessions = ana.api.call("listSessions", query={"device": ana.device.login.device_id}).expect(200).json()
    finally:
        anas_host.close()
        for one in held:
            release(ben.api, one["claim"]["id"], one["claim"]["fencing_token"])
        bens_host.close()
        lea.api.call(
            "transitionItem", path={"itemId": item.json()["id"]}, body={"event": "cancel", "reason": "end of scenario"}
        ).expect(200)

    registered = only_session(sessions["items"], handle)
    assert (registered["host_kind"], ana.device.name) == (kind, "ana-mbp")
    assert len(text) <= 2_000
    assert f"baton session: {handle}" in text
    assert CHECKS_LINE in text
    assert [pattern for pattern in ("src/ledger/**", "docs/fees.md") if pattern not in text] == []
    assert "Reconcile the payout ledger" in text


def only_session(sessions: list[dict[str, object]], handle: str) -> dict[str, object]:
    [found] = [one for one in sessions if one["id"] == handle]
    return found
