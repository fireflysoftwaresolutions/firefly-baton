"""AB-54 (and AC-54, AC-159): an MCP call with a token for another audience is challenged, never accepted, and a
token without a tool's scope is challenged to step up at the same resource.

The token is real: Keycloak issues it to the console client of the deployment provider through a real sign-in, so it
has a valid signature from the same Keycloak, and its audience is wrong (contracts/mcp-auth.md, "Token validation").
"""

from __future__ import annotations

import httpx
import pytest

from e2e.harness.connector_oauth import CLAUDE_AI, connect_chat_host
from e2e.harness.keycloak import ConsoleRealm, Keycloak
from e2e.harness.mcp_client import PROTOCOL_VERSIONS, ProtocolVersion, challenge, parse_challenge
from e2e.harness.server import ServerSettings
from e2e.harness.world import Acme, ChatSeat, disconnect
from e2e.scenarios.test_chat_first import chat_surfaces  # noqa: F401 - the fixture that lets Acme connect Claude


@pytest.mark.criteria("AB-54", "AC-159")
@pytest.mark.parametrize("version", PROTOCOL_VERSIONS)
def test_a_token_for_another_audience_gets_the_resource_challenge(
    acme: Acme,
    baton_settings: ServerSettings,
    keycloak_server: Keycloak,
    console_realm: ConsoleRealm,
    version: ProtocolVersion,
) -> None:
    tokens = keycloak_server.authorization_code(
        console_realm.name,
        client_id=console_realm.client_id,
        redirect_uri=f"{acme.server_url}/auth/callback",
        person=acme.members["ana"].person,
        client_secret=baton_settings.oidc_client_secret,
    )
    resource = f"{acme.server_url}/mcp"
    audience = tokens.claims().get("aud") or []
    assert resource not in ([audience] if isinstance(audience, str) else audience)  # really another audience

    answer = challenge(resource, token=tokens.access_token, version=version)
    unauthenticated = challenge(resource, version=version)

    for case in (answer, unauthenticated):
        assert (case.status, case.scheme) == (401, "Bearer")
        assert case.parameters["resource_metadata"] == f"{acme.server_url}/.well-known/oauth-protected-resource/mcp"
        assert "baton.read" in case.parameters["scope"].split()


@pytest.mark.criteria("AC-159")
@pytest.mark.usefixtures("chat_surfaces")
def test_a_connector_token_without_the_claim_scope_gets_the_step_up_challenge_of_the_same_resource(acme: Acme) -> None:
    """AC-159 (R38.2): Ana's connector consented to reading only; its claim call answers 403 ``insufficient_scope``
    naming the claims scope and the resource's metadata, the document the 401 names, which names Acme's
    authorization server."""
    resource = f"{acme.server_url}/mcp"
    metadata_url = f"{acme.server_url}/.well-known/oauth-protected-resource/mcp"
    ana = acme.members["ana"]
    grant = connect_chat_host(resource, acme.keycloak, acme.connector_realm, CLAUDE_AI, ana.person, ("baton.read",))
    call = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "baton_claim",
            "arguments": {},
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientInfo": {"name": "baton-e2e", "version": "1"},
                "io.modelcontextprotocol/clientCapabilities": {},
            },
        },
    }
    headers = {
        "Authorization": f"Bearer {grant.access_token}",
        "Accept": "application/json, text/event-stream",
        "Mcp-Protocol-Version": "2026-07-28",
        "Mcp-Method": "tools/call",
        "Mcp-Name": "baton_claim",
    }

    try:
        answer = httpx.post(resource, json=call, headers=headers, timeout=15)
    finally:
        disconnect(ChatSeat(acme, ana, grant))  # the shared world keeps no connector of this scenario
    metadata = httpx.get(metadata_url, timeout=15).json()

    scheme, parameters = parse_challenge(answer.headers.get("www-authenticate", ""))
    assert (answer.status_code, scheme, parameters.get("error")) == (403, "Bearer", "insufficient_scope"), (
        answer.status_code,
        answer.headers.get("www-authenticate"),
        answer.text[:400],
    )
    assert "baton.claims" in parameters["scope"].split()
    assert parameters["resource_metadata"] == metadata_url
    assert metadata["authorization_servers"] == [acme.keycloak.issuer(acme.connector_realm)]
