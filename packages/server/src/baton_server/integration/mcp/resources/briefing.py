"""``baton://sessions/{session}/briefing``: the briefing's text form (R11.2, R29.4), at most 2,000 characters.

The handle resolves only to a session of the caller (execution's ``ResolveSession``); any other one, a colleague's
real session included, answers the MCP resource-not-found error exactly like an unknown id. The text is the one
execution composed for agents, the same as ``baton_briefing``'s text part. Reading it needs the ``read`` scope;
without it the resource is not found, as one the caller may not see.
"""

from __future__ import annotations

from collections.abc import Sequence

from mcp.server.caching import CacheHint
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.mcpserver.exceptions import ResourceNotFoundError
from pyfly.container import component
from pyfly.security import SecurityContextHolder

from baton_protocol.ids import InvalidTypeIdError, decode
from baton_server.execution.application.commands import GetBriefing, ResolveSession
from baton_server.integration.mcp.resources import ResourceReader
from baton_server.integration.mcp.text import BRIEFING_LIMIT, Lines
from baton_server.integration.mcp.tools.kit import ToolKit
from baton_server.shared.kernel.errors import Forbidden, NotFound, Unauthorized
from baton_server.shared.web.principal import SCOPE_PERMISSION, BatonPermissionEvaluator, optional_principal

PREFIX = "baton://sessions/"
SUFFIX = "/briefing"
MARKDOWN = "text/markdown"
CACHE_HINT = CacheHint(ttl_ms=30_000, scope="private")


@component
class BriefingResource(ResourceReader):
    def __init__(self, kit: ToolKit, permissions: BatonPermissionEvaluator) -> None:
        self._kit = kit
        self._permissions = permissions

    def handles(self, uri: str) -> bool:
        return uri.startswith(PREFIX) and uri.endswith(SUFFIX)

    def cache_hint(self, uri: str) -> CacheHint:
        return CACHE_HINT

    async def read(self, uri: str) -> Sequence[ReadResourceContents]:
        principal = optional_principal()
        if principal is None:
            raise Unauthorized
        handle = uri.removeprefix(PREFIX).removesuffix(SUFFIX)
        try:
            self._permissions.has_permission(SecurityContextHolder.get_context(), None, SCOPE_PERMISSION + "read")
            named = decode(handle, "ses")
            session = await self._kit.ask(ResolveSession(principal, named))
            briefing = await self._kit.ask(GetBriefing(principal, session))
        except (InvalidTypeIdError, NotFound, Forbidden):
            raise ResourceNotFoundError(f"Unknown resource: {uri}") from None
        text = Lines(BRIEFING_LIMIT).extend(str(briefing.get("text") or "").split("\n")).text()
        return [ReadResourceContents(content=text, mime_type=MARKDOWN)]
