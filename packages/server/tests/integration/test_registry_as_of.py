"""The registry's reads as of a past moment on PostgreSQL 17 through the running server (ADR 0036, R51): item types,
schema versions and playbooks as they stood at a journal position, read from ``item_types``, ``schema_documents``
and their history, with the position and its commit time in the headers.

The examples are an organization's market brief type renamed, a memo result kind replaced by a second version that
withdraws the first, and a vendor review playbook published twice.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from baton_server.identity.application.device_login import ADMIN_SCOPES
from baton_server.identity.domain.tokens import TokenKind
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http
from packages.server.tests.unit.registry.test_registry_services import memo, vendor_review

pytestmark = pytest.mark.asyncio(loop_scope="module")

REASON = "The vendor review needs a security step."
TEMPLATE = {
    "title": "Market brief",
    "description": "A short market brief.",
    "fields": [{"name": "market", "label": "Market", "value_kind": "text", "required": True}],
    "sections": [],
    "done_when": [],
    "required_checks": [],
    "required_approvals": [],
    "result_kinds": [],
    "procedure": "baton:playbook/single-step@1",
}


def once(name: str) -> dict[str, str]:
    """The headers of a write retried safely under ``name``."""
    return {"Idempotency-Key": name.replace(" ", "-")}


def _position(answer: Any) -> int:
    return int(answer.headers["Baton-Journal-Position"])


async def test_an_item_type_reads_with_the_name_it_had_at_a_past_position(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    admin = await issue(organization, kind=TokenKind.ADMIN, scopes=ADMIN_SCOPES)
    async with http(admin) as rest:
        created = await rest.post(
            f"{application.url}/v1/item-types",
            json={
                "key": "market-brief",
                "name": "Market brief",
                "prefix": "MB",
                "template": TEMPLATE,
                "reason": REASON,
            },
            headers=once("create market brief"),
        )
        assert created.status_code == 201, created.text
        url = f"{application.url}/v1/item-types/market-brief"
        then = _position(await rest.get(url))
        renamed = await rest.patch(
            url,
            json={"name": "EU market brief", "reason": REASON},
            headers={"If-Match": '"1"', **once("rename market brief")},
        )
        assert renamed.status_code == 200, renamed.text
        now = await rest.get(url)
        past = await rest.get(url, params={"as_of": str(then)})
        before = await rest.get(url, params={"as_of": str(then - 1)})
        listed_then = await rest.get(f"{application.url}/v1/item-types", params={"as_of": str(then)})
        listed_before = await rest.get(f"{application.url}/v1/item-types", params={"as_of": str(then - 1)})
    assert (now.json()["name"], now.json()["version"]) == ("EU market brief", 2)
    assert past.status_code == 200, past.text
    assert (past.json()["name"], past.json()["version"], past.headers["ETag"]) == ("Market brief", 1, '"1"')
    assert past.headers["Baton-Journal-Position"] == str(then)
    assert "Baton-As-Of" in past.headers
    assert "Baton-As-Of" not in now.headers
    assert before.status_code == 404, before.text
    assert "did_not_exist_as_of" in before.json()
    assert listed_then.status_code == 200, listed_then.text
    assert {found["key"]: found["name"] for found in listed_then.json()}["market-brief"] == "Market brief"
    assert "market-brief" not in {found["key"] for found in listed_before.json()}
    assert listed_before.headers["Baton-Journal-Position"] == str(then - 1)


async def test_schema_versions_read_as_published_and_not_yet_withdrawn_at_a_past_position(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    """AC-226 (in part: write naming withdrawn version refused, old items validate): A wrong published version is
    withdrawn by a fixed one."""
    admin = await issue(organization, kind=TokenKind.ADMIN, scopes=ADMIN_SCOPES)
    versions = f"{application.url}/v1/schemas/result-kind/memo/versions"
    async with http(admin) as rest:
        first = await rest.post(versions, json={"document": memo(), "reason": REASON}, headers=once("publish memo 1"))
        assert first.status_code == 201, first.text
        then = _position(await rest.get(f"{versions}/1"))
        second = await rest.post(
            versions,
            json={"document": memo(), "reason": REASON, "based_on": first.json()["ref"]},
            headers=once("publish memo 2"),
        )
        assert second.status_code == 201, second.text
        withdrawn = await rest.post(
            f"{versions}/1:withdraw",
            json={"fixed_by": second.json()["ref"], "reason": REASON},
            headers=once("withdraw memo 1"),
        )
        assert withdrawn.status_code == 200, withdrawn.text
        at = {"as_of": str(then)}
        listed = [await rest.get(versions, params=params) for params in (at, {})]
        first_read = [await rest.get(f"{versions}/1", params=params) for params in (at, {})]
        second_then = await rest.get(f"{versions}/2", params=at)
        newest = [
            await rest.get(
                f"{application.url}/v1/schemas",
                params={"kind": "result-kind", "namespace": "org", "latest": "true", **params},
            )
            for params in (at, {})
        ]
        never = await rest.get(versions, params={"as_of": str(then - 1)})
    assert [[found["version"] for found in answer.json()["items"]] for answer in listed] == [[1], [2, 1]]
    assert [answer.json()["withdrawn_at"] is None for answer in first_read] == [True, False]
    assert first_read[0].headers["Baton-Journal-Position"] == str(then)
    assert second_then.status_code == 404, second_then.text
    assert "did_not_exist_as_of" in second_then.json()
    assert [[found["ref"] for found in answer.json()["items"]] for answer in newest] == [
        ["org:result-kind/memo@1"],
        ["org:result-kind/memo@2"],
    ]
    assert never.status_code == 404, never.text
    assert "did_not_exist_as_of" in never.json()


async def test_a_playbook_reads_its_newest_version_at_a_past_position(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    admin = await issue(organization, kind=TokenKind.ADMIN, scopes=ADMIN_SCOPES)
    versions = f"{application.url}/v1/schemas/playbook/vendor-review/versions"
    url = f"{application.url}/v1/playbooks/org/vendor-review"
    async with http(admin) as rest:
        first = await rest.post(
            versions, json={"document": vendor_review(), "reason": REASON}, headers=once("vendor 1")
        )
        assert first.status_code == 201, first.text
        then = _position(await rest.get(url))
        second = await rest.post(
            versions,
            json={
                "document": vendor_review(description="Review a vendor and its security before signing."),
                "reason": REASON,
                "based_on": first.json()["ref"],
            },
            headers=once("vendor 2"),
        )
        assert second.status_code == 201, second.text
        read = [await rest.get(url, params=params) for params in ({"as_of": str(then)}, {})]
        before = await rest.get(url, params={"as_of": str(then - 1)})
        listed = [
            await rest.get(f"{application.url}/v1/playbooks", params=params) for params in ({"as_of": str(then)}, {})
        ]
    assert [answer.json()["summary"]["ref"] for answer in read] == [
        "org:playbook/vendor-review@1",
        "org:playbook/vendor-review@2",
    ]
    assert read[0].headers["Baton-Journal-Position"] == str(then)
    assert before.status_code == 404, before.text
    assert "did_not_exist_as_of" in before.json()
    assert [
        [found["ref"] for found in answer.json()["items"] if found["ref"].startswith("org:")] for answer in listed
    ] == [["org:playbook/vendor-review@1"], ["org:playbook/vendor-review@2"]]
