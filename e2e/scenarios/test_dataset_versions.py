"""A refresh waits for a running analysis, and a later dataset version flags it (R43.3, R44.5).

Ana's analysis reads ``region=eu`` of ``sales.public.orders`` at version v12 under a shared claim; Ben's refresh job
waits for the partition exclusive, records v13 once Ana releases, and Ana then records her analysis of v12: it carries
the mark that its input changed, naming v13 and its time, and so does the report built on it.
"""

from __future__ import annotations

import hashlib
from typing import Any

import pytest

from e2e.harness.api import Api
from e2e.harness.waiting import eventually
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import get_claim, kept_alive, release, start_session

ORDERS = {
    "namespace": "postgres://db.acme.example:5432",
    "name": "sales.public.orders",
    "partition": [{"key": "region", "value": "eu"}],
}


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def dataset_claim(api: Api, acme: Acme, session: str, mode: str, *, wait: bool = False) -> dict[str, Any]:
    body = {
        "resource": {"kind": "dataset", "project": acme.project().id, "dataset": ORDERS},
        "mode": mode,
        "session": session,
        "wait": wait,
    }
    return api.call("createClaim", body=body).expect(200).json()["claim"]


def dataset_version(api: Api, acme: Acme, ref: str, rows: int) -> dict[str, Any]:
    details = {
        "dataset": ORDERS,
        "tool": "postgresql",
        "tool_ref": ref,
        "row_count": rows,
        "schema_digest": digest("v"),
    }
    body = {"kind": "dataset_version", "project": acme.project().id, "details": details}
    return api.call("recordResult", body=body).expect(201).json()


def marks(api: Api, result_id: str) -> list[dict[str, Any]]:
    return list(api.call("getResult", path={"resultId": result_id}).expect(200).json()["marks"])


@pytest.mark.criteria("AC-209")
def test_bens_refresh_waits_for_anas_analysis_and_v13_marks_her_analysis_of_v12_and_its_report(
    acme: Acme, ana: Seat, ben: Seat
) -> None:
    project = acme.project()
    v12 = dataset_version(ana.api, acme, "v12", 1_204_330)
    anas = dataset_claim(ana.api, acme, start_session(ana, project=project), "shared")
    bens_session = start_session(ben, project=project)
    with kept_alive(ben, bens_session):
        refresh = dataset_claim(ben.api, acme, bens_session, "exclusive", wait=True)
        assert (anas["state"], refresh["state"]) == ("granted", "waiting")
        release(ana.api, anas["id"], anas["fencing_token"])
        granted = eventually(
            lambda: (lambda now: now if now["state"] == "granted" else None)(get_claim(ben.api, refresh["id"])),
            timeout=10,
            what="Ben's refresh granted once Ana releases",
        )
    assert granted["fencing_token"] > anas["fencing_token"]
    v13 = dataset_version(ben.api, acme, "v13", 1_204_912)

    details = {
        "inputs": [v12["id"]],
        "method_uri": "https://git.acme.example/analytics/eu-orders.ipynb",
        "method_sha256": digest("eu orders notebook"),
        "language": "notebook",
        "output_digest": digest("eu orders by month"),
    }
    analysis = (
        ana.api.call("recordResult", body={"kind": "analysis", "project": project.id, "details": details})
        .expect(201)
        .json()
    )
    report_details = {
        "uri": "https://docs.acme.example/sales/eu-orders.docx",
        "document_version_id": "v1",
        "content_hash": digest("EU orders, version 1"),
    }
    report = (
        ana.api.call("recordResult", body={"kind": "report", "project": project.id, "details": report_details})
        .expect(201)
        .json()
    )
    link = {"from": f"document:{report['id']}", "relation": "wasDerivedFrom", "to": f"result:{analysis['id']}"}
    ana.api.call("createTraceLink", body=link).expect(201)

    changed = [(m["mark"], m["because"], m.get("since")) for m in marks(ana.api, analysis["id"])]
    assert changed == [("input_changed", v13["id"], v13["recorded_at"])], changed
    on_report = [(m["mark"], m["because"]) for m in marks(ana.api, report["id"])]
    assert ("input_changed", v13["id"]) in on_report, on_report
