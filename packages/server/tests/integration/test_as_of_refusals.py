"""Moments baton cannot answer are refused, on PostgreSQL 17 through the running server (R51.2, R51.5, R51.8, ADR
0036): a read as of tomorrow is in the future, a read as of two years ago is older than the journal keeps, and a
write sent with ``as_of`` is not a read at all, so it answers 400 and changes nothing."""

from __future__ import annotations

import datetime as dt
import uuid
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


async def test_a_board_as_of_tomorrow_or_two_years_ago_and_a_claim_sent_with_as_of_are_refused(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    start_session: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-252: a client reads the board as of tomorrow, then as of two years ago, and sends a claim with as_of. The
    first answers 422 `as-of-in-future`, the second 422 `as-of-before-retention` naming the oldest moment still
    kept, and the third 400 `as-of-on-write`, which creates no claim."""
    person = await issue(organization)
    session_id = await start_session(person, organization, project_id=organization.project_id)
    agent = await issue(organization, kind=TokenKind.SESSION, session_id=session_id)
    url, project = application.url, encode("prj", organization.project_id)
    async with http(person) as rest:
        created = await rest.post(
            f"{url}/v1/items",
            json={"type": "task", "title": "Code the attrition answers", "project": project},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        assert created.status_code == 201, created.text
        today = dt.datetime.now(dt.UTC)
        tomorrow = await rest.get(
            f"{url}/v1/board", params={"project": project, "as_of": (today + dt.timedelta(days=1)).isoformat()}
        )
        long_ago = await rest.get(
            f"{url}/v1/board", params={"project": project, "as_of": (today - dt.timedelta(days=730)).isoformat()}
        )
        head = int((await rest.get(f"{url}/v1/board", params={"project": project})).headers["Baton-Journal-Position"])
    async with http(agent) as rest:
        claim = await rest.post(
            f"{url}/v1/claims",
            params={"as_of": str(head)},
            json={
                "resource": {"kind": "named", "named": "question:attrition"},
                "mode": "exclusive",
                "session": encode("ses", session_id),
            },
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
    async with baton.connect() as connection:
        claims = await connection.fetchval("SELECT count(*) FROM baton.claims WHERE org_id = $1", organization.id)

    assert (tomorrow.status_code, tomorrow.json()["slug"]) == (422, "as-of-in-future"), tomorrow.text
    assert (long_ago.status_code, long_ago.json()["slug"]) == (422, "as-of-before-retention"), long_ago.text
    assert dt.datetime.fromisoformat(long_ago.json()["oldest_as_of"]) <= today
    assert (claim.status_code, claim.json().get("slug")) == (400, "as-of-on-write"), claim.text
    assert claims == 0
