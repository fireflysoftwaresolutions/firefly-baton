"""A report from several people traces every finding (R44.6, R44.7, R33.6, D454).

Ana writes the "EU pricing" report from five findings: two of hers and three of Ben's, each with its citation. Lea
walks the trace down from the report, Ben approves it from the console, and Ida, the auditor, walks up from one cited
address. Ana's own approval of her report is refused.
"""

from __future__ import annotations

import hashlib
from typing import Any

import pytest

from e2e.harness.errors import FeatureMissingError
from e2e.harness.world import Acme, Seat
from e2e.scenarios.test_findings import record_finding

FINDINGS = {
    # statement: (whose, cited address, the passage)
    "DE fees": ("ana", "https://example.org/eu/de", "German merchants paid 0.30 percent in 2025."),
    "FR fees": ("ana", "https://example.org/eu/fr", "French merchants paid 0.28 percent in 2025."),
    "NL fees": ("ben", "https://example.org/eu/nl", "Dutch merchants paid 0.22 percent in 2025."),
    "BE fees": ("ben", "https://example.org/eu/be", "Belgian merchants paid 0.25 percent in 2025."),
    "ES fees": ("ben", "https://example.org/eu/es", "Spanish merchants paid 0.31 percent in 2025."),
}


def ids(walk: dict[str, Any], kind: str) -> set[str]:
    return {node["ref"] for node in walk["nodes"] if node["type"] == kind}


@pytest.mark.criteria("AC-212")
@pytest.mark.waits_for("ledger")
def test_a_report_by_ana_from_ben_and_anas_findings_traces_each_one_and_bens_approval_lists_his_three(
    acme: Acme, ana: Seat, ben: Seat
) -> None:
    seats = {"ana": ana, "ben": ben}
    found = {
        statement: record_finding(seats[who].api, acme, statement, uri, passage)["result"]
        for statement, (who, uri, passage) in FINDINGS.items()
    }
    details = {
        "uri": "https://docs.acme.example/market-study/eu-pricing.docx",
        "document_version_id": "v1",
        "content_hash": hashlib.sha256(b"EU pricing, version 1").hexdigest(),
    }
    report = (
        ana.api.call("recordResult", body={"kind": "report", "project": acme.project().id, "details": details})
        .expect(201)
        .json()
    )
    for used in found.values():
        link = {"from": f"document:{report['id']}", "relation": "wasDerivedFrom", "to": f"finding:{used['id']}"}
        ana.api.call("createTraceLink", body=link).expect(201)

    lea, ida = acme.members["lea"].api, acme.members["ida"].api
    # The criterion's "down from the report" is the walk along the edges the report starts: ``up`` (contracts).
    down = lea.call("walkTrace", query={"node": f"document:{report['id']}", "direction": "up", "hops": 3}).expect(200)
    walked = down.json()
    assert ids(walked, "finding") == {f"finding:{one['id']}" for one in found.values()}, walked["nodes"][:3]
    authors = {e["from"]: e["to"] for e in walked["edges"] if e["relation"] == "wasAttributedTo"}
    assert {
        authors[f"finding:{found[statement]['id']}"] for statement in FINDINGS if FINDINGS[statement][0] == "ben"
    } == {f"member:{ben.device.owner.id}"}
    assert {
        authors[f"finding:{found[statement]['id']}"] for statement in FINDINGS if FINDINGS[statement][0] == "ana"
    } == {f"member:{ana.device.owner.id}"}
    sources = {node["ref"] for node in walked["nodes"] if node["type"] == "uri"}
    assert len(sources) == len(FINDINGS), "each finding's cited source is on the walk (a uri node is keyed by a hash)"

    review = (
        lea.call(
            "recordCheck",
            path={"resultId": report["id"]},
            body={"kind": "peer_review", "outcome": "passed", "evidence": {"criteria_checked": ["each figure cited"]}},
        )
        .expect(201)
        .json()
    )
    evidence = {"evidence": [review["id"]], "reason": "the figures hold"}
    own = acme.members["ana"].api.call("approveResult", path={"resultId": report["id"]}, body=evidence)
    assert (own.status, own.problem) == (403, "self-approval"), own.body
    approval = (
        acme.members["ben"].api.call("approveResult", path={"resultId": report["id"]}, body=evidence).expect(201).json()
    )
    assert approval["approver"]["member"]["id"] == ben.device.owner.id
    bens = {found[statement]["id"] for statement, (who, _, _) in FINDINGS.items() if who == "ben"}
    wrote = approval["approver_wrote"]
    assert (wrote["count"], {one["result"]["id"] for one in wrote["inputs"]}) == (3, bens)

    nl = FINDINGS["NL fees"][1]
    walk = ida.call("walkTrace", query={"node": f"uri:{nl}", "direction": "down", "hops": 3})
    if walk.status == 404:
        raise FeatureMissingError("a walk that starts at a cited address answers 404: describe has no uri node facts")
    up = walk.expect(200).json()
    assert f"finding:{found['NL fees']['id']}" in ids(up, "finding")
    assert f"document:{report['id']}" in ids(up, "document")
