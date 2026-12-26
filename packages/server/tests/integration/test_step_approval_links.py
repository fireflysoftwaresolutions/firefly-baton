"""A run step's result and its approval request, on PostgreSQL 17 through the running server: each names its run
(``Result.run``, ``Request.run``), and the request read alone shows Ben what the step uses that he wrote
(``Request.approver_inputs``), read with the beans the server wires.

The work is a market study: Ben records the fee survey he wrote; Ana frames the question on the built-in market
research playbook and records the framing note under the step, derived from Ben's survey; the step waits for a
maintainer's approval, which baton asks of Ben.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_execution_as_of import session_in_project
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Member,
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http
from packages.server.tests.mcp.test_who_does_what import join_team

pytestmark = pytest.mark.asyncio(loop_scope="module")

QUESTION = "How do small merchants react to a fee on instant payouts?"
NOTE = {
    "uri": "https://docs.acme.example/studies/instant-payouts/framing.md",
    "document_version_id": "v1",
    "content_hash": "ab" * 32,
}
SURVEY = {
    "uri": "https://docs.acme.example/surveys/merchant-fees.pdf",
    "document_version_id": "v3",
    "content_hash": "cd" * 32,
}


async def posted(rest: Any, url: str, body: dict[str, Any]) -> dict[str, Any]:
    answer = await rest.post(url, json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert answer.status_code in (200, 201), (url, answer.status_code, answer.text[:300])
    return dict(answer.json())


async def maintainer(baton: Any, org: Organization, member: Member) -> None:
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO project_grants (org_id, project_id, member_id, role, granted_by) "
            "VALUES ($1, $2, $3, 'maintainer', $3) ON CONFLICT DO NOTHING",
            org.id,
            org.project_id,
            member.member_id,
        )


@dataclass(frozen=True)
class Framed:
    run: str
    note: str
    survey: str
    ben: str
    """Ben's token."""


async def framed(running: Running, org: Organization, tokens: Callable[..., Any], baton: Any) -> Framed:
    """Ana's run with its framing step closed and waiting for Ben's approval."""
    await join_team(baton, org)
    ben = await add_member(baton, org, "Ben")
    await maintainer(baton, org, ben)
    ana, bens = await tokens(org), await tokens(org, member=ben)
    url, project = running.url, encode("prj", org.project_id)
    async with http(bens) as rest:
        survey = await posted(
            rest, f"{url}/v1/results", {"kind": "document_version", "details": SURVEY, "project": project}
        )
    async with http(ana) as rest:
        session = await session_in_project(running, ana, org)
        run = await posted(
            rest,
            f"{url}/v1/playbooks/baton/market-research:start",
            {"project": project, "session": session, "inputs": {"question": QUESTION}},
        )
        frame = next(step["id"] for step in run["steps"] if step["definition_key"] == "frame")
        moves = f"{url}/v1/runs/{run['id']}/steps/{frame}/transitions"
        await posted(rest, moves, {"event": "start"})
        note = await posted(
            rest, f"{url}/v1/results", {"kind": "report", "details": NOTE, "project": project, "step": frame}
        )
        derived = {"from": f"document:{note['id']}", "relation": "wasDerivedFrom", "to": f"document:{survey['id']}"}
        await posted(rest, f"{url}/v1/trace/links", derived)
        closed = await posted(rest, moves, {"event": "close", "glyph": "✓", "text": "The question is framed."})
    assert [need["type"] for need in closed["needs"]] == ["approval"], closed
    return Framed(run["id"], note["id"], survey["id"], bens)


async def test_a_steps_result_and_its_approval_request_name_the_run(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    work = await framed(application, organization, issue, baton)
    url = application.url
    async with http(work.ben) as rest:
        received = await rest.get(f"{url}/v1/requests", params={"direction": "received"})
        assert received.status_code == 200, received.text
        (request,) = [found for found in received.json()["items"] if found["kind"] == "approval"]
        read = await rest.get(f"{url}/v1/requests/{request['id']}")
        result = await rest.get(f"{url}/v1/results/{work.note}")
    assert (read.status_code, result.status_code) == (200, 200), (read.text, result.text)
    assert request["subject"].startswith("step:stp_")
    assert (request.get("run"), read.json().get("run")) == (work.run, work.run)
    assert result.json().get("run") == work.run
    assert "approver_inputs" not in request
    assert read.json().get("approver_inputs") == {
        "member": read.json()["to"]["member"],
        "inputs": 1,
        "wrote_count": 1,
        "wrote": [{"id": work.survey, "kind": "document_version", "title": "merchant-fees.pdf"}],
        "produced": [],
    }
