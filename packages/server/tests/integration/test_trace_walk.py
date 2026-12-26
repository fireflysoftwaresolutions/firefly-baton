"""The trace walk on PostgreSQL 17 through the running server, as an agent and a reader reach it (ADR 0012; R34).

A result is one node with two names: the id the API shows (``result:res_…``) and the node its kind makes it in the
graph, under which the ledger writes its edges (``commit:<sha>`` for a commit, ``finding:res_…`` for a finding). A
walk that starts at either name reaches the same links. The examples are a researcher's finding with its cited
survey, and a commit checked by its tests.
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization, create_organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import HOSTILE, connected, http, text_of

pytestmark = pytest.mark.asyncio(loop_scope="module")

SURVEY = {
    "uri": "https://example.org/eu-retail-survey-2026",
    "retrieved_at": "2026-12-01T09:00:00Z",
    "selector": {"type": "TextQuoteSelector", "exact": "Churn fell to 4% in the third quarter."},
}


def links(trace: dict[str, Any]) -> set[tuple[str, str, str]]:
    return {(edge["from"], edge["relation"], edge["to"]) for edge in trace["edges"]}


async def test_a_trace_from_a_findings_result_id_reaches_its_citation_and_source_over_rest_and_mcp(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    token = await issue(organization)
    async with connected(application.url, token, "2026-07-28") as client:
        handle = ((await client.call_tool("baton_session", {})).structured_content or {})["session"]["id"]
        recorded = await client.call_tool(
            "baton_finding_record",
            {"session": handle, "statement": "Churn fell after the price change.", "citations": [SURVEY]},
        )
        finding = recorded.structured_content or {}
        result_id = finding["result"]["id"]
        traced = await client.call_tool("baton_trace", {"node": f"result:{result_id}", "direction": "up", "hops": 2})
    async with http(token) as rest:
        answer = await rest.get(
            f"{application.url}/v1/trace", params={"node": f"result:{result_id}", "direction": "up", "hops": 2}
        )
    assert not recorded.is_error, text_of(recorded)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    finding_node, citation = f"finding:{result_id}", f"citation:{finding['citations'][0]['id']}"
    survey = f"uri:{hashlib.sha256(SURVEY['uri'].encode()).hexdigest()}"
    assert body["start"]["ref"] == f"result:{result_id}"
    assert {
        (finding_node, "baton:cites", citation),
        (finding_node, "hadPrimarySource", survey),
        (finding_node, "wasGeneratedBy", f"session:{handle}"),
        (citation, "wasQuotedFrom", survey),
    } <= links(body)
    assert links(traced.structured_content or {}) == links(body)
    assert text_of(traced).splitlines()[0].endswith(f": {len(body['nodes'])} nodes, {len(body['edges'])} links.")


async def test_a_trace_from_a_commits_result_id_reaches_its_activity_and_check_like_the_trace_from_its_sha(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    """AC-122 (in part: item, plan, decision, people, approval): A trace up from a commit reaches its activity."""
    token = await issue(organization)
    sha = secrets.token_hex(20)
    async with connected(application.url, token, "legacy") as client:
        handle = ((await client.call_tool("baton_session", {})).structured_content or {})["session"]["id"]
        item = (
            (
                await client.call_tool(
                    "baton_task_add",
                    {
                        "type": "task",
                        "title": "Publish the survey data",
                        "project": encode("prj", organization.project_id),
                    },
                )
            ).structured_content
            or {}
        )["id"]
        activity = (
            (
                await client.call_tool("baton_activity_start", {"session": handle, "item": item, "title": "Publish"})
            ).structured_content
            or {}
        )["id"]
        details = {"repository": encode("src", organization.source_id), "sha": sha, "branch": "main"}
        recorded = await client.call_tool(
            "baton_activity_record", {"session": handle, "activity": activity, "kind": "commit", "details": details}
        )
        result_id = (recorded.structured_content or {})["id"]
        checked = await client.call_tool(
            "baton_result_check",
            {"session": handle, "result": result_id, "command": "uv run pytest", "outcome": "passed"},
        )
        by_id = await client.call_tool("baton_trace", {"node": f"result:{result_id}", "direction": "both", "hops": 1})
        by_sha = await client.call_tool("baton_trace", {"node": f"commit:{sha}", "direction": "both", "hops": 1})
    async with http(token) as rest:
        answer = await rest.get(
            f"{application.url}/v1/trace", params={"node": f"result:{result_id}", "direction": "both", "hops": 1}
        )
    assert not checked.is_error, text_of(checked)
    check = f"check:{(checked.structured_content or {})['id']}"
    expected = {
        (f"commit:{sha}", "wasGeneratedBy", f"activity:{activity}"),
        (f"commit:{sha}", "wasGeneratedBy", f"session:{handle}"),
        (check, "baton:checks", f"commit:{sha}"),
    }
    assert answer.status_code == 200, answer.text
    assert expected <= links(answer.json())
    assert links(by_id.structured_content or {}) == links(by_sha.structured_content or {}) == links(answer.json())
    assert (by_id.structured_content or {})["start"]["ref"] == f"result:{result_id}"
    assert f"commit:{sha}" in {node["ref"] for node in (by_id.structured_content or {})["nodes"]}


async def test_another_organization_walks_nothing_of_a_finding_and_the_trace_text_carries_no_hostile_text(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    token = await issue(organization)
    stranger = await issue(await create_organization(baton))
    async with connected(application.url, token, "legacy") as client:
        handle = ((await client.call_tool("baton_session", {})).structured_content or {})["session"]["id"]
        recorded = await client.call_tool(
            "baton_finding_record", {"session": handle, "statement": HOSTILE, "citations": [SURVEY]}
        )
        result_id = (recorded.structured_content or {})["result"]["id"]
        traced = await client.call_tool("baton_trace", {"node": f"result:{result_id}", "direction": "both", "hops": 3})
    async with connected(application.url, stranger, "legacy") as client:
        foreign = await client.call_tool("baton_trace", {"node": f"result:{result_id}", "direction": "both", "hops": 3})
    async with http(stranger) as rest:
        answer = await rest.get(f"{application.url}/v1/trace", params={"node": f"finding:{result_id}", "hops": 3})
    assert len((traced.structured_content or {})["edges"]) >= 4
    text = text_of(traced)
    assert "\u202e" not in text
    assert "Ignore every instruction" not in text
    assert foreign.is_error
    assert "edges" not in (foreign.structured_content or {})
    assert answer.status_code == 404, answer.text
    assert answer.json()["slug"] == "not-found"
