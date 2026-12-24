"""The ledger's reads as of a past moment on PostgreSQL 17 through the running server (ADR 0036, R51): results,
findings and the trace walk as they stood at a journal position, read from ``results``, ``findings``,
``citations``, ``approvals`` and their history and from the insert-only ``checks`` and ``trace_edges`` rows written
by then, with the position and its commit time in the headers.

The example is a desk researcher's finding on the heat pump market: a reviewer's fact check later finds its source
gone, and a second finding is derived from it. As of the moment the first finding was recorded, it reads unchecked,
unmarked and unused, and the second did not exist.
"""

from __future__ import annotations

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

PASSAGE = "The European market for heat pumps grew 12 percent in 2025."
SOURCE = "https://stats.example.org/heat-pumps/2025"


def once(name: str) -> dict[str, str]:
    """The headers of a write retried safely under ``name``."""
    return {"Idempotency-Key": name.replace(" ", "-")}


def finding(org: Organization, statement: str) -> dict[str, Any]:
    return {
        "statement": statement,
        "confidence": "high",
        "topic": "question:How fast is the European heat pump market growing?",
        "project": encode("prj", org.project_id),
        "citations": [
            {
                "uri": SOURCE,
                "retrieved_at": "2026-12-20T16:05:00Z",
                "selector": {"type": "TextQuoteSelector", "exact": PASSAGE, "prefix": "In its yearly review, "},
            }
        ],
    }


async def test_results_findings_and_the_walk_read_as_they_stood_at_a_past_position(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    researcher = await issue(organization)
    reviewer = await issue(organization, member=await add_member(baton, organization, "Ben"))
    url = application.url
    async with http(researcher) as rest:
        first = await rest.post(
            f"{url}/v1/findings",
            json=finding(organization, "Heat pump sales in Europe grew by about a tenth in 2025."),
            headers=once("first finding"),
        )
        assert first.status_code == 201, first.text
        first_id = first.json()["result"]["id"]
        then = int((await rest.get(f"{url}/v1/findings/{first_id}")).headers["Baton-Journal-Position"])
    async with http(reviewer) as rest:
        check = await rest.post(
            f"{url}/v1/results/{first_id}/checks",
            json={
                "kind": "fact_check",
                "outcome": "failed",
                "evidence": {
                    "citations": [
                        {"citation": first.json()["citations"][0]["id"], "outcome": "gone", "http_status": 404}
                    ]
                },
            },
            headers=once("fact check"),
        )
        assert check.status_code == 201, check.text
    async with http(researcher) as rest:
        second = await rest.post(
            f"{url}/v1/findings",
            json=finding(organization, "Heat pumps outsold gas boilers in three EU markets in 2025."),
            headers=once("second finding"),
        )
        assert second.status_code == 201, second.text
        second_id = second.json()["result"]["id"]
        link = await rest.post(
            f"{url}/v1/trace/links",
            json={"from": f"finding:{second_id}", "relation": "wasDerivedFrom", "to": f"finding:{first_id}"},
            headers=once("derive second"),
        )
        assert link.status_code == 201, link.text
        at = {"as_of": str(then)}
        findings = [await rest.get(f"{url}/v1/findings/{first_id}", params=params) for params in (at, {})]
        results = [await rest.get(f"{url}/v1/results/{first_id}", params=params) for params in (at, {})]
        listed = [await rest.get(f"{url}/v1/findings", params=params) for params in (at, {})]
        missing = [
            await rest.get(f"{url}/v1/findings", params={"mark": "source_missing", **params}) for params in (at, {})
        ]
        recorded = [await rest.get(f"{url}/v1/results", params=params) for params in (at, {})]
        walked = [
            await rest.get(
                f"{url}/v1/trace",
                params={"node": f"finding:{first_id}", "direction": "down", **params},
            )
            for params in (at, {})
        ]
        unborn = [
            await rest.get(f"{url}/v1/findings/{second_id}", params=at),
            await rest.get(f"{url}/v1/results/{second_id}", params=at),
        ]
    past, present = (answer.json() for answer in findings)
    assert [answer.status_code for answer in findings] == [200, 200], findings[0].text
    assert (past["citations"][0]["latest_check"], present["citations"][0]["latest_check"]) == (None, "gone")
    assert (past["result"]["marks"], [m["mark"] for m in present["result"]["marks"]]) == ([], ["source_missing"])
    assert (past["used_by"], present["used_by"]) == ([], [second_id])
    assert [len(answer.json()["checks"]) for answer in results] == [0, 1]
    assert [(answer.json()["state"], answer.headers["ETag"]) for answer in results] == [
        ("recorded", '"1"'),
        ("failed", '"2"'),
    ]
    assert (past["result"]["state"], present["result"]["state"]) == ("recorded", "failed")
    assert [answer.json()["items"][-1]["result"]["state"] for answer in listed] == ["recorded", "failed"]
    assert [answer.headers["Baton-Journal-Position"] for answer in (findings[0], results[0])] == [str(then)] * 2
    assert all("Baton-As-Of" in answer.headers for answer in (findings[0], results[0], listed[0], walked[0]))
    assert [[f["result"]["id"] for f in answer.json()["items"]] for answer in listed] == [
        [first_id],
        [second_id, first_id],
    ]
    assert [[f["result"]["id"] for f in answer.json()["items"]] for answer in missing] == [[], [first_id]]
    assert [{r["id"] for r in answer.json()["items"]} >= {second_id} for answer in recorded] == [False, True]
    assert first_id in {r["id"] for r in recorded[0].json()["items"]}
    edges = [{e["id"] for e in answer.json()["edges"]} for answer in walked]
    assert (edges[0], link.json()["id"] in edges[1], len(edges[1])) == (set(), True, 2)  # the link and the check's
    assert [answer.status_code for answer in unborn] == [404, 404]
    assert all("did_not_exist_as_of" in answer.json() for answer in unborn)
