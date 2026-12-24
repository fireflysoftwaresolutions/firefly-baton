"""The reports as of a past moment on PostgreSQL 17 through the running server (ADR 0036, R51): each answers what
was true at a journal position, with the position and its commit time in the headers; who may read is decided now.

The example is a pricing study: after the moment read, a field survey project is registered, the study's session
posts its status and writes its log line, a task goes to Now, and an initiative joins the two projects.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_live_as_of import session_in_project
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def sent(rest: Any, url: str, body: dict[str, Any]) -> dict[str, Any]:
    answer = await rest.post(url, json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert answer.status_code in (200, 201), (url, answer.status_code, answer.text[:300])
    return dict(answer.json())


def rows_of(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["project"]["key"]: row for row in report["projects"]}


async def test_the_overview_reads_projects_statuses_log_lines_counts_and_initiatives_as_they_were(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    token = await issue(organization)
    url, study = application.url, encode("prj", organization.project_id)
    overview = f"{url}/v1/reports/overview"
    field_key = f"{organization.slug}/field-survey"
    async with http(token) as rest:
        moment = (await rest.get(overview)).headers["Baton-Journal-Position"]
        field = await sent(
            rest,
            f"{url}/v1/projects",
            {"key": field_key, "name": "Field survey", "team": encode("team", organization.team_id)},
        )
        session = await session_in_project(application, token, organization)
        await sent(rest, f"{url}/v1/sessions/{session}/status", {"text": "- **Done:** the interview guide"})
        await sent(rest, f"{url}/v1/session-log", {"project": study, "outcome": "coded eight interviews"})
        await sent(
            rest,
            f"{url}/v1/items",
            {"type": "task", "title": "Code the last interviews", "project": study, "bucket": "now"},
        )
        initiative = await sent(
            rest,
            f"{url}/v1/initiatives",
            {"slug": f"pricing-{uuid.uuid4().hex[:6]}", "name": "Pricing review", "projects": [study, field["id"]]},
        )
        now = await rest.get(overview)
        then = await rest.get(overview, params={"as_of": moment})
    assert (now.status_code, then.status_code) == (200, 200), then.text
    assert then.headers["Baton-Journal-Position"] == moment
    assert then.headers.get("Baton-As-Of")
    current, past = rows_of(now.json()), rows_of(then.json())
    study_key = next(key for key, row in current.items() if row["project"]["id"] == study)
    assert field_key in current
    assert field_key not in past
    assert current[study_key]["latest_status"]["text"]["text"] == "- **Done:** the interview guide"
    assert past[study_key]["latest_status"] is None
    assert current[study_key]["last_session"]["outcome"]["text"] == "coded eight interviews"
    assert past[study_key]["last_session"] is None
    assert (current[study_key]["now_count"], past[study_key]["now_count"]) == (1, 0)
    assert initiative["id"] in [i["initiative"] for i in now.json()["initiatives"]]
    assert then.json()["initiatives"] == []
