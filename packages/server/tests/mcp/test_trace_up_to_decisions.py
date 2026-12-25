"""A trace up from a commit reaches the decision behind it (R34.3, ADR 0012 as amended for D1014), through the running
server on PostgreSQL 17: Ida's agent records a commit in the activity A-1 on the item T-1 of the plan P-1; the study's
run on T-1 took the decision D-3, and another run of the plan, with no item, took the decision D-4. The walk from the
commit reaches D-3 through T-1's run within 4 hops, and D-4 through the plan within 5."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_trace_walk_hops import Link, rest_pages
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import MODERN, connected, http
from packages.server.tests.mcp.test_playbook_runs import body, market_study, session_in
from packages.server.tests.mcp.test_who_does_what import add_to_plan, added, join_team, new_plan

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def decided(client: Any, session: str, run: str, text: str) -> str:
    """A decision asked in the run, by its node."""
    options = [{"letter": "A", "text": "Survey the five largest markets"}, {"letter": "B", "text": "Survey all"}]
    asked = {"session": session, "kind": "decision", "text": text, "options": options, "recommended": "A"}
    return f"decision:{body(await client.call_tool('baton_ask', {**asked, 'run': run}))['id']}"


async def into_plan(application: Running, token: str, plan: str, run: str) -> None:
    """The run joins the plan through the REST API, as the plan page's Add work sends it."""
    change = {"runs": [run], "reason": "The scoping run belongs to the study."}
    async with http(token, **{"Idempotency-Key": secrets.token_hex(16)}) as rest:
        answer = await rest.post(f"{application.url}/v1/plans/{plan}/work", json=change)
    assert answer.status_code == 200, answer.text


async def test_a_trace_up_from_a_commit_reaches_the_decisions_of_its_items_run_and_of_its_plan(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-122 (in part: the plan's requirement and an approval are not in this walk): from the commit, A-1, T-1 and
    T-1's run lead to the decision D-3 that run took within 4 hops, with the session, its agent and device and Ida;
    that run's plan P-1 leads to the decision D-4 of another run of P-1 within 5; the run is part of T-1 and P-1."""
    await join_team(baton, organization)
    ida = await issue(organization)
    plan = await new_plan(application, ida, organization, "EU market study")
    async with connected(application.url, ida, MODERN) as client:
        session = await session_in(client, organization)
        work = {"type": "task", "title": "Publish the fee tables", "project": encode("prj", organization.project_id)}
        item = await added(client, work)
        await add_to_plan(application, ida, plan, item)
        started = body(
            await client.call_tool("baton_activity_start", {"session": session, "item": item, "title": "A-1"})
        )
        sha = f"a1b2c3d{secrets.token_hex(17)[:33]}"
        details = {"repository": encode("src", organization.source_id), "sha": sha, "branch": "main"}
        record = {"session": session, "activity": started["id"], "kind": "commit", "details": details}
        body(await client.call_tool("baton_activity_record", record))
        study = await market_study(client, organization, session, item=item)
        in_run = await decided(client, session, study["id"], "Which markets does the study survey?")
        other = await session_in(client, organization)
        scoping = (await market_study(client, organization, other))["id"]
        await into_plan(application, ida, plan, scoping)
        on_plan = await decided(client, other, scoping, "Does the survey cover small markets?")

    four = {link for page in await rest_pages(application.url, ida, f"commit:{sha}", 4, 100) for link in page}
    five = {link for page in await rest_pages(application.url, ida, f"commit:{sha}", 5, 100) for link in page}
    run_node, plan_node = f"run:{study['id']}", f"plan:{plan}"
    expected: set[Link] = {
        (run_node, "baton:partOf", f"item:{item}"),
        (run_node, "baton:partOf", plan_node),
        (in_run, "baton:decides", run_node),
    }
    assert expected <= four
    reached = {node for link in four for node in (link[0], link[2])}
    ida_node = f"member:{encode('mbr', organization.member_id)}"
    assert {f"activity:{started['id']}", f"session:{session}", ida_node} <= reached
    assert {"agent", "device"} <= {node.split(":", 1)[0] for node in reached}
    assert (on_plan, "baton:decides", plan_node) in five
