"""A trace up from a commit reaches what is behind it (R34.3, ADR 0012 as amended for D1014), through the running
server on PostgreSQL 17: Ben's agent records a commit in the activity A-1 on the item T-1 of Ida's plan P-1, and T-1
implements P-1's requirement R4; the study's run on T-1 took the decision D-3, another run of the plan, with no item,
took the decision D-4, and after D-3 Lea approved the commit. Ida's walk from the commit reaches R4 and Lea's
approval within 3 hops, D-3 through T-1's run within 4, and D-4 through the plan within 5."""

from __future__ import annotations

import json
import secrets
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_closed_work_take_requests import confirmed_post
from packages.server.tests.integration.test_trace_walk_hops import Link, rest_pages
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import MODERN, connected, http
from packages.server.tests.mcp.test_playbook_runs import body, market_study, session_in
from packages.server.tests.mcp.test_who_does_what import add_to_plan, added, join_team

pytestmark = pytest.mark.asyncio(loop_scope="module")

STUDY = "# EU market study\n\n## Requirements\n\n" + "".join(
    f"- **R{n}** (v1) {text}.\n"
    for n, text in enumerate(
        ("Size the market", "Segment the buyers", "Survey the retailers", "Publish the fee tables"), start=1
    )
)


async def study_plan(application: Running, token: str, org: Organization) -> str:
    """The study's plan with its requirements R1 to R4, created through the REST API as the console's plan form
    sends it."""
    plan = {"kind": "plan", "title": "EU market study", "body": STUDY, "project": encode("prj", org.project_id)}
    async with http(token, **{"Idempotency-Key": secrets.token_hex(16)}) as rest:
        answer = await rest.post(f"{application.url}/v1/plans", json=plan)
    assert answer.status_code == 201, answer.text
    return str(answer.json()["id"])


async def implements(application: Running, token: str, item: str, requirement: str) -> None:
    """The item implements the requirement, linked through the REST API as ``baton link`` sends it."""
    link = {"from": f"item:{item}", "relation": "baton:implements", "to": requirement}
    async with http(token, **{"Idempotency-Key": secrets.token_hex(16)}) as rest:
        answer = await rest.post(f"{application.url}/v1/trace/links", json=link)
    assert answer.status_code == 201, answer.text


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


