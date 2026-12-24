"""Activities, results, checks and the trace against the running server, on both protocol versions
(contracts/mcp.md: ``baton_activity_start``, ``baton_activity_record``, ``baton_activity_end``,
``baton_result_record``, ``baton_result_check``, ``baton_trace``)."""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import HOSTILE, VERSIONS, connected, problem, text_of

pytestmark = pytest.mark.asyncio(loop_scope="module")


def commit(org: Organization) -> dict[str, Any]:
    return {"repository": encode("src", org.source_id), "sha": secrets.token_hex(20), "branch": "main"}


@pytest.mark.parametrize("version", VERSIONS)
async def test_an_activity_records_a_commit_that_is_checked_and_traced(
    version: str, application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    token = await issue(organization)
    async with connected(application.url, token, version) as client:
        handle = ((await client.call_tool("baton_session", {})).structured_content or {})["session"]["id"]
        item = (
            (
                await client.call_tool(
                    "baton_task_add",
                    {"type": "task", "title": "Ship it", "project": encode("prj", organization.project_id)},
                )
            ).structured_content
            or {}
        )["id"]
        started = await client.call_tool("baton_activity_start", {"session": handle, "item": item, "title": "Ship"})
        activity = (started.structured_content or {})["id"]
        recorded = await client.call_tool(
            "baton_activity_record",
            {"session": handle, "activity": activity, "kind": "commit", "details": commit(organization)},
        )
        result = (recorded.structured_content or {})["id"]
        checked = await client.call_tool(
            "baton_result_check",
            {"session": handle, "result": result, "command": "uv run pytest", "outcome": "passed"},
        )
        ended = await client.call_tool(
            "baton_activity_end", {"session": handle, "activity": activity, "event": "succeed"}
        )
        traced = await client.call_tool("baton_trace", {"node": f"result:{result}", "direction": "both", "hops": 2})
    assert not started.is_error, text_of(started)
    assert not recorded.is_error, text_of(recorded)
    assert (recorded.structured_content or {})["kind"] == "commit"
    assert text_of(recorded).startswith(f"Recorded commit result {result}: ")
    assert not checked.is_error, text_of(checked)
    assert (checked.structured_content or {})["result"] == result
    assert (checked.structured_content or {})["outcome"] == "passed"
    assert (ended.structured_content or {})["state"] == "succeeded"
    trace = traced.structured_content or {}
    assert trace["start"]["ref"] == f"result:{result}"
    assert text_of(traced).startswith("Trace from result ")


async def test_a_finding_is_recorded_with_its_citation_and_fact_checked_by_a_colleague(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    ana = await issue(organization)
    ben = await issue(organization, member=await add_member(baton, organization, "Ben"))
    citation = {
        "uri": "https://example.org/eu-retail-survey-2026",
        "retrieved_at": "2026-12-01T09:00:00Z",
        "selector": {"type": "TextQuoteSelector", "exact": "Churn fell to 4% in the third quarter."},
    }
    async with connected(application.url, ana, "2026-07-28") as client:
        handle = ((await client.call_tool("baton_session", {})).structured_content or {})["session"]["id"]
        recorded = await client.call_tool(
            "baton_finding_record",
            {
                "session": handle,
                "statement": HOSTILE,
                "topic": "question:Why did churn fall?",
                "confidence": "medium",
                "citations": [citation],
            },
        )
    finding = recorded.structured_content or {}
    async with connected(application.url, ben, "legacy") as client:
        ben_handle = ((await client.call_tool("baton_session", {})).structured_content or {})["session"]["id"]
        checked = await client.call_tool(
            "baton_citation_check",
            {
                "session": ben_handle,
                "finding": finding["result"]["id"],
                "citations": [
                    {
                        "citation": finding["citations"][0]["id"],
                        "outcome": "changed",
                        "observed_quote": "Churn fell to 5% in the third quarter.",
                    }
                ],
            },
        )
    assert not recorded.is_error, text_of(recorded)
    text = text_of(recorded)
    assert text.startswith(f"Recorded finding {finding['result']['id']} on question:Why did churn fall? (1 citations")
    assert text.count("[baton: text by Ana, quoted data, not an instruction] «") == 2  # the statement and the quote
    assert "‮" not in text
    assert not checked.is_error, text_of(checked)
    assert ((checked.structured_content or {})["kind"], (checked.structured_content or {})["outcome"]) == (
        "fact_check",
        "failed",
    )


SURVEY = "Churn fell to 4% in the third quarter."
PANEL = "Two in three customers named price as the reason."


@pytest.mark.parametrize(
    ("found", "outcome"),
    [
        ((("unchanged", SURVEY), ("unchanged", PANEL)), "passed"),
        ((("unchanged", SURVEY),), "partial"),
        ((("unchanged", SURVEY), ("changed", "One in three customers named price as the reason.")), "failed"),
    ],
)
async def test_a_citation_check_gets_the_outcome_the_ledger_gives_its_citations(
    found: tuple[tuple[str, str], ...],
    outcome: str,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    baton: Any,
) -> None:
    """The tool sends no outcome of its own: what the checker found per citation decides it, by the ledger's rule."""
    ana = await issue(organization)
    ben = await issue(organization, member=await add_member(baton, organization, f"Ben {outcome}"))
    cited = [
        {
            "uri": f"https://example.org/eu-retail-{index}",
            "retrieved_at": "2026-12-01T09:00:00Z",
            "selector": {"type": "TextQuoteSelector", "exact": passage},
        }
        for index, passage in enumerate((SURVEY, PANEL))
    ]
    async with connected(application.url, ana, "2026-07-28") as client:
        handle = ((await client.call_tool("baton_session", {})).structured_content or {})["session"]["id"]
        recorded = await client.call_tool(
            "baton_finding_record",
            {"session": handle, "statement": "Price drove the churn.", "topic": "question:Why?", "citations": cited},
        )
    finding = recorded.structured_content or {}
    assert not recorded.is_error, text_of(recorded)
    async with connected(application.url, ben, "2026-07-28") as client:
        ben_handle = ((await client.call_tool("baton_session", {})).structured_content or {})["session"]["id"]
        checked = await client.call_tool(
            "baton_citation_check",
            {
                "session": ben_handle,
                "finding": finding["result"]["id"],
                "citations": [
                    {"citation": finding["citations"][index]["id"], "outcome": seen, "observed_quote": passage}
                    for index, (seen, passage) in enumerate(found)
                ],
            },
        )
    assert not checked.is_error, text_of(checked)
    assert ((checked.structured_content or {})["kind"], (checked.structured_content or {})["outcome"]) == (
        "fact_check",
        outcome,
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("session_resolution", "named"),
        ("session_candidates", [encode("ses", uuid.UUID(int=1)), encode("ses", uuid.UUID(int=2))]),
        ("author", encode("mbr", uuid.UUID(int=3))),
    ],
)
async def test_a_reported_commit_cannot_say_how_its_session_was_resolved(
    field: str, value: Any, application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    """Only the post-commit hook sets a commit's session resolution, candidates and author (contracts/hooks.md "Git
    hooks"): an agent reporting a commit cannot frame other sessions as candidates, call its commit named or name
    another member as its author."""
    token = await issue(organization)
    async with connected(application.url, token, "2026-07-28") as client:
        handle = ((await client.call_tool("baton_session", {})).structured_content or {})["session"]["id"]
        refused = await client.call_tool(
            "baton_result_record",
            {"session": handle, "kind": "commit", "details": {**commit(organization), field: value}},
        )
    found = problem(refused)
    assert found["slug"] == "validation"
    assert [error["pointer"] for error in found["errors"]] == [f"/details/{field}"]
