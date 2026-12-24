"""The trace down from a plan's requirement (R34.2, R34.1), through the running server on PostgreSQL 17: Ana writes
the plan P-1 of a market study, Lea approves it, Ana's agent links two items to its requirement R4 and records a
result in an activity on each, and Lea traces ``P-1#R4`` over the REST API as the console's History page does: both
ways, 5 hops. A walk with direction ``down`` alone follows only the edges that arrive at a node, so it stops at the
items, their activities and results; the sessions, agents and people are reached from those up.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_closed_work_take_requests import confirmed_post
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
    start_session,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

BODY = "# Heat pump study\n\n## Requirements\n\n" + "".join(
    f"- **R{n}** (v1) Survey question block {n}.\n" for n in range(1, 6)
)


async def created(rest: Any, url: str, body: dict[str, Any]) -> dict[str, Any]:
    answer = await rest.post(url, json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert answer.status_code in (200, 201), f"{url}: {answer.text}"
    return answer.json()


async def test_a_trace_down_from_a_requirement_reaches_its_items_activities_sessions_people_and_checked_results(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    start_session: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-123 (in part: the walk goes both ways; down alone must reach the sessions and people): P-1 is
    approved, T-1 and T-2 link to P-1#R4, each has an activity that recorded a result, and T-1's result has a
    passing check. Lea's walk from P-1#R4 answers T-1 and T-2, their activities, the session, the
    agent and Ana, and both results with their verification states (passed and recorded)."""
    url = application.url
    ana = await issue(organization)
    lea_member = await add_member(baton, organization, "Lea")
    lea = await issue(organization, member=lea_member)
    async with baton.transaction("baton_app", organization.id) as connection:  # Lea leads the study's team
        await connection.execute(
            "UPDATE team_members SET role = 'lead' WHERE org_id = $1 AND team_id = $2 AND member_id = $3",
            organization.id,
            organization.team_id,
            lea_member.member_id,
        )
    session = encode("ses", await start_session(ana, organization))
    project = encode("prj", organization.project_id)
    async with http(ana) as rest:
        plan = await created(
            rest, f"{url}/v1/plans", {"kind": "plan", "title": "Heat pump study", "body": BODY, "project": project}
        )
    approved = await confirmed_post(
        application,
        organization,
        lea_member.member_id,
        lea,
        f"{url}/v1/plans/{plan['id']}:approve",
        {"version": plan["version"]},
    )
    assert approved.status_code == 200, approved.body
    assert json.loads(approved.body)["state"] == "approved", approved.body
    requirement = f"requirement:{plan['id']}#R4"
    items: list[str] = []
    activities: list[str] = []
    results: list[str] = []
    async with http(ana) as rest:
        for n, title in enumerate(("Field the installer survey", "Clean the FR answers")):
            item = (await created(rest, f"{url}/v1/items", {"project": project, "type": "task", "title": title}))["id"]
            await created(
                rest,
                f"{url}/v1/trace/links",
                {"from": f"item:{item}", "relation": "baton:implements", "to": requirement},
            )
            activity = (
                await created(rest, f"{url}/v1/activities", {"session": session, "item": item, "title": title})
            )["id"]
            result = await created(
                rest,
                f"{url}/v1/results",
                {
                    "kind": "commit",
                    "activity": activity,
                    "session": session,
                    "details": {"repository": encode("src", organization.source_id), "sha": f"{n + 7}" * 40},
                },
            )
            items.append(item)
            activities.append(activity)
            results.append(result["id"])
        await created(
            rest,
            f"{url}/v1/results/{results[0]}/checks",
            {"command": "pytest", "outcome": "passed", "output_sha256": "a" * 64},
        )
    async with http(lea) as rest:
        answer = await rest.get(f"{url}/v1/trace", params={"node": requirement, "direction": "both", "hops": 5})
    assert answer.status_code == 200, answer.text
    trace = answer.json()
    nodes = {node["ref"]: node for node in trace["nodes"]}
    agent, member = f"agent:{encode('agt', organization.agent_id)}", f"member:{encode('mbr', organization.member_id)}"
    shas = [f"{n + 7}" * 40 for n in range(len(results))]

    assert {f"item:{item}" for item in items} <= nodes.keys(), sorted(nodes)
    assert {f"activity:{activity}" for activity in activities} <= nodes.keys(), sorted(nodes)
    assert {f"session:{session}", agent, member} <= nodes.keys(), sorted(nodes)
    edges = {(edge["from"], edge["relation"], edge["to"]) for edge in trace["edges"]}
    for item, activity, sha in zip(items, activities, shas, strict=True):
        assert {
            (f"item:{item}", "baton:implements", requirement),
            (f"activity:{activity}", "used", f"item:{item}"),
            (f"commit:{sha}", "wasGeneratedBy", f"activity:{activity}"),
        } <= edges, sorted(edges)
    assert [nodes[f"commit:{sha}"]["state"] for sha in shas] == ["passed", "recorded"], sorted(nodes)
