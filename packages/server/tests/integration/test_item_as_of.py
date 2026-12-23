"""``getItem`` as of a past moment on PostgreSQL 17 through the running server (ADR 0036, R51): the item as it was at
a journal position or a time, read from the history tables, with the position and its commit time in the headers.

The example is a research item renamed twice as its question sharpened.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Member,
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

TITLES = ("Survey churn", "Survey churn in retail", "Why did retail churn fall?")


async def test_an_item_renamed_twice_reads_as_it_was_at_each_position_and_time(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    token = await issue(organization)
    async with http(token) as rest:
        created = await rest.post(
            f"{application.url}/v1/items",
            json={"type": "task", "title": TITLES[0], "project": encode("prj", organization.project_id)},
            headers={"Idempotency-Key": "create-survey-item"},
        )
        assert created.status_code == 201, created.text
        url = f"{application.url}/v1/items/{created.json()['id']}"
        moments: list[int] = []
        for title in TITLES[1:]:
            present = await rest.get(url)
            moments.append(int(present.headers["Baton-Journal-Position"]))
            changed = await rest.patch(
                url,
                json={"title": title, "reason": "The research question got sharper."},
                headers={"If-Match": present.headers["ETag"], "Idempotency-Key": f"rename-{len(moments)}"},
            )
            assert changed.status_code == 200, changed.text
        now = await rest.get(url)
        then = [await rest.get(url, params={"as_of": str(position)}) for position in moments]
        at_times = [await rest.get(url, params={"as_of": answer.headers.get("Baton-As-Of", "")}) for answer in then]
        before = await rest.get(url, params={"as_of": str(moments[0] - 1)})
    assert now.json()["title"] == TITLES[2]
    assert [(answer.status_code, answer.json()["title"], answer.json()["version"]) for answer in then] == [
        (200, TITLES[0], 1),
        (200, TITLES[1], 2),
    ]
    assert [answer.headers["Baton-Journal-Position"] for answer in then] == [str(p) for p in moments]
    assert [answer.headers["ETag"] for answer in then] == ['"1"', '"2"']
    assert [answer.json()["title"] for answer in at_times] == list(TITLES[:2])
    assert before.status_code == 404, before.text
    assert "did_not_exist_as_of" in before.json()


async def outsider(baton: Any, org: Organization) -> Member:
    """A person of the organization in none of its teams, with the project shown to its team only: the item's
    project is hidden from them."""
    member = Member(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute("UPDATE projects SET visibility = 'team' WHERE id = $1", org.project_id)
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name, email) "
            "VALUES ($1, $2, 'person', 'active', 'member', 'Outsider', $3)",
            org.id,
            member.member_id,
            f"{member.member_id.hex[:8]}@{org.slug}.test",
        )
        await connection.execute(
            "INSERT INTO devices (org_id, id, member_id, kind, name, platform) "
            "VALUES ($1, $2, $3, 'local', 'outsider-laptop', 'linux')",
            org.id,
            member.device_id,
            member.member_id,
        )
    return member


async def test_a_past_read_of_a_hidden_item_is_a_plain_not_found_that_tells_nothing_of_its_past(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    token = await issue(organization)
    stranger = await issue(organization, member=await outsider(baton, organization))
    async with http(token) as rest:
        created = await rest.post(
            f"{application.url}/v1/items",
            json={"type": "task", "title": TITLES[0], "project": encode("prj", organization.project_id)},
            headers={"Idempotency-Key": "create-hidden-item"},
        )
        url = f"{application.url}/v1/items/{created.json()['id']}"
        position = (await rest.get(url)).headers["Baton-Journal-Position"]
    async with http(stranger) as rest:
        now = await rest.get(url)
        then = await rest.get(url, params={"as_of": position})
        before = await rest.get(url, params={"as_of": str(int(position) - 1)})
    assert created.status_code == 201, created.text
    assert [answer.status_code for answer in (now, then, before)] == [404, 404, 404]
    assert then.json()["slug"] == "not-found"
    assert "did_not_exist_as_of" not in before.json()
    assert TITLES[0] not in then.text
    assert then.json() == now.json() | {"instance": then.json()["instance"]}  # the past answers as the present
