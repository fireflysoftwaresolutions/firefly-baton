"""Who may end or move a run, end to end in the shared Acme: a market study's readout, a non-code run.

- AC-423 (R28.4, D453, D423, D533): Lea, a maintainer of the project, ends Ana's run with a reason, and the run and
  its journal entry name her; Ben, a contributor, is refused with a plain 403 that names no person, and the run keeps
  running. The criterion's project is ``acme/market-study-eu``; the shared Acme's project with a maintainer (Lea
  Novak) and a contributor (Ben) is ``acme/payments``, and the run there is a readout all the same.
- The console moves a step of a run in any project it may see (D654), while a session that works in another
  project is refused with 409 ``run-in-another-project`` (D537, D646).
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest

from e2e.harness.api import Api
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import journal

MOVED = "The readout moved to Q1; the study stops here"


def readout(api: Api, project: str) -> dict[str, Any]:
    """Ana's readout run from the console, with its first step still pending."""
    body = {
        "goal": "Write the EU market study readout",
        "project": project,
        "steps": [{"name": "Fact check the market sizes"}, {"name": "Write the readout"}],
    }
    return api.call("startRun", body=body).expect(201).json()


@pytest.mark.criteria("AC-423")
def test_a_maintainer_ends_a_run_and_a_contributors_refusal_names_no_person(acme: Acme) -> None:
    ana, ben, lea = (acme.members[key] for key in ("ana", "ben", "lea"))
    run = readout(ana.api, acme.project().id)

    refused = ben.api.call("endRun", path={"runId": run["id"]}, body={"reason": "Not mine to stop, but it is late"})

    assert refused.status == 403
    shown = json.dumps(refused.json(), ensure_ascii=False)
    for member in acme.members.values():
        assert member.name not in shown, member.name
        assert member.person.email not in shown
    assert ana.api.call("getRun", path={"runId": run["id"]}).expect(200).json()["state"] == "running"

    ended = lea.api.call("endRun", path={"runId": run["id"]}, body={"reason": MOVED}).expect(200).json()

    assert ended["state"] == "ended"  # a step was still open: ended, not done (D423)
    assert ended["ended_by"]["display_name"] == lea.name
    assert MOVED in json.dumps(ended["end_reason"], ensure_ascii=False)
    entries = [entry for entry in journal(lea.api, type="run.ended") if run["id"] in json.dumps(entry)]
    assert len(entries) == 1
    assert entries[0]["payload"]["outcome"] == "ended"
    assert entries[0]["attribution"]["member"]["display_name"] == lea.name


@pytest.mark.criteria("AC-453")
def test_the_console_moves_a_step_of_a_run_in_another_project_than_a_session_works_in(acme: Acme, ana: Seat) -> None:
    """D654: the console's member principal is exempt from the run-project check; Ana's session is not."""
    started = ana.api.call(
        "startSession",
        body={
            "host_kind": "claude-code",
            "host_session_id": f"ana-mbp-{uuid.uuid4()}",
            "hooks": "active",
            "project": acme.project("acme/payments").id,
        },
    ).expect(201)
    in_payments = ana.api.as_token(started.json()["session_token"]["token"])
    run = readout(acme.members["ana"].api, acme.project("acme/ledger").id)
    step = run["steps"][0]["id"]
    path = {"runId": run["id"], "stepId": step}
    try:
        from_session = in_payments.call("transitionStep", path=path, body={"event": "start"})

        assert (from_session.status, from_session.problem) == (409, "run-in-another-project")
        assert "acme/ledger" in from_session.json()["detail"]
        assert ana.api.call("getRun", path={"runId": run["id"]}).expect(200).json()["steps"][0]["state"] == "pending"
        moved = acme.members["ana"].api.call("transitionStep", path=path, body={"event": "start"}).expect(200)
        assert moved.json()["state"] == "running"
    finally:  # the shared Acme keeps no open run of this scenario
        acme.members["ana"].api.call(
            "endRun", path={"runId": run["id"]}, body={"reason": "The scenario is over now"}
        ).expect(200)
