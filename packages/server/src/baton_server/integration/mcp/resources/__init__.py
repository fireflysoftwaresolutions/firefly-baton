"""The MCP resources (contracts/mcp.md "Resources"): the briefing, the project's note and policy, and the board.

Each ``ResourceReader`` bean answers the URIs it handles; a resource the caller may not see answers the MCP
resource-not-found error, exactly like an unknown one.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence

from mcp.server.lowlevel.helper_types import ReadResourceContents


class ResourceReader(ABC):
    @abstractmethod
    def handles(self, uri: str) -> bool:
        """True for the URIs this reader answers."""

    @abstractmethod
    async def read(self, uri: str) -> Sequence[ReadResourceContents]:
        """The resource's contents for the caller of the current request."""
