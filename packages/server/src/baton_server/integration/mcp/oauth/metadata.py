"""OAuth 2.0 protected resource metadata of ``/mcp`` (RFC 9728; contracts/mcp-auth.md "Discovery", C-SE-03).

The same public document answers at ``/.well-known/oauth-protected-resource/mcp`` (the path-suffixed form RFC 9728
derives from the resource ``https://<baton>/mcp``) and at ``/.well-known/oauth-protected-resource``, cacheable for an
hour. ``resource`` is the canonical resource URI, the value the audience mapper puts in ``aud``.

``/mcp/all`` is the same server with every tool listed on a chat host (D209): its own resource
``https://<baton>/mcp/all``, a path because a resource should not carry a query (RFC 8707), with its own document at
``/.well-known/oauth-protected-resource/mcp/all`` that differs only in ``resource``. ``resource_documentation`` is
there only when ``baton.mcp.oauth.documentation-url`` names a page.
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
FULL_SET = "/all"
"""The path suffix of the full tool set's resource (``/mcp/all``)."""
MCP_FULL_PATH = MCP_PATH + FULL_SET
CACHE_CONTROL = "public, max-age=3600"


def full_set_resource(resource: str) -> str:
    """The full tool set's resource for the ``/mcp`` resource ``resource``."""
    return resource + FULL_SET


def metadata_url(properties: BatonProperties, *, full: bool = False) -> str:
    """The document's URL a challenge names: the path-suffixed form for the ``/mcp`` (or ``/mcp/all``) resource."""
    return properties.public_url + (MCP_FULL_PATH if full else MCP_PATH)


def protected_resource_metadata(
    properties: BatonProperties, oauth: McpOAuthProperties, *, full: bool = False
) -> dict[str, Any]:
    issuer = oauth.issuer_of(properties)
    document: dict[str, Any] = {
        "resource": full_set_resource(properties.mcp_resource) if full else properties.mcp_resource,
        "authorization_servers": [issuer] if issuer is not None else [],
        "scopes_supported": list(SCOPES_SUPPORTED),
        "bearer_methods_supported": ["header"],
        "resource_name": "firefly baton",
    }
    documentation = oauth.documentation_of()
    if documentation is not None:
        document["resource_documentation"] = documentation
    return document


@rest_controller
@request_mapping("")
class ProtectedResourceMetadataController:
    def __init__(self, properties: BatonProperties, oauth: McpOAuthProperties) -> None:
        self._document = protected_resource_metadata(properties, oauth)
        self._full_set = protected_resource_metadata(properties, oauth, full=True)

    def _answer(self, document: dict[str, Any] | None = None) -> JSONResponse:
        return JSONResponse(document or self._document, headers={"Cache-Control": CACHE_CONTROL})

    @get_mapping(ROOT_PATH)
    @pre_authorize("permitAll")
    async def get_protected_resource_metadata(self) -> JSONResponse:
        return self._answer()

    @get_mapping(MCP_PATH)
    @pre_authorize("permitAll")
    async def get_mcp_protected_resource_metadata(self) -> JSONResponse:
        return self._answer()

    @get_mapping(MCP_FULL_PATH)
    @pre_authorize("permitAll")
    async def get_mcp_full_set_protected_resource_metadata(self) -> JSONResponse:
        return self._answer(self._full_set)
