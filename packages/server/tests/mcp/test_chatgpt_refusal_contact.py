"""Whom a refusal of the ChatGPT app names (R38.25, R38.13, D556, D557) through the whole server on PostgreSQL 17:
Acme has the ChatGPT app off, Lea Park and Omar Haddad are its active admins, and Ana Ruiz's ChatGPT agent calls
``baton_status``. By default the refusal names nobody, and the console's People list still shows the admins; with the
setting admins it names them by display name only; with the setting text it gives that text and names no admin.

ChatGPT connects with an OAuth access token from the authorization server. Its signature check is the one boundary
replaced: the token verifies as Ana's sign-in through the ChatGPT client, and everything after it (her connector
device, its surface, the refusal and whom it names) is the server's own.
"""

from __future__ import annotations

import base64
import json
import uuid
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.identity.application.connectors import ConnectorSignIn
from baton_server.integration.mcp.oauth.tokens import ConnectorJwtAuthentication
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Member, Running, add_member
from packages.server.tests.mcp.support import http
from packages.server.tests.mcp.test_surface_contacts import (  # noqa: F401 - the console fixture
    MCP_HEADERS,
    acme,
    console,
    person,
    set_contact,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")

STATUS = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "baton_status", "arguments": {}}}
CHATGPT_CLIENT = "chatgpt-connector-7f3a"


def _segment(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


ACCESS_TOKEN = ".".join(
    _segment(part)
    for part in (
        json.dumps({"alg": "ES256"}, separators=(",", ":")).encode(),
        json.dumps({"azp": "chatgpt"}, separators=(",", ":")).encode(),
        b"signature",
    )
)
"""A fake access token, built at run time: three segments, read as a JWT by the signature check the test replaces."""


async def chatgpt_agent(
    application: Running, baton: Any, org: Organization, member: Member, monkeypatch: pytest.MonkeyPatch
) -> str:
    """The member's ChatGPT app, connected earlier through the ChatGPT OAuth client: its device names the client and
    the host, and its access token verifies as the member's sign-in through that client."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO devices (org_id, id, member_id, kind, name, platform, connector_auth, connector_host, "
            "mcp_client_id) VALUES ($1, $2, $3, 'connector', 'ChatGPT', 'connector', 'oauth', 'chatgpt', $4)",
            org.id,
            uuid.uuid4(),
            member.member_id,
            CHATGPT_CLIENT,
        )
    signed_in_at = await application.in_unit(org.id, None, application.bean(DatabaseClock).now)

    async def verified(token: str) -> ConnectorSignIn:
        assert token == ACCESS_TOKEN
        return ConnectorSignIn(
            issuer="https://sso.acme.example/realms/baton",
            member_id=member.member_id,
            client_id=CHATGPT_CLIENT,
            auth_time=signed_in_at,
            scopes=frozenset({Scope.READ, Scope.WORK}),
        )

    jwts = application.bean(ConnectorJwtAuthentication)
    monkeypatch.setattr(ConnectorJwtAuthentication, "configured", property(lambda self: True))
    monkeypatch.setattr(jwts, "verify", verified)
    return ACCESS_TOKEN


async def status_call(application: Running, bearer: str) -> tuple[int, dict[str, Any], str]:
    """``baton_status`` at /mcp: the answer's status, its problem and its whole text."""
    async with http(bearer, **MCP_HEADERS) as client:
        response = await client.post(f"{application.url}/mcp", json=STATUS)
    return response.status_code, dict(response.json()), response.text


async def acme_with_two_admins(baton: Any, org: Organization) -> uuid.UUID:
    """Acme with every surface off, Lea Park (the fixture's first member) and Omar Haddad its active admins."""
    await acme(baton, org)
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE members SET org_role = 'admin' WHERE org_id = $1 AND id = $2", org.id, org.member_id
        )
    return await person(baton, org, "Omar Haddad", role="admin")


