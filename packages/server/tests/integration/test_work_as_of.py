"""Work's reads as of a past moment on PostgreSQL 17 through the running server (ADR 0036, R51): the items list, an
item's children, dependencies, comments and changelog, and the labels, each as they were at a journal position, with
the position and its commit time in the headers; an item's past read before it existed answers 404.

The example is a churn study: a research item renamed as its question sharpened, a sub-task under it, a blocker, a
reviewer's comment and a label, all added after the moment read.
"""

from __future__ import annotations

import uuid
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


async def created(rest: Any, url: str, org: Organization, title: str, **more: Any) -> dict[str, Any]:
    body = {"type": "task", "title": title, "project": encode("prj", org.project_id), **more}
    answer = await rest.post(f"{url}/v1/items", json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert answer.status_code == 201, answer.text
    return dict(answer.json())


async def position(rest: Any, url: str) -> str:
    return str((await rest.get(f"{url}/v1/labels")).headers["Baton-Journal-Position"])


async def test_the_items_list_and_an_items_parts_read_as_they_were(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    token = await issue(organization)
    url = application.url
    async with http(token) as rest:
        study = await created(rest, url, organization, "Survey churn")
        item = f"{url}/v1/items/{study['id']}"
        export = await created(rest, url, organization, "Get the churn export")
        blocked = await rest.post(
            f"{item}/dependencies", json={"blocker": export["id"]}, headers={"Idempotency-Key": "block-on-export"}
        )
        assert blocked.status_code == 201, blocked.text
        moment = await position(rest, url)
        renamed = await rest.patch(
            item,
            json={"title": "Why did retail churn fall?", "reason": "The question got sharper."},
            headers={"If-Match": '"1"', "Idempotency-Key": "rename-the-study"},
        )
        assert renamed.status_code == 200, renamed.text
        await created(rest, url, organization, "Interview three retailers", parent=study["id"])
        panel = await created(rest, url, organization, "Book the retailer panel")
        blocked = await rest.post(
            f"{item}/dependencies", json={"blocker": panel["id"]}, headers={"Idempotency-Key": "block-on-panel"}
        )
        assert blocked.status_code == 201, blocked.text
        commented = await rest.post(
            f"{item}/comments", json={"text": "Start with grocers."}, headers={"Idempotency-Key": "comment"}
        )
        assert commented.status_code == 201, commented.text
        labeled = await rest.post(f"{url}/v1/labels", json={"name": "churn"}, headers={"Idempotency-Key": "label"})
        assert labeled.status_code == 201, labeled.text
        project = encode("prj", organization.project_id)
        reads = {
            "items": (f"{url}/v1/items", {"project": project}),
            "children": (f"{item}/children", {}),
            "dependencies": (f"{item}/dependencies", {}),
            "comments": (f"{item}/comments", {}),
            "changelog": (f"{item}/changelog", {}),
            "labels": (f"{url}/v1/labels", {}),
        }
        now = {name: await rest.get(path, params=params) for name, (path, params) in reads.items()}
        then = {
            name: await rest.get(path, params={**params, "as_of": moment}) for name, (path, params) in reads.items()
        }
    assert {name: answer.status_code for name, answer in then.items()} == dict.fromkeys(reads, 200), then
    assert {name: answer.headers["Baton-Journal-Position"] for name, answer in then.items()} == dict.fromkeys(
        reads, moment
    )
    assert all(answer.headers.get("Baton-As-Of") for answer in then.values())
    assert [i["title"] for i in now["items"].json()["items"] if i["id"] == study["id"]] == [
        "Why did retail churn fall?"
    ]
    assert sorted(i["title"] for i in then["items"].json()["items"]) == ["Get the churn export", "Survey churn"]
    assert [len(now["children"].json()["items"]), len(then["children"].json()["items"])] == [1, 0]
    blockers_now = [row["blocker"] for row in now["dependencies"].json()["blocked_by"]]
    assert blockers_now == [export["id"], panel["id"]]
    assert [row["blocker"] for row in then["dependencies"].json()["blocked_by"]] == [export["id"]]
    assert [len(now["comments"].json()["items"]), len(then["comments"].json()["items"])] == [1, 0]
    assert "churn" in [label["name"] for label in now["labels"].json()["items"]]
    assert "churn" not in [label["name"] for label in then["labels"].json()["items"]]
    changed_now = [line["type"] for line in now["changelog"].json()["items"]]
    assert "item.changed" in changed_now
    assert [line["type"] for line in then["changelog"].json()["items"]] == ["item.dependency_added", "item.created"]


async def test_an_items_parts_before_it_existed_answer_404_with_the_moment(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    token = await issue(organization)
    url = application.url
    async with http(token) as rest:
        before = await position(rest, url)
        study = await created(rest, url, organization, "Survey the installers")
        item = f"{url}/v1/items/{study['id']}"
        answers = [
            await rest.get(f"{item}/{part}", params={"as_of": before})
            for part in ("children", "dependencies", "comments", "changelog")
        ]
    assert [answer.status_code for answer in answers] == [404] * 4
    assert all("did_not_exist_as_of" in answer.json() for answer in answers)


async def test_a_plan_its_list_revisions_and_anchors_read_as_they_were(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    token = await issue(organization)
    url = application.url
    project = encode("prj", organization.project_id)
    async with http(token) as rest:
        before = await position(rest, url)
        made = await rest.post(
            f"{url}/v1/plans",
            json={"kind": "plan", "title": "Churn study plan", "body": "## R1 Scope\nRetail only.", "project": project},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        assert made.status_code == 201, made.text
        plan = f"{url}/v1/plans/{made.json()['id']}"
        moment = await position(rest, url)
        revised = await rest.post(
            f"{plan}/revisions",
            json={
                "body": "## R1 Scope\nRetail and wholesale.\n\n## R2 Method\nInterviews.",
                "title": "Churn study plan, wider",
                "reason": "Wholesale churn matters too.",
                "base_version": 1,
            },
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        assert revised.status_code == 201, revised.text
        reads = {
            "plan": (plan, {}),
            "plans": (f"{url}/v1/plans", {"project": project}),
            "revisions": (f"{plan}/revisions", {}),
            "anchors": (f"{plan}/anchors", {}),
        }
        now = {name: await rest.get(path, params=params) for name, (path, params) in reads.items()}
        then = {
            name: await rest.get(path, params={**params, "as_of": moment}) for name, (path, params) in reads.items()
        }
        earlier = await rest.get(plan, params={"as_of": before})
        preview = await rest.get(f"{plan}/distribution", params={"as_of": moment})
    assert {name: answer.status_code for name, answer in then.items()} == dict.fromkeys(reads, 200), then
    assert {name: answer.headers["Baton-Journal-Position"] for name, answer in then.items()} == dict.fromkeys(
        reads, moment
    )
    assert (now["plan"].json()["title"], then["plan"].json()["title"]) == (
        "Churn study plan, wider",
        "Churn study plan",
    )
    assert (now["plan"].headers["ETag"], then["plan"].headers["ETag"]) == ('"2"', '"1"')
    assert [p["title"] for p in then["plans"].json()["items"]] == ["Churn study plan"]
    assert [r["version"] for r in now["revisions"].json()["items"]] == [2, 1]
    assert [r["version"] for r in then["revisions"].json()["items"]] == [1]
    assert [anchor["anchor"] for anchor in now["anchors"].json()] == ["R1", "R2"]
    assert [anchor["anchor"] for anchor in then["anchors"].json()] == ["R1"]
    assert earlier.status_code == 404, earlier.text
    assert "did_not_exist_as_of" in earlier.json()
    assert preview.status_code == 422, preview.text
    assert preview.json()["errors"][0]["pointer"] == "/query/as_of"
