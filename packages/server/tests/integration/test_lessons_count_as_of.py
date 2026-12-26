"""The count of unshared lessons read as of a past moment on PostgreSQL 17 through the running server (ADR 0036,
D62): ``listLessons`` with ``shared=false`` gives ``total``, the number a bulk confirmation states, and as of a
journal position it counts the unshared lessons as they stood then.

The example is a research agent's lessons about sources, recorded from its session, so they stay unshared until a
person confirms them: one before the moment and one after it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.identity.domain.tokens import TokenKind
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
    start_session,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")


def lesson(org: Organization, title: str) -> dict[str, Any]:
    return {
        "scope": {"kind": "project", "project": encode("prj", org.project_id)},
        "title": title,
        "kind": "research",
        "severity": "medium",
        "prevention": "Open the source itself before citing it",
    }


async def test_the_unshared_total_counts_the_lessons_recorded_by_the_moment(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    start_session: Callable[..., Any],  # noqa: F811
) -> None:
    person = await issue(organization)
    agent = await issue(organization, kind=TokenKind.SESSION, session_id=await start_session(person, organization))
    url = f"{application.url}/v1/lessons"
    unshared = {"project": encode("prj", organization.project_id), "shared": "false"}
    async with http(agent) as rest:
        first = await rest.post(
            url,
            json=lesson(organization, "Cite the survey, not the press release about it"),
            headers={"Idempotency-Key": "unshared-first"},
        )
        assert first.status_code == 201, first.text
    async with http(person) as rest:
        then = int((await rest.get(url, params=unshared)).headers["Baton-Journal-Position"])
    async with http(agent) as rest:
        second = await rest.post(
            url,
            json=lesson(organization, "Check whether a statistic was revised before quoting it"),
            headers={"Idempotency-Key": "unshared-second"},
        )
        assert second.status_code == 201, second.text
    async with http(person) as rest:
        read = [await rest.get(url, params={**unshared, **params}) for params in ({"as_of": str(then)}, {})]
    assert [answer.status_code for answer in read] == [200, 200], read[0].text
    assert [answer.json()["total"] for answer in read] == [1, 2]
    assert [[found["id"] for found in answer.json()["items"]] for answer in read] == [
        [first.json()["id"]],
        [second.json()["id"], first.json()["id"]],
    ]
    assert read[0].headers["Baton-Journal-Position"] == str(then)
    assert "Baton-As-Of" in read[0].headers
