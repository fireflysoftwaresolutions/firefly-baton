"""The requester approves a run's step against its evidence, with the marks of what it uses read first (R37.9, R16.3,
D127, D78).

AC-276: Lea started the run, so its "Review and approve" step waits for her approval once Ben's peer review of the
report passed. The report is built on the finding "DE fees", whose source changed at its fact check. Lea wrote none of
what the step uses. baton opens one approval request to Lea; the step she reads shows the finding's source_changed
mark and her request says she wrote none of its inputs; she approves against Ben's peer review, and the step closes
approved, the run follows its transition to the end, and no approval request stays open.

The criterion's run is the built-in market research playbook; its "review" step is the one that matters here, so the
organization's admin publishes a one-step playbook with that step's checks and approvals (contracts/playbooks/
market-research.v1.json), and Ana, its assignee, records the report under it. The console's words for what this
scenario reads ("Uses 1 finding whose source changed: DE fees.", "Waits for your approval.", "You wrote none of its
inputs.") are the console's unit tests' (step-approval.spec.ts, run-view-model.spec.ts, inbox-detail.spec.ts).
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

import pytest

from e2e.harness.api import Api
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import start_session
from e2e.scenarios.test_findings import record_finding

DE_PASSAGE = "German merchants paid 0.30 percent in 2025."
DE_PASSAGE_NOW = "German merchants paid 0.34 percent in 2025."
REASON = "A market study is approved by whoever asked for it"


def review_and_approve() -> dict[str, Any]:
    """The market research playbook's last step, alone: a peer review of the report, then the requester's approval."""
    return {
        "title": "Review and approve a market study",
        "description": "A peer review of the report, then the requester approves it.",
        "item_type": None,
        "inputs": [],
        "start": "review",
        "steps": [
            {
                "key": "review",
                "name": "Review and approve",
                "performer": {"role": "contributor"},
                "optional": False,
                "instances": "one",
                "entry_criteria": [],
                "inputs": [],
                "results": [],
                "checks": [{"kind": "peer_review", "on": "report", "min": 1}],
                "approvals": [{"count": 1, "role": "requester"}],
                "exit_criteria": [{"type": "checks_passed"}, {"type": "approvals_given"}],
                "outcomes": ["approved", "changes_requested"],
                "transitions": [{"on": "approved", "to": "end"}, {"on": "changes_requested", "to": "review"}],
            }
        ],
    }


def approval_requests(api: Api, step_id: str, state: str) -> list[dict[str, Any]]:
    query = {"direction": "received", "state": state, "limit": 200}
    items = api.call("listRequests", query=query).expect(200).json()["items"]
    return [one for one in items if one["kind"] == "approval" and one["subject"] == f"step:{step_id}"]


def shown_approvals(api: Api, run_id: str, step_id: str) -> list[dict[str, Any]]:
    steps = api.call("getRun", path={"runId": run_id}).expect(200).json()["steps"]
    return list(next(one for one in steps if one["id"] == step_id)["approvals"])


# AC-287: the request reaches Lea alone, so no other member's board links to it.
@pytest.mark.criteria("AC-276", "AC-287")
def test_lea_approves_the_step_she_asked_for_against_bens_peer_review_with_the_changed_source_read_first(
    acme: Acme, ana: Seat, ben: Seat, cara: Seat, lea: Seat
) -> None:
    omar, project = acme.admin.api, acme.project()
    console = {key: acme.members[key].api for key in ("ana", "ben", "lea")}
    name = f"market-study-review-{uuid.uuid4().hex[:8]}"
    omar.call(
        "publishSchemaVersion",
        path={"kind": "playbook", "name": name},
        body={"document": review_and_approve(), "reason": REASON},
    ).expect(201)
    run = (
        lea.api.call(
            "startPlaybookRun",
            path={"namespace": "org", "name": name},
            body={
                "project": project.id,
                "session": start_session(lea, project=project),
                "assignments": {"review": {"member": acme.members["ana"].id}},
            },
        )
        .expect(201)
        .json()
    )
    step_id = run["steps"][0]["id"]
    moves = {"runId": run["id"], "stepId": step_id}
    try:
        console["ana"].call("transitionStep", path=moves, body={"event": "start"}).expect(200)
        de = record_finding(ana.api, acme, "DE fees", "https://example.org/eu/de-fees", DE_PASSAGE)
        details = {
            "uri": "https://docs.acme.example/market-study-eu/report.docx",
            "document_version_id": "v2",
            "content_hash": hashlib.sha256(b"EU market study, version 2").hexdigest(),
        }
        report = (
            console["ana"]
            .call("recordResult", body={"kind": "report", "project": project.id, "details": details, "step": step_id})
            .expect(201)
            .json()
        )
        derived = {
            "from": f"document:{report['id']}",
            "relation": "wasDerivedFrom",
            "to": f"finding:{de['result']['id']}",
        }
        ana.api.call("createTraceLink", body=derived).expect(201)
        (citation,) = de["citations"]
        changed = {
            "citation": citation["id"],
            "outcome": "changed",
            "observed_quote_sha256": hashlib.sha256(DE_PASSAGE_NOW.encode()).hexdigest(),
        }
        cara.api.call(
            "recordCheck",
            path={"resultId": de["result"]["id"]},
            body={"kind": "fact_check", "outcome": "failed", "evidence": {"citations": [changed]}},
        ).expect(201)
        review = (
            console["ben"]
            .call(
                "recordCheck",
                path={"resultId": report["id"]},
                body={
                    "kind": "peer_review",
                    "outcome": "passed",
                    "evidence": {"criteria_checked": ["each figure cited"]},
                },
            )
            .expect(201)
            .json()
        )
        closing = console["ana"].call(
            "transitionStep", path=moves, body={"event": "close", "glyph": "✓", "text": "The report is reviewed."}
        )
        waiting = closing.expect(200).json()
        assert waiting["state"] == "running", waiting
        assert [need["type"] for need in waiting["needs"]] == ["approval"], waiting["needs"]

        (request,) = approval_requests(console["lea"], step_id, "open")
        assert (request["to"]["member"]["id"], request.get("run")) == (acme.members["lea"].id, run["id"]), request
        for other in ("ana", "ben"):
            assert approval_requests(console[other], step_id, "open") == [], f"{other} is asked too"
        read = console["lea"].call("getRequest", path={"requestId": request["id"]}).expect(200).json()
        inputs = read["approver_inputs"]
        # Lea sees the one input the report was derived from, the DE fees finding, and wrote and produced none of it.
        assert inputs["member"]["id"] == acme.members["lea"].id, inputs
        assert (inputs["inputs"], inputs["wrote_count"], inputs["wrote"], inputs["produced"]) == (1, 0, [], []), inputs
        shown = next(
            one
            for one in console["lea"].call("getRun", path={"runId": run["id"]}).expect(200).json()["steps"]
            if one["id"] == step_id
        )
        assert {(mark["mark"], mark["because"]) for mark in shown["marks"]} >= {("source_changed", citation["id"])}

        # The console's inbox answers the request (answerRequest), which records the same approval (D115).
        console["lea"].call(
            "answerRequest", path={"requestId": request["id"]}, body={"approve": True, "evidence": [review["id"]]}
        ).expect(200)
        (approval,) = shown_approvals(console["lea"], run["id"], step_id)
        assert approval["approver"]["member"]["id"] == acme.members["lea"].id
        assert approval["evidence"] == [review["id"]], approval

        after = console["lea"].call("getRun", path={"runId": run["id"]}).expect(200).json()
        (closed,) = after["steps"]
        assert (closed["state"], closed.get("outcome")) == ("done", "approved"), closed
        assert after["state"] == "done", after["state"]
        assert approval_requests(console["lea"], step_id, "open") == []
    finally:  # the shared Acme keeps no open run of this scenario
        if console["lea"].call("getRun", path={"runId": run["id"]}).expect(200).json()["state"] == "running":
            console["lea"].call(
                "endRun", path={"runId": run["id"]}, body={"reason": "The scenario is over now"}
            ).expect(200)
