"""A mention in a comment, on PostgreSQL 17 through the running server (R25.4, R25.5, R37.4, R37.6, ADR 0055): the
mention reaches the member's inbox in the comment's own transaction, its ref names the item and then the comment, so
a link opens that comment, and each comment that mentions her gives her its own mention, while an edit adds none."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")


def keyed() -> dict[str, str]:
    return {"Idempotency-Key": uuid.uuid4().hex}


async def test_a_mention_in_a_comment_reaches_the_inbox_with_a_link_to_that_comment(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-99: Ben comments "@ana please check the rounding" on T-1; when his comment's answer returns, Ana's inbox
    already has the mention (written in the comment's transaction, well within 1 second), with a link to the comment:
    its ref is T-1, then `#` and the comment's id. A second comment that mentions her gives a second mention; Ben's
    edit of the first gives none."""
    ben = await add_member(baton, organization, "Ben")
    anas, bens = await issue(organization), await issue(organization, member=ben)
    url, project = application.url, encode("prj", organization.project_id)
    async with http(bens) as rest:
        item = await rest.post(
            f"{url}/v1/items",
            json={"project": project, "type": "task", "title": "Check the rounding of the totals"},
            headers=keyed(),
        )
        assert item.status_code == 201, item.text
        t1 = item.json()["id"]
        first = await rest.post(
            f"{url}/v1/items/{t1}/comments", json={"text": "@ana please check the rounding"}, headers=keyed()
        )
        assert first.status_code == 201, first.text
    async with http(anas) as rest:
        after_one = (await rest.get(f"{url}/v1/inbox", params={"kind": "mention"})).json()["items"]
    async with http(bens) as rest:
        second = await rest.post(
            f"{url}/v1/items/{t1}/comments", json={"text": "@ana and the VAT line too"}, headers=keyed()
        )
        assert second.status_code == 201, second.text
        edited = await rest.patch(
            f"{url}/v1/comments/{first.json()['id']}",
            json={"text": "@ana please check the rounding of the totals"},
            headers={**keyed(), "If-Match": first.headers["ETag"]},
        )
        assert edited.status_code == 200, edited.text
    async with http(anas) as rest:
        after_all = (await rest.get(f"{url}/v1/inbox", params={"kind": "mention"})).json()["items"]

    assert [(m["ref"], m["summary"]) for m in after_one] == [
        (f"{t1}#{first.json()['id']}", f"You were mentioned in a comment on {t1}")
    ]
    assert sorted(m["ref"] for m in after_all) == sorted([f"{t1}#{first.json()['id']}", f"{t1}#{second.json()['id']}"])
