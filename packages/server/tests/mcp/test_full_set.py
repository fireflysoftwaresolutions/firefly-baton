"""Every tool on a chat host through its own resource, ``/mcp/all`` (D209): a path with its own protected resource
metadata, because a resource should not carry a query (RFC 8707). A token for either resource is accepted, a token
for any other resource is refused, and the full set grants nothing ``/mcp`` does not: the same scopes and checks.
"""

from __future__ import annotations

import pytest

from baton_server.configuration import BatonProperties
from baton_server.integration.mcp.oauth.metadata import protected_resource_metadata
from baton_server.integration.mcp.oauth.settings import McpOAuthProperties
from baton_server.integration.mcp.oauth.tokens import TokenRefusedError
from baton_server.integration.mcp.profiles import ToolProfile, profile_of
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.mcp.support import caller
from packages.server.tests.unit.integration.test_mcp_oauth import RESOURCE, KeySet, claims, sign, verifier

FULL = RESOURCE + "/all"


@pytest.mark.parametrize("audience", [RESOURCE, FULL])
@pytest.mark.asyncio
async def test_a_token_for_either_mcp_resource_is_a_connector_sign_in(audience: str) -> None:
    keys = KeySet()
    sign_in = await verifier(keys).verify(sign(keys, claims(aud=[audience, "account"])))
    assert sign_in.client_id == "baton-claude-code"


@pytest.mark.parametrize(
    "audience",
    ["https://other.example/mcp", RESOURCE + "?tools=all", RESOURCE + "/all/more", "https://baton.example"],
)
@pytest.mark.asyncio
async def test_a_token_for_any_other_resource_is_refused(audience: str) -> None:
    keys = KeySet()
    with pytest.raises(TokenRefusedError):
        await verifier(keys).verify(sign(keys, claims(aud=[audience, "account"])))


def test_the_full_sets_metadata_names_its_own_resource_and_the_same_issuer_and_scopes() -> None:
    properties = BatonProperties(profile="test", public_url="https://baton.example")
    oauth = McpOAuthProperties(enabled=True, issuer="https://id.example/realms/baton")
    core = protected_resource_metadata(properties, oauth)
    full = protected_resource_metadata(properties, oauth, full=True)
    assert full["resource"] == FULL
    assert {**full, "resource": RESOURCE} == core


@pytest.mark.parametrize("full", [False, True])
def test_the_metadata_names_no_documentation_page_while_none_is_configured(full: bool) -> None:
    """RFC 9728 makes ``resource_documentation`` optional: a page the server does not serve is never named."""
    properties = BatonProperties(profile="test", public_url="https://baton.example")
    for oauth in (McpOAuthProperties(enabled=True), McpOAuthProperties(enabled=True, documentation_url="  ")):
        assert "resource_documentation" not in protected_resource_metadata(properties, oauth, full=full)


@pytest.mark.parametrize("full", [False, True])
def test_the_metadata_names_the_documentation_page_as_configured(full: bool) -> None:
    properties = BatonProperties(profile="test", public_url="https://baton.example")
    oauth = McpOAuthProperties(enabled=True, documentation_url="https://help.example/baton/connectors")
    document = protected_resource_metadata(properties, oauth, full=full)
    assert document["resource_documentation"] == "https://help.example/baton/connectors"


def test_the_full_sets_path_gives_a_chat_host_every_tool() -> None:
    assert profile_of("claude-ai", caller(Scope.READ), full=True) is ToolProfile.ALL
    assert profile_of("claude-ai", caller(Scope.READ), full=False) is ToolProfile.CHAT
