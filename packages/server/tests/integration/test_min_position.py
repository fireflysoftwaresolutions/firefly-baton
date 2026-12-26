"""``Baton-Min-Position`` on PostgreSQL 17 through the running server (ADR 0038, D751): a client that wrote at a
position reads at least that position. One primary database and no position-stamped cache mean every current read
already stands at or after any position the client was given, so the header is checked, not waited on:

- at or below the organization's head, the read answers the present, at the head;
- past the head it answers 422 ``as-of-in-future``, as ``as_of`` past the head does; a malformed one 422
  ``validation`` on ``/header/Baton-Min-Position``;
- with ``as_of`` the explicit past read wins, and the header is only checked for its form.

The example is a research item read back right after it was created.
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

HEADER = "Baton-Min-Position"


async def test_a_read_at_or_below_the_head_answers_the_present_and_past_the_head_refuses(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    token = await issue(organization)
    async with http(token) as rest:
        created = await rest.post(
            f"{application.url}/v1/items",
            json={"type": "task", "title": "Survey churn", "project": encode("prj", organization.project_id)},
            headers={"Idempotency-Key": "create-survey-for-min-position"},
        )
        assert created.status_code == 201, created.text
        item = f"{application.url}/v1/items/{created.json()['id']}"
        head = int((await rest.get(item)).headers["Baton-Journal-Position"])
        at_head = await rest.get(item, headers={HEADER: str(head)})
        below = await rest.get(item, headers={HEADER: "1"})
        past = await rest.get(item, headers={HEADER: str(head + 1)})
        malformed = [await rest.get(item, headers={HEADER: value}) for value in ("0", "12a", "-3")]
    assert [answer.status_code for answer in (at_head, below)] == [200, 200]
    assert [answer.headers["Baton-Journal-Position"] for answer in (at_head, below)] == [str(head)] * 2
    assert at_head.json()["title"] == "Survey churn"
    assert past.status_code == 422, past.text
    assert past.json()["slug"] == "as-of-in-future"
    assert [answer.status_code for answer in malformed] == [422] * 3
    assert {answer.json()["slug"] for answer in malformed} == {"validation"}
    assert {answer.json()["errors"][0]["pointer"] for answer in malformed} == {f"/header/{HEADER}"}


async def test_with_as_of_the_past_read_wins_and_the_header_is_only_checked_for_its_form(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    token = await issue(organization)
    async with http(token) as rest:
        created = await rest.post(
            f"{application.url}/v1/items",
            json={"type": "task", "title": "Survey churn", "project": encode("prj", organization.project_id)},
            headers={"Idempotency-Key": "create-survey-for-min-position-as-of"},
        )
        item = f"{application.url}/v1/items/{created.json()['id']}"
        head = int((await rest.get(item)).headers["Baton-Journal-Position"])
        then = await rest.get(item, params={"as_of": str(head)}, headers={HEADER: str(head + 1)})
        malformed = await rest.get(item, params={"as_of": str(head)}, headers={HEADER: "soon"})
    assert created.status_code == 201, created.text
    assert then.status_code == 200, then.text
    assert then.headers["Baton-Journal-Position"] == str(head)
    assert malformed.status_code == 422, malformed.text
    assert malformed.json()["errors"][0]["pointer"] == f"/header/{HEADER}"


async def test_a_read_that_does_not_answer_as_of_refuses_it_rather_than_answer_the_present(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    """``getMe`` reads the caller as it is now: sent with ``as_of`` it answers 422 on ``/query/as_of`` before it
    runs, so no past question gets a present answer; a read that answers ``as_of`` is not touched."""
    token = await issue(organization)
    async with http(token) as rest:
        created = await rest.post(
            f"{application.url}/v1/items",
            json={"type": "task", "title": "Survey churn", "project": encode("prj", organization.project_id)},
            headers={"Idempotency-Key": "create-survey-for-the-as-of-guard"},
        )
        item = f"{application.url}/v1/items/{created.json()['id']}"
        head = (await rest.get(item)).headers["Baton-Journal-Position"]
        me_now = await rest.get(f"{application.url}/v1/me")
        me_then = await rest.get(f"{application.url}/v1/me", params={"as_of": head})
        item_then = await rest.get(item, params={"as_of": head})
    assert me_now.status_code == 200, me_now.text
    assert me_then.status_code == 422, me_then.text
    assert me_then.json()["slug"] == "validation"
    assert me_then.json()["errors"] == [{"pointer": "/query/as_of", "message": "not answered by this read"}]
    assert item_then.status_code == 200, item_then.text
    assert item_then.headers["Baton-Journal-Position"] == head
