"""``findMemberByEmail`` (POST /v1/members:find-by-email, D254) through the whole server on PostgreSQL 17 with real
tokens: the whole address, normalized, matched through the stored email digest; the email shown only to admins and
the member; only the person's own channels; a read limit per member.

The server is the MCP suite's running application, so the digest is PostgreSQL's ``sha256`` over the stored email
and the tokens are authenticated as hosts present them.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.identity.domain.tokens import AGENT_SCOPES, TokenKind
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Member,
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
    start_session,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

PER_MINUTE = 30


def email_of(member: Member, org: Organization) -> str:
    """The email ``add_member`` stores for a member."""
    return f"{member.member_id.hex[:8]}@{org.slug}.test"


async def find(application: Running, token: str, email: str) -> Any:  # noqa: F811 - the running server's fixture
    async with http(token) as client:
        return await client.post(f"{application.url}/v1/members:find-by-email", json={"email": email})


async def test_a_member_finds_another_by_the_whole_address_and_never_sees_it(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    """AC-360: the whole address as a person types it, with spaces around it and in capitals, finds the member;
    a shorter one finds nobody."""
    ben = await add_member(baton, organization, "Ben")
    carl = await add_member(baton, organization, "Carl")
    carls = await issue(organization, kind=TokenKind.DEVICE, scopes=AGENT_SCOPES, member=carl)
    address = email_of(ben, organization)

    found = await find(application, carls, f"  {address.upper()} ")
    prefix = await find(application, carls, address[:6] + "@" + organization.slug + ".test")
    missing = await find(application, carls, f"nobody@{organization.slug}.test")

    assert found.status_code == 200, found.text
    assert [(member["id"], member["display_name"], member["email"]) for member in found.json()["items"]] == [
        (encode("mbr", ben.member_id), "Ben", None)  # a non-admin never sees another member's email
    ]
    assert found.json()["next_cursor"] is None
    assert (prefix.status_code, prefix.json()["items"]) == (200, [])  # the whole address, never a prefix
    assert (missing.status_code, missing.json()) == (200, {"items": [], "next_cursor": None})


async def test_an_admin_sees_the_email_of_the_member_found(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    ben = await add_member(baton, organization, "Ben")
    admin = await issue(organization, kind=TokenKind.DEVICE, scopes=AGENT_SCOPES)  # Ana is the organization's admin

    found = await find(application, admin, email_of(ben, organization))

    assert [member["email"] for member in found.json()["items"]] == [email_of(ben, organization)]


async def test_a_deactivated_members_address_answers_as_an_address_nobody_has(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    gone = await add_member(baton, organization, "Gil")
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE members SET status = 'deactivated', deactivated_at = now() WHERE org_id = $1 AND id = $2",
            organization.id,
            gone.member_id,
        )
    eva = await add_member(baton, organization, "Eva")
    evas = await issue(organization, kind=TokenKind.DEVICE, scopes=AGENT_SCOPES, member=eva)

    found = await find(application, evas, email_of(gone, organization))
    missing = await find(application, evas, f"nobody@{organization.slug}.test")

    assert (found.status_code, found.json()) == (200, {"items": [], "next_cursor": None})
    assert found.json() == missing.json()


async def test_a_session_token_is_refused_because_only_the_persons_own_channels_find_members(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
    start_session: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    ben = await add_member(baton, organization, "Ben")
    session_id = await start_session(await issue(organization), organization)
    agent = await issue(organization, kind=TokenKind.SESSION, session_id=session_id)

    refused = await find(application, agent, email_of(ben, organization))

    assert refused.status_code == 403, refused.text


async def test_a_caller_past_the_read_limit_gets_429_whether_or_not_the_address_exists(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    ben = await add_member(baton, organization, "Ben")
    dana = await add_member(baton, organization, "Dana")
    danas = await issue(organization, kind=TokenKind.DEVICE, scopes=AGENT_SCOPES, member=dana)
    for _ in range(PER_MINUTE):
        assert (await find(application, danas, f"nobody@{organization.slug}.test")).status_code == 200

    known = await find(application, danas, email_of(ben, organization))
    unknown = await find(application, danas, f"nobody@{organization.slug}.test")

    assert (known.status_code, unknown.status_code) == (429, 429)
    assert known.json()["slug"] == unknown.json()["slug"] == "rate-limited"
    assert int(known.headers["retry-after"]) >= 1