async def test_a_trace_up_from_a_commit_reaches_the_requirement_the_decisions_and_the_approval_behind_it(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-122: from Ben's commit, Ida reaches A-1 and T-1, then P-1's R4, which T-1 implements, and Lea's approval
    of the commit, one hop away, approved by Lea; T-1's run leads to the decision D-3 that run took within 4 hops,
    with the session, Ben's agent and device and Ben; that run's plan P-1 leads to the decision D-4 of another run of
    P-1 within 5; the run is part of T-1 and P-1. The commit, the analysis Ben's agent derived from it and Ben's check
    of it each name who recorded them, as their own records do: the commit Ben's session, agent, device and Ben."""
    await join_team(baton, organization)
    ida = await issue(organization)
    ben_member = await add_member(baton, organization, "Ben")
    ben = await issue(organization, member=ben_member)
    lea_member = await add_member(baton, organization, "Lea")
    lea = await issue(organization, member=lea_member)
    plan = await study_plan(application, ida, organization)
    requirement = f"requirement:{plan}#R4"
    async with connected(application.url, ben, MODERN) as client:
        session = await session_in(client, organization)
        work = {"type": "task", "title": "Publish the fee tables", "project": encode("prj", organization.project_id)}
        item = await added(client, work)
        await add_to_plan(application, ida, plan, item)
        await implements(application, ida, item, requirement)
        started = body(
            await client.call_tool("baton_activity_start", {"session": session, "item": item, "title": "A-1"})
        )
        sha = f"a1b2c3d{secrets.token_hex(17)[:33]}"
        details = {"repository": encode("src", organization.source_id), "sha": sha, "branch": "main"}
        record = {"session": session, "activity": started["id"], "kind": "commit", "details": details}
        commit = body(await client.call_tool("baton_activity_record", record))["id"]
        method = {"method_uri": "https://notebooks.example.org/fee-tables.ipynb", "method_sha256": "b" * 64}
        analysis = {**method, "inputs": [commit], "language": "notebook", "output_digest": "c" * 64}
        derived = {"session": session, "activity": started["id"], "kind": "analysis", "details": analysis}
        analyzed = body(await client.call_tool("baton_result_record", derived))["id"]
        study = await market_study(client, organization, session, item=item)
        in_run = await decided(client, session, study["id"], "Which markets does the study survey?")
        other = await session_in(client, organization)
        scoping = (await market_study(client, organization, other))["id"]
        await into_plan(application, ida, plan, scoping)
        on_plan = await decided(client, other, scoping, "Does the survey cover small markets?")
    passed = {"command": "pytest tests/fee_tables", "outcome": "passed", "output_sha256": "a" * 64}
    async with http(ben, **{"Idempotency-Key": secrets.token_hex(16)}) as rest:
        checked = await rest.post(f"{application.url}/v1/results/{commit}/checks", json=passed)
    assert checked.status_code == 201, checked.text
    approved = await confirmed_post(
        application,
        organization,
        lea_member.member_id,
        lea,
        f"{application.url}/v1/results/{commit}:approve",
        {"evidence": [checked.json()["id"]], "reason": "The fee tables match the survey's markets."},
    )
    assert approved.status_code == 201, approved.body
    approval = f"approval:{json.loads(approved.body)['id']}"
    async with http(ida) as rest:
        near = await rest.get(f"{application.url}/v1/trace", params={"node": f"commit:{sha}", "hops": 1})
        recorded = [(await rest.get(f"{application.url}/v1/results/{result}")).json() for result in (commit, analyzed)]
    assert near.status_code == 200, near.text
    approvers = {
        node["ref"]: node["attribution"]["member"]["id"]
        for node in near.json()["nodes"]
        if node["type"] == "approval" and node["attribution"] is not None
    }
    walked = {node["ref"]: node["attribution"] for node in [near.json()["start"], *near.json()["nodes"]]}
    check_node = f"check:{checked.json()['id']}"
    as_recorded = {
        f"commit:{sha}": recorded[0]["attribution"],
        f"result:{analyzed}": recorded[1]["attribution"],
        check_node: next(check["ran_by"] for check in recorded[0]["checks"] if f"check:{check['id']}" == check_node),
    }
    by_ben = walked[f"commit:{sha}"] or {}
    who = [(by_ben.get(key) or {}).get("id") for key in ("session", "member", "device")]

    four = {link for page in await rest_pages(application.url, ida, f"commit:{sha}", 4, 100) for link in page}
    five = {link for page in await rest_pages(application.url, ida, f"commit:{sha}", 5, 100) for link in page}
    run_node, plan_node = f"run:{study['id']}", f"plan:{plan}"
    expected: set[Link] = {
        (f"item:{item}", "baton:implements", requirement),
        (approval, "baton:approves", f"commit:{sha}"),
        (run_node, "baton:partOf", f"item:{item}"),
        (run_node, "baton:partOf", plan_node),
        (in_run, "baton:decides", run_node),
    }
    assert expected <= four
    assert approvers == {approval: encode("mbr", lea_member.member_id)}
    assert {ref: walked.get(ref) for ref in as_recorded} == as_recorded
    assert who == [session, encode("mbr", ben_member.member_id), encode("dev", ben_member.device_id)]
    assert by_ben.get("agent") is not None
    reached = {node for link in four for node in (link[0], link[2])}
    ben_node = f"member:{encode('mbr', ben_member.member_id)}"
    assert {f"activity:{started['id']}", f"session:{session}", ben_node} <= reached
    assert f"device:{encode('dev', ben_member.device_id)}" in reached
    assert [link[1:] for link in four if link[0].startswith("agent:")] == [("actedOnBehalfOf", ben_node)]
    assert (on_plan, "baton:decides", plan_node) in five
