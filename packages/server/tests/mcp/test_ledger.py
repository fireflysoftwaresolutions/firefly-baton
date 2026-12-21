"""Activities, results, checks and the trace against the running server, on both protocol versions
(contracts/mcp.md: ``baton_activity_start``, ``baton_activity_record``, ``baton_activity_end``,
``baton_result_record``, ``baton_result_check``, ``baton_trace``)."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import VERSIONS, connected, problem, text_of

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
        traced = await client.call_tool("baton_trace", {"node": result, "direction": "both", "hops": 2})
    assert not started.is_error, text_of(started)
    assert not recorded.is_error, text_of(recorded)
    assert (recorded.structured_content or {})["kind"] == "commit"
    assert text_of(recorded).startswith(f"Recorded commit result {result}: ")
    assert not checked.is_error, text_of(checked)
    assert (checked.structured_content or {})["result"] == result
    assert (checked.structured_content or {})["outcome"] == "passed"
    assert (ended.structured_content or {})["state"] == "succeeded"
    trace = traced.structured_content or {}
    assert trace["start"]["ref"] == result
    assert text_of(traced).startswith("Trace from result ")


async def test_a_result_with_a_registry_kind_is_refused_like_the_rest_operation(
    application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    token = await issue(organization)
    async with connected(application.url, token, "2026-07-28") as client:
        handle = ((await client.call_tool("baton_session", {})).structured_content or {})["session"]["id"]
        refused = await client.call_tool(
            "baton_result_record",
            {
                "session": handle,
                "kind": "commit",
                "details": commit(organization),
                "kind_ref": {"key": "commit", "version": 1},
            },
        )
    assert problem(refused)["slug"] == "validation"
    assert [error["pointer"] for error in problem(refused)["errors"]] == ["/kind_ref"]
