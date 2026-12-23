"""A plan the caller may not see reads at ``/mcp`` exactly as an unknown plan does (R1.5, CWE-204), against the running
server on PostgreSQL: ``baton_plan_get`` and ``baton_plan_work`` answer the same problem and the same text, the id
apart, so neither tells an agent that the plan exists.

The hidden plan is the payroll team's salary review, in a project only that team sees; Ben is not in it.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import MODERN, connected, http, problem, text_of
from packages.server.tests.mcp.test_live_board_snapshot import hidden_project

pytestmark = pytest.mark.asyncio(loop_scope="module")

UNKNOWN = "P-ihu5cyodam75"


async def hidden_plan(application: Running, baton: Any, organization: Organization, token: str) -> str:
    """The salary review plan, created through createPlan in the payroll project the token's person leads."""
    payroll = encode("prj", await hidden_project(baton, organization))
    sent = {
        "kind": "plan",
        "title": "Q4 salary review",
        "body": "Benchmarks from two salary surveys, then the proposal.",
        "reason": "The review needs a shared plan.",
        "project": payroll,
    }
    async with http(token) as client:
        response = await client.post(
            f"{application.url}/v1/plans", json=sent, headers={"Idempotency-Key": uuid.uuid4().hex}
        )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def same_answer(hidden: Any, unknown: Any, plan: str) -> None:
    """One problem, every field but the instance, and one text with the unknown id where the plan's would be."""
    assert problem(hidden)["detail"] == problem(unknown)["detail"] == "No such plan."
    assert {key: value for key, value in problem(hidden).items() if key != "instance"} == {
        key: value for key, value in problem(unknown).items() if key != "instance"
    }
    assert text_of(hidden) == text_of(unknown).replace(UNKNOWN, plan)


async def test_baton_plan_get_answers_a_hidden_plan_as_an_unknown_one(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    plan = await hidden_plan(application, baton, organization, await issue(organization))
    ben = await issue(organization, member=await add_member(baton, organization, "Ben"))
    async with connected(application.url, ben, MODERN) as client:
        hidden = await client.call_tool("baton_plan_get", {"plan": plan})
        unknown = await client.call_tool("baton_plan_get", {"plan": UNKNOWN})
    same_answer(hidden, unknown, plan)
    assert "salary" not in text_of(hidden)


async def test_baton_plan_work_answers_a_hidden_plan_as_an_unknown_one(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    plan = await hidden_plan(application, baton, organization, await issue(organization))
    ben = await issue(organization, member=await add_member(baton, organization, "Ben"))
    async with connected(application.url, ben, MODERN) as client:
        hidden = await client.call_tool("baton_plan_work", {"plan": plan})
        unknown = await client.call_tool("baton_plan_work", {"plan": UNKNOWN})
    same_answer(hidden, unknown, plan)
    assert "salary" not in text_of(hidden)
