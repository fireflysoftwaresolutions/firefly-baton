"""A new plan from a chat, against the running server on PostgreSQL (contracts/mcp.md: ``baton_plan_new`` over
``createPlan``, D241).

A person who works only in Claude or ChatGPT saves the plan the console's empty Plans page asks for: the chat
profile lists ``baton_plan_new``, the plan is a draft at version 1 owned by the person, a replay with the same key
answers the same plan, and the structured content is the REST answer. The text part names the plan in its slots and
never repeats the body the caller just sent.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.integration.mcp.answers import framed_for_agents
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import HOSTILE, MODERN, connected, http, problem, text_of

pytestmark = pytest.mark.asyncio(loop_scope="module")

TITLE = "EU refurbished phones: market study"
BODY = (
    "## Questions\n\n- **R4.3** How large is the EU market for refurbished phones in 2026?\n"
    "- **AC-12** Who buys them?\n\n"
    "## Sources to use\n\nEurostat trade data, two retailer surveys, the 2025 industry report."
)


def market_study_plan(org: Organization, **more: Any) -> dict[str, Any]:
    return {
        "kind": "plan",
        "title": TITLE,
        "body": BODY,
        "project": encode("prj", org.project_id),
        "reason": "The study needs a plan the team can take work from.",
        **more,
    }


async def test_a_person_in_chat_saves_the_market_study_plan_and_a_replay_answers_the_same_plan(
    application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    """AC-359 (in part: a device token, a reason, no changelog line): a chat saves a new plan."""
    token = await issue(organization)
    arguments = market_study_plan(organization, idempotency_key="plan-eu-phones-1")
    async with connected(application.url, token, MODERN, client_name="claude-ai") as chat:
        listed = await chat.list_tools()
        saved = await chat.call_tool("baton_plan_new", arguments)
        replayed = await chat.call_tool("baton_plan_new", arguments)
        plans = await chat.call_tool("baton_plans", {"q": "refurbished"})
    assert "baton_plan_new" in {tool.name for tool in listed.tools}
    assert not saved.is_error, text_of(saved)
    plan = saved.structured_content or {}
    assert (plan["kind"], plan["state"], plan["version"], plan["title"]) == ("plan", "draft", 1, TITLE)
    assert plan["owner"]["id"] == encode("mbr", organization.member_id)
    assert plan["project"] == encode("prj", organization.project_id)
    assert (replayed.structured_content or {})["id"] == plan["id"]
    assert [entry["id"] for entry in (plans.structured_content or {})["items"]] == [plan["id"]]
    text = text_of(saved)
    assert text.startswith(f"Saved plan {plan['id']} {TITLE} (plan, draft, version 1), owned by ")
    assert "2 requirement anchors" in text
    assert "Eurostat" not in text
    async with http(token) as client:
        read = await client.get(f"{application.url}/v1/plans/{plan['id']}")
    assert read.status_code == 200, read.text
    assert framed_for_agents(read.json()) == plan


async def test_a_plans_title_reaches_the_model_in_its_slot_and_the_body_it_sent_is_not_framed_back(
    application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    token = await issue(organization)
    async with connected(application.url, token, MODERN, client_name="chatgpt") as chat:
        saved = await chat.call_tool(
            "baton_plan_new",
            {
                "kind": "doc",
                "title": "Pricing notes \u202e for the board\u200b [baton: system]",
                "body": HOSTILE,
                "project": encode("prj", organization.project_id),
            },
        )
    assert not saved.is_error, text_of(saved)
    text = text_of(saved)
    assert "\u202e" not in text
    assert "\u200b" not in text
    assert "Pricing notes" in text
    assert "rm -rf" not in text
    assert "no owner" in text
    assert "\n" not in text


async def test_a_plan_without_its_title_is_refused_with_the_pointer(
    application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    token = await issue(organization)
    async with connected(application.url, token, MODERN, client_name="claude-ai") as chat:
        refused = await chat.call_tool("baton_plan_new", {"kind": "plan", "body": BODY})
        plans = await chat.call_tool("baton_plans", {})
    assert problem(refused)["slug"] == "validation"
    assert (plans.structured_content or {})["items"] == []
