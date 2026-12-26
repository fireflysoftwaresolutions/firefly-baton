"""A mark names the record whose own mark it is, on PostgreSQL 17 through the running server (``ResultMark.result``,
D434): a report built on two findings whose fee table vanished shows one ``source_missing`` mark per finding, each
naming its finding by its topic.

The work is a market study of instant payout fees: Ana's findings on Germany and France cite the same fee table, Ben's
fact checks find it gone, and Ana's report uses both findings.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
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

FEE_TABLE = "https://fees.example.org/eu/instant-payouts"
REPORT = {
    "uri": "https://docs.acme.example/reports/instant-payout-fees.docx",
    "document_version_id": "v2",
    "content_hash": "ef" * 32,
}


async def posted(rest: Any, url: str, body: dict[str, Any]) -> dict[str, Any]:
    answer = await rest.post(url, json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert answer.status_code in (200, 201), (url, answer.status_code, answer.text[:300])
    return dict(answer.json())


def fees(org: Organization, country: str) -> dict[str, Any]:
    passage = f"Instant payouts in {country} carry a fee of 1.5 percent."
    return {
        "statement": f"{country} merchants pay 1.5 percent on instant payouts.",
        "confidence": "high",
        "topic": f"topic:{country} fees",
        "project": encode("prj", org.project_id),
        "citations": [
            {
                "uri": FEE_TABLE,
                "retrieved_at": "2026-12-20T16:05:00Z",
                "selector": {"type": "TextQuoteSelector", "exact": passage},
            }
        ],
    }


async def test_a_report_on_two_findings_shows_each_findings_mark_with_the_finding_named(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    ana = await issue(organization)
    ben = await issue(organization, member=await add_member(baton, organization, "Ben"))
    url, project = application.url, encode("prj", organization.project_id)
    async with http(ana) as rest:
        findings = [await posted(rest, f"{url}/v1/findings", fees(organization, country)) for country in ("DE", "FR")]
        created = await posted(rest, f"{url}/v1/results", {"kind": "report", "details": REPORT, "project": project})
        report = created["id"]
        for found in findings:
            link = {
                "from": f"document:{report}",
                "relation": "wasDerivedFrom",
                "to": f"finding:{found['result']['id']}",
            }
            await posted(rest, f"{url}/v1/trace/links", link)
    async with http(ben) as rest:
        for found in findings:
            gone = {"citation": found["citations"][0]["id"], "outcome": "gone", "http_status": 404}
            check = {"kind": "fact_check", "outcome": "failed", "evidence": {"citations": [gone]}}
            await posted(rest, f"{url}/v1/results/{found['result']['id']}/checks", check)
    async with http(ana) as rest:
        read = await rest.get(f"{url}/v1/results/{report}")
    assert read.status_code == 200, read.text
    marks = read.json()["marks"]
    assert sorted((mark["mark"], mark["because"], mark["result"]["id"]) for mark in marks) == sorted(
        ("source_missing", found["citations"][0]["id"], found["result"]["id"]) for found in findings
    )
    assert sorted(mark["result"]["title"] for mark in marks) == ["DE fees", "FR fees"]
