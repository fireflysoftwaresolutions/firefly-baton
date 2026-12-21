"""AB-54 (and AC-54, AC-159): an MCP call with a token for another audience is challenged, never accepted.

The token is real: Keycloak issues it to the console client of the same realm through a real sign-in, so it has the
right issuer and a valid signature, and only its audience is wrong (contracts/mcp-auth.md, "Token validation").
"""

from __future__ import annotations

import pytest

from e2e.harness.keycloak import Keycloak
from e2e.harness.mcp_client import PROTOCOL_VERSIONS, ProtocolVersion, challenge
from e2e.harness.server import ServerSettings
from e2e.harness.world import Acme

CONSOLE_CLIENT = "baton-console"


@pytest.mark.criteria("AB-54", "AC-159")
@pytest.mark.waits_for("identity", "mcp", "mcp-oauth")
@pytest.mark.parametrize("version", PROTOCOL_VERSIONS)
def test_a_token_for_another_audience_gets_the_resource_challenge(
    acme: Acme, baton_settings: ServerSettings, keycloak_server: Keycloak, baton_realm: str, version: ProtocolVersion
) -> None:
    tokens = keycloak_server.authorization_code(
        baton_realm,
        client_id=CONSOLE_CLIENT,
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
