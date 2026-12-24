"""Findings keep their sources honest: a fact check that finds a cited passage changed, or a source that no longer
answers, fails and marks the findings and the report built on them.

The work is research, not code: Ana writes the "EU pricing" report from two findings, and Lea checks it.
"""

from __future__ import annotations

import hashlib
from typing import Any

import pytest

from e2e.harness.api import Api
from e2e.harness.world import Acme, Seat

DE_PASSAGE = "Average card fees in Germany were 0.30 percent of the amount in 2025."
FR_PASSAGE = "French merchants paid 0.28 percent on average."
# The passage Lea's fact check reads today at the DE source: another figure, so another hash.
DE_PASSAGE_NOW = "Average card fees in Germany were 0.34 percent of the amount in 2025."


def record_finding(api: Api, acme: Acme, statement: str, uri: str, passage: str) -> dict[str, Any]:
    body = {
        "statement": statement,
        "confidence": "high",
        "topic": "question:What do European merchants pay in card fees?",
        "project": acme.project().id,
        "citations": [
            {
                "uri": uri,
                "retrieved_at": "2026-12-20T16:05:00Z",
                "selector": {"type": "TextQuoteSelector", "exact": passage},
            }
        ],
    }
    return api.call("recordFinding", body=body).expect(201).json()


def marks_of(result: dict[str, Any]) -> set[tuple[str, str]]:
    return {(mark["mark"], mark["because"]) for mark in result["marks"]}


@pytest.mark.criteria("AC-211")
def test_a_changed_or_missing_source_fails_the_fact_check(acme: Acme, ana: Seat, lea: Seat) -> None:
    de = record_finding(ana.api, acme, "DE prices", "https://example.org/eu-prices", DE_PASSAGE)
    fr = record_finding(ana.api, acme, "FR prices", "https://example.org/gone", FR_PASSAGE)
    report = (
        ana.api.call(
            "recordResult",
            body={
                "kind": "report",
                "project": acme.project().id,
                "details": {
                    "uri": "https://docs.acme.example/market-study/eu-pricing.docx",
                    "document_version_id": "v3",
                    "content_hash": hashlib.sha256(b"EU pricing, version 3").hexdigest(),
                },
            },
        )
        .expect(201)
        .json()
    )
    for used in (de, fr):
        ana.api.call(
            "createTraceLink",
            body={
                "from": f"document:{report['id']}",
                "relation": "wasDerivedFrom",
                "to": f"finding:{used['result']['id']}",
            },
        ).expect(201)
    (de_citation,) = de["citations"]
    (fr_citation,) = fr["citations"]

    check = lea.api.call(
        "recordCheck",
        path={"resultId": report["id"]},
        body={
            "kind": "fact_check",
            "outcome": "failed",
            "evidence": {
                "citations": [
                    {
                        "citation": de_citation["id"],
                        "outcome": "changed",
                        "observed_quote_sha256": hashlib.sha256(DE_PASSAGE_NOW.encode()).hexdigest(),
                    },
                    {"citation": fr_citation["id"], "outcome": "unreachable"},
                ]
            },
        },
    )
    assert (check.status, check.json()["outcome"]) == (201, "failed")

    de_now = lea.api.call("getFinding", path={"resultId": de["result"]["id"]}).expect(200).json()
    fr_now = lea.api.call("getFinding", path={"resultId": fr["result"]["id"]}).expect(200).json()
    assert marks_of(de_now["result"]) == {("source_changed", de_citation["id"])}
    assert marks_of(fr_now["result"]) == {("source_missing", fr_citation["id"])}
    shown = lea.api.call("getResult", path={"resultId": report["id"]}).expect(200).json()
    assert marks_of(shown) == {("source_changed", de_citation["id"]), ("source_missing", fr_citation["id"])}
