"""Execution's reads as of a past moment on PostgreSQL 17 through the running server (ADR 0036, R51): sessions, the
session log, activities, runs, their messages and decisions, each as it was at a journal position, with the position
and its commit time in the headers; a record that did not exist yet answers 404 with the moment.

The example is Ana's research session running a survey of installers: after the moment read she asks which region
comes first, sends a note on the run, starts an activity on the survey, and ends the session with an outcome.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.identity.application.authentication import Authenticator
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def session_in_project(running: Running, token: str, org: Organization) -> str:
    """A Claude Code session of the token's person in the study's project, started as ``session.start`` starts one."""
    principal = await running.bean(Authenticator).authenticate_bearer(token, "req-execution-as-of")
    sessions = running.bean(SessionService)
    request = SessionStartRequest(host_kind="claude-code", host_session_id=uuid.uuid4().hex, project_id=org.project_id)
    begun = await running.in_unit(org.id, principal.member_id, lambda: sessions.start(principal, request))
    return encode("ses", begun.session.id)


async def posted(rest: Any, url: str, body: dict[str, Any]) -> dict[str, Any]:
    answer = await rest.post(url, json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert answer.status_code in (200, 201, 202), (url, answer.status_code, answer.text[:300])
    return dict(answer.json()) if answer.content else {}


async def test_sessions_activities_runs_messages_and_decisions_read_as_they_were(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    token = await issue(organization)
    url, project = application.url, encode("prj", organization.project_id)
    async with http(token) as rest:
        session = await session_in_project(application, token, organization)
        item = await posted(
            rest, f"{url}/v1/items", {"type": "task", "title": "Survey the installers", "project": project}
        )
        run = await posted(
            rest, f"{url}/v1/runs", {"goal": "Survey the installers", "project": project, "session": session}
        )
        moment = (await rest.get(f"{url}/v1/runs/{run['id']}")).headers["Baton-Journal-Position"]
        decision = await posted(
            rest,
            f"{url}/v1/decisions",
            {
                "run": run["id"],
                "question": "Which region comes first?",
                "options": [{"letter": "A", "text": "The north"}, {"letter": "B", "text": "The coast"}],
                "recommended": "A",
            },
        )
        await posted(rest, f"{url}/v1/runs/{run['id']}/messages", {"kind": "notice", "text": "Start with the north."})
        activity = await posted(
            rest, f"{url}/v1/activities", {"item": item["id"], "title": "Draft the questions", "session": session}
        )
        await posted(rest, f"{url}/v1/sessions/{session}:end", {"outcome": "Drafted the survey questions."})
        reads = {
            "sessions": (f"{url}/v1/sessions", {"project": project}),
            "session log": (f"{url}/v1/session-log", {"project": project}),
            "activities": (f"{url}/v1/activities", {"session": session}),
            "runs": (f"{url}/v1/runs", {"project": project}),
            "run": (f"{url}/v1/runs/{run['id']}", {}),
            "messages": (f"{url}/v1/runs/{run['id']}/messages", {}),
            "decisions": (f"{url}/v1/decisions", {"run": run["id"]}),
        }
        now = {name: await rest.get(path, params=params) for name, (path, params) in reads.items()}
        then = {
            name: await rest.get(path, params={**params, "as_of": moment}) for name, (path, params) in reads.items()
        }
        not_yet = [
            await rest.get(f"{url}/v1/activities/{activity['id']}", params={"as_of": moment}),
            await rest.get(f"{url}/v1/decisions/{decision['id']}", params={"as_of": moment}),
        ]
    assert {name: answer.status_code for name, answer in then.items()} == dict.fromkeys(reads, 200), then
    assert {name: answer.headers["Baton-Journal-Position"] for name, answer in then.items()} == dict.fromkeys(
        reads, moment
    )
    assert all(answer.headers.get("Baton-As-Of") for answer in then.values())

    def states(answer: Any) -> dict[str, str]:
        return {row["id"]: row["state"] for row in answer.json()["items"]}

    assert (states(now["sessions"])[session], states(then["sessions"])[session]) == ("ended", "active")
    assert [len(now["session log"].json()["items"]), len(then["session log"].json()["items"])] == [1, 0]
    assert [len(now["activities"].json()["items"]), len(then["activities"].json()["items"])] == [1, 0]
    assert [len(now["messages"].json()["items"]), len(then["messages"].json()["items"])] == [1, 0]
    assert [len(now["decisions"].json()["items"]), len(then["decisions"].json()["items"])] == [1, 0]
    assert states(then["runs"])[run["id"]] == "running"
    assert then["run"].json()["state"] == "running"
    assert then["run"].headers["ETag"] == f'"{then["run"].json()["version"]}"'
    assert [answer.status_code for answer in not_yet] == [404, 404]
    assert all("did_not_exist_as_of" in answer.json() for answer in not_yet)
