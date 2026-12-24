"""The MCP resources (contracts/mcp.md "Resources"): the briefing, the project's note and policy, and the board.

Each ``ResourceReader`` bean answers the URIs it handles, with the cache hint the contract gives each resource
(``ttlMs``, ``cacheScope``); a resource the caller may not see answers the MCP resource-not-found error, exactly like
an unknown one.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence

from mcp.server.caching import CacheHint
from mcp.server.lowlevel.helper_types import ReadResourceContents


class ResourceReader(ABC):
    @abstractmethod
    def handles(self, uri: str) -> bool:
        """True for the URIs this reader answers."""

    @abstractmethod
    async def read(self, uri: str) -> Sequence[ReadResourceContents]:
        """The resource's contents for the caller of the current request."""

    @abstractmethod
    def cache_hint(self, uri: str) -> CacheHint:
        """How long a client may keep a read of ``uri`` fresh, and for whom (contracts/mcp.md "Resources")."""
