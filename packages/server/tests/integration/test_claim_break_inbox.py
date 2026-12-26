"""A broken claim reaches its holder's inbox (claims.md P9), through the whole server on PostgreSQL 17: the holder
claims a part over REST, an admin breaks it with a reason, and the holder reads the inbox over REST.

The break's notice is an in-process fact whose listeners run in the break's unit, so the inbox item commits with the
break; the server is the MCP suite's running application (every bean, real tokens, the database clock).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from baton_server.coordination.application.claims import ClaimService
from baton_server.identity.application.authentication import Authenticator
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
    start_session,
)
from packages.server.tests.mcp.support import http, path_claim

pytestmark = pytest.mark.asyncio(loop_scope="module")

REASON = "Ben is on leave; Ana takes the methods chapter"


async def test_a_broken_claim_puts_an_inbox_item_naming_the_breaker_and_the_claim_in_the_holders_inbox(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
    start_session: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    ben = await add_member(baton, organization, "Ben")
    ben_token = await issue(organization, member=ben)
    session_id = await start_session(ben_token, organization)
    body = path_claim(organization, "chapters/03-methods.md", session=encode("ses", session_id))
    async with http(ben_token, **{"Idempotency-Key": uuid.uuid4().hex}) as client:
        claimed = await client.post(f"{application.url}/v1/claims", json=body)
    assert claimed.status_code in (200, 201), claimed.text
    claim_id = decode(claimed.json()["claim"]["id"], "clm")

    admin = await application.bean(Authenticator).authenticate_bearer(await issue(organization), "req-break-suite")
    claims = application.bean(ClaimService)
    await application.in_unit(
        organization.id,
        organization.member_id,
        lambda: claims.break_claim(admin, claim_id, reason=REASON, confirm_active=True),
    )

    async with http(ben_token) as client:
        inbox = await client.get(f"{application.url}/v1/inbox")
    assert inbox.status_code == 200, inbox.text
    told = [item for item in inbox.json()["items"] if item["ref"] == encode("clm", claim_id)]
    assert [(item["kind"], item["summary"]) for item in told] == [
        ("break", "Ana broke your claim on chapters/03-methods.md")
    ]  # baton's words only: the breaker's reason is a person's text, never inside the summary (D258)
    (reason,) = [item["reason"] for item in told]
    assert (reason["text"], reason["author"]["id"]) == (REASON, encode("mbr", organization.member_id))
    assert REASON in reason["framed"]  # agents read it framed, with its author
    assert reason["framed"] != REASON
