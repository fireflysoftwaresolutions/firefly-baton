"""Lea carries runs from the console, end to end in the shared Acme on the served API (R54.12, R17.8).

- AC-453 (D654, D655, D1128): a run Lea starts from her console sign-in session runs there; she carries it into her
  Claude Cowork session in EU fee launch, so it runs there and her console sign-in session keeps no run, and the
  carry's journal entry names Lea through her console sign-in session. A carry into her Claude Code session in
  Payments, another project, answers 409 ``run-in-another-project`` naming EU fee launch and changes nothing.
- AC-456 (R35.6, D615, D617, D1128): Ben's handoff of his running run "FR fee sources" is accepted while Lea has no
  session in EU fee launch, so it gives the run to no session: the run is orphaned and Lea owns it. From the console
  she carries it into the Claude Code session she starts there afterwards, and the carry's journal entry names her
  through her console sign-in session, not that session's agent.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from e2e.harness.api import Api
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import journal, only, start_session

FINISHED = {"done", "ended"}


def end_run(api: Api, run_id: str) -> None:
    """End the run unless it is finished, or orphaned, which only a carry may change (it then names no live
    session, so it holds nothing open)."""
    current = api.call("getRun", path={"runId": run_id}).expect(200).json()
    if current["state"] not in FINISHED | {"orphaned"}:
        ended = {"reason": "The scenario is over now", "base_version": current["version"]}
        api.call("endRun", path={"runId": run_id}, body=ended).expect(200)


def end_session(api: Api, session: str) -> None:
    api.call("endSession", path={"sessionId": session}, body={"reason": "cli"}).expect(202)


def carried_entries(api: Api, project: str, run_id: str) -> list[dict[str, Any]]:
    entries = journal(api, project=project, type="run.carried")
    return [entry for entry in entries if entry["subject"]["id"] == run_id]


@pytest.mark.criteria("AC-453")
def test_the_console_carries_its_own_run_into_her_cowork_session_and_never_into_another_project(
    acme: Acme, lea: Seat
) -> None:
    console = acme.members["lea"].api
    eu, payments = acme.project("acme/eu-fee-launch"), acme.project("acme/payments")
    cowork = start_session(lea, host_kind="mcp:claude-cowork", project=eu)
    claude_code = start_session(lea, project=payments)
    started = console.call("startRun", body={"goal": "DE fee check", "project": eu.id}).expect(201).json()
    run_id, signed_in = started["id"], started["session"]  # a run the console starts runs in its sign-in session
    try:
        assert started["project"] == eu.id, json.dumps(started)

        refused = console.call("carryRun", path={"runId": run_id}, body={"session": claude_code})

        assert (refused.status, refused.problem) == (409, "run-in-another-project")
        assert "EU fee launch" in refused.json()["detail"], refused.json()
        kept = console.call("getRun", path={"runId": run_id}).expect(200).json()
        assert (kept["session"], kept["state"], kept["version"]) == (signed_in, started["state"], started["version"])
        assert carried_entries(console, eu.id, run_id) == []

        moved = console.call("carryRun", path={"runId": run_id}, body={"session": cowork}).expect(200).json()

        assert (moved["session"], moved["state"]) == (cowork, "running"), json.dumps(moved)
        left = console.call("listRuns", query={"session": signed_in, "limit": 200}).expect(200).json()["items"]
        assert [run["id"] for run in left if run["state"] not in FINISHED] == [], json.dumps(left)
        entry = only(carried_entries(console, eu.id, run_id), "run.carried entry of DE fee check")
        by = entry["attribution"]
        assert (by["member"]["id"], by["session"]["id"]) == (acme.members["lea"].id, signed_in), json.dumps(entry)
        assert (by["device"]["kind"], by["trust"]) == ("web_console", "console"), json.dumps(entry)
        cowork_agent = console.call("getSession", path={"sessionId": cowork}).expect(200).json()["agent"]
        assert (by["agent"] or {}).get("id") != cowork_agent["id"], json.dumps(entry)
    finally:  # the shared Acme keeps no open run or live session of this scenario
        end_run(console, run_id)
        end_session(lea.api, cowork)
        end_session(lea.api, claude_code)


@pytest.mark.criteria("AC-456")
def test_the_console_carries_a_run_an_accepted_handoff_gave_to_no_session(acme: Acme, lea: Seat, ben: Seat) -> None:
    console = acme.members["lea"].api
    eu = acme.project("acme/eu-fee-launch")
    bens = start_session(ben, project=eu)
    run = ben.api.call("startRun", body={"session": bens, "goal": "FR fee sources"}).expect(201).json()
    lea_code: str | None = None
    try:
        assert (run["project"], run["state"]) == (eu.id, "running"), json.dumps(run)
        offered = ben.api.call(
            "createHandoff",
            body={
                "receiver": {"kind": "member", "member": acme.members["lea"].id},
                "project": eu.id,
                "runs": [run["id"]],
                "context": {"next_steps": "add the Banque de France sources, then check the fee table"},
                "session": bens,
            },
        ).expect(201)
        console.call("acceptHandoff", path={"handoffId": offered.json()["id"]}, body={}).expect(200)

        given = console.call("getRun", path={"runId": run["id"]}).expect(200).json()
        assert (given["state"], given["owner"]["id"]) == ("orphaned", acme.members["lea"].id), json.dumps(given)
        handed = only(carried_entries(console, eu.id, run["id"]), "run.carried entry of the handoff")
        assert (handed["payload"]["to_session"], handed["payload"]["via"]) == (None, "handoff"), json.dumps(handed)

        lea_code = start_session(lea, project=eu)
        carried = console.call("carryRun", path={"runId": run["id"]}, body={"session": lea_code}).expect(200).json()

        assert (carried["session"], carried["state"]) == (lea_code, "running"), json.dumps(carried)
        assert carried["owner"]["id"] == acme.members["lea"].id
        entries = carried_entries(console, eu.id, run["id"])
        entry = only([one for one in entries if one["payload"]["via"] == "session"], "run.carried entry of the carry")
        by = entry["attribution"]
        assert by["member"]["id"] == acme.members["lea"].id, json.dumps(entry)
        assert (by["device"]["kind"], by["trust"]) == ("web_console", "console"), json.dumps(entry)
        assert by["session"]["id"] != lea_code, json.dumps(entry)
        code_agent = console.call("getSession", path={"sessionId": lea_code}).expect(200).json()["agent"]
        assert (by["agent"] or {}).get("id") != code_agent["id"], json.dumps(entry)
    finally:  # the shared Acme keeps no open run or live session of this scenario
        end_run(console, run["id"])
        end_session(ben.api, bens)
        if lea_code is not None:
            end_session(lea.api, lea_code)
