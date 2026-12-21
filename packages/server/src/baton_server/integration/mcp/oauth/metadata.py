"""OAuth 2.0 protected resource metadata of ``/mcp`` (RFC 9728; contracts/mcp-auth.md "Discovery", C-SE-03).

The same public document answers at ``/.well-known/oauth-protected-resource/mcp`` (the path-suffixed form RFC 9728
derives from the resource ``https://<baton>/mcp``) and at ``/.well-known/oauth-protected-resource``, cacheable for an
hour. ``resource`` is the canonical resource URI, the value the audience mapper puts in ``aud``.
"""

from __future__ import annotations

from typing import Any

from pyfly.container import rest_controller
from pyfly.security import pre_authorize
from pyfly.web import get_mapping, request_mapping
from starlette.responses import JSONResponse

from baton_server.configuration import BatonProperties
from baton_server.integration.mcp.oauth.scopes import SCOPES_SUPPORTED
from baton_server.integration.mcp.oauth.settings import McpOAuthProperties

ROOT_PATH = "/.well-known/oauth-protected-resource"
MCP_PATH = ROOT_PATH + "/mcp"
CACHE_CONTROL = "public, max-age=3600"


def metadata_url(properties: BatonProperties) -> str:
    """The document's URL a challenge names: the path-suffixed form for the ``/mcp`` resource."""
    return properties.public_url + MCP_PATH


def protected_resource_metadata(properties: BatonProperties, oauth: McpOAuthProperties) -> dict[str, Any]:
    issuer = oauth.issuer_of(properties)
    return {
        "resource": properties.mcp_resource,
        "authorization_servers": [issuer] if issuer is not None else [],
        "scopes_supported": list(SCOPES_SUPPORTED),
        "bearer_methods_supported": ["header"],
        "resource_name": "firefly baton",
        "resource_documentation": oauth.documentation_of(properties),
    }


@rest_controller
@request_mapping("")
class ProtectedResourceMetadataController:
    def __init__(self, properties: BatonProperties, oauth: McpOAuthProperties) -> None:
        self._document = protected_resource_metadata(properties, oauth)

    def _answer(self) -> JSONResponse:
        return JSONResponse(self._document, headers={"Cache-Control": CACHE_CONTROL})

    @get_mapping(ROOT_PATH)
    @pre_authorize("permitAll")
    async def get_protected_resource_metadata(self) -> JSONResponse:
        return self._answer()

    @get_mapping(MCP_PATH)
    @pre_authorize("permitAll")
    async def get_mcp_protected_resource_metadata(self) -> JSONResponse:
        return self._answer()
