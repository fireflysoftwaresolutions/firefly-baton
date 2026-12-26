"""Lessons read as of a past moment on PostgreSQL 17 through the running server (ADR 0036, R51): ``getLesson`` and
``listLessons`` as they stood at a journal position, read from ``lessons`` and its history, with the position and its
commit time in the headers.

The example is a research team's lesson about citing a source without its publication date, sharpened once it
happened again, and a second lesson recorded after it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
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

FIRST = "Check a source's publication date before citing it"
SHARPER = "Cite a source only with its publication date and retrieval time"


def once(name: str) -> dict[str, str]:
    """The headers of a write retried safely under ``name``."""
    return {"Idempotency-Key": name.replace(" ", "-")}


def lesson(org: Organization, title: str) -> dict[str, Any]:
    return {
        "scope": {"kind": "project", "project": encode("prj", org.project_id)},
        "title": title,
        "kind": "research",
        "severity": "high",
        "prevention": "Record the publication date beside every citation",
    }


async def test_a_lesson_reads_as_it_stood_at_a_past_position_and_the_list_with_it(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    token = await issue(organization)
    url = f"{application.url}/v1/lessons"
    project = {"project": encode("prj", organization.project_id)}
    async with http(token) as rest:
        created = await rest.post(url, json=lesson(organization, FIRST), headers=once("first lesson"))
        assert created.status_code == 201, created.text
        human, typeid = created.json()["id"], created.json()["uuid"]
        then = int((await rest.get(f"{url}/{human}")).headers["Baton-Journal-Position"])
        changed = await rest.patch(
            f"{url}/{human}",
            json={"title": SHARPER, "severity": "critical", "why": "It happened again in the EU fee study."},
            headers={"If-Match": '"1"', **once("sharpen lesson")},
        )
        assert changed.status_code == 200, changed.text
        later = await rest.post(
            url, json=lesson(organization, "Quote a passage with its page number"), headers=once("second lesson")
        )
        assert later.status_code == 201, later.text
        at = {"as_of": str(then)}
        read = [await rest.get(f"{url}/{ref}", params=params) for ref in (human, typeid) for params in (at, {})]
        unborn = await rest.get(f"{url}/{later.json()['id']}", params=at)
        listed = [await rest.get(url, params={**project, **params}) for params in (at, {})]
        searched = [await rest.get(url, params={**project, "q": "retrieval time", **params}) for params in (at, {})]
    assert [answer.status_code for answer in read] == [200] * 4
    assert [(answer.json()["title"], answer.json()["severity"]) for answer in read] == [
        (FIRST, "high"),
        (SHARPER, "critical"),
    ] * 2
    assert [answer.headers["ETag"] for answer in read[:2]] == ['"1"', '"2"']
    assert read[0].headers["Baton-Journal-Position"] == str(then)
    assert "Baton-As-Of" in read[0].headers
    assert "Baton-As-Of" not in read[1].headers
    assert unborn.status_code == 404, unborn.text
    assert "did_not_exist_as_of" in unborn.json()
    assert [[found["id"] for found in answer.json()["items"]] for answer in listed] == [
        [human],
        [later.json()["id"], human],
    ]
    assert [[found["title"] for found in answer.json()["items"]] for answer in searched] == [[], [SHARPER]]
    assert listed[0].headers["Baton-Journal-Position"] == str(then)