async def test_by_default_the_refusal_names_nobody_and_the_people_list_shows_the_admins(
    application: Running,
    organization: Organization,
    baton: Any,
    console: Any,  # noqa: F811 - the fixture imported above
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-441: Acme has the ChatGPT app off, its whom-to-ask setting is nobody (the default), and Lea Park and Omar
    Haddad are Acme's active admins; Ana Ruiz's ChatGPT agent calls `status`. It answers 403 `surface-disabled` whose
    `detail` ends with "Ask an admin of Acme; the console lists them.", with `contact` setting nobody, no admins and
    no text, and no admin's name, member id or email anywhere in the answer; and Ana's Organization, People lists
    Lea Park and Omar Haddad with the role Admin."""
    omar = await acme_with_two_admins(baton, organization)
    ana = await add_member(baton, organization, "Ana Ruiz")
    await set_contact(baton, organization, "nobody")

    status, body, text = await status_call(
        application, await chatgpt_agent(application, baton, organization, ana, monkeypatch)
    )
    async with http(**await console(organization, ana.member_id)) as client:
        people = await client.get(f"{application.url}/v1/members")

    assert (status, body["slug"]) == (403, "surface-disabled")
    assert body["detail"] == "ChatGPT is turned off for Acme. Ask an admin of Acme; the console lists them."
    assert body["contact"] == {"setting": "nobody", "admins": [], "text": None}
    for leak in (
        "Lea Park",
        "Omar Haddad",
        encode("mbr", organization.member_id),
        encode("mbr", omar),
        str(organization.member_id),
        str(omar),
        "@",
    ):
        assert leak not in text, leak
    assert people.status_code == 200, people.text
    admins = sorted(
        (member["display_name"], member["org_role"])
        for member in people.json()["items"]
        if member["org_role"] == "admin"
    )
    assert admins == [("Lea Park", "admin"), ("Omar Haddad", "admin")]


async def test_the_setting_admins_names_the_active_admins_by_display_name_only(
    application: Running, organization: Organization, baton: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-442: Acme has the ChatGPT app off, its whom-to-ask setting is admins, and Lea Park and Omar Haddad are
    Acme's active admins; Ana Ruiz's ChatGPT agent calls `status`. It answers 403 `surface-disabled` whose `detail`
    ends with "Ask an admin of Acme to switch it on: Lea Park, Omar Haddad.", with `contact` setting admins and the
    admins "Lea Park" then "Omar Haddad", each by display name only, and no member id or email anywhere."""
    omar = await acme_with_two_admins(baton, organization)
    ana = await add_member(baton, organization, "Ana Ruiz")
    await set_contact(baton, organization, "admins")

    status, body, text = await status_call(
        application, await chatgpt_agent(application, baton, organization, ana, monkeypatch)
    )

    assert (status, body["slug"]) == (403, "surface-disabled")
    assert (
        body["detail"] == "ChatGPT is turned off for Acme. Ask an admin of Acme to switch it on: Lea Park, Omar Haddad."
    )
    assert body["contact"] == {
        "setting": "admins",
        "admins": [{"display_name": "Lea Park"}, {"display_name": "Omar Haddad"}],
        "text": None,
    }
    for leak in (encode("mbr", organization.member_id), encode("mbr", omar), str(omar), "mbr_", "@"):
        assert leak not in json.dumps(body), leak
        assert leak not in text, leak


async def test_the_setting_text_gives_its_text_and_names_no_admin(
    application: Running, organization: Organization, baton: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-443: Acme has the ChatGPT app off, its whom-to-ask setting is text, with the text "the IT service desk,
    #baton-help in Slack", and Lea Park and Omar Haddad are Acme's active admins; Ana Ruiz's ChatGPT agent calls
    `status`. It answers 403 `surface-disabled` whose `detail` ends with "Acme says whom to ask: the IT service desk,
    #baton-help in Slack.", with `contact` setting text, that text and no admins, and no admin's name, member id or
    email anywhere in the answer."""
    omar = await acme_with_two_admins(baton, organization)
    ana = await add_member(baton, organization, "Ana Ruiz")
    await set_contact(baton, organization, "text", "the IT service desk, #baton-help in Slack")

    status, body, text = await status_call(
        application, await chatgpt_agent(application, baton, organization, ana, monkeypatch)
    )

    assert (status, body["slug"]) == (403, "surface-disabled")
    assert body["detail"] == (
        "ChatGPT is turned off for Acme. Acme says whom to ask: the IT service desk, #baton-help in Slack."
    )
    assert body["contact"] == {"setting": "text", "admins": [], "text": "the IT service desk, #baton-help in Slack"}
    for leak in (
        "Lea Park",
        "Omar Haddad",
        encode("mbr", organization.member_id),
        encode("mbr", omar),
        str(organization.member_id),
        str(omar),
        "mbr_",
        "@",
    ):
        assert leak not in text, leak
