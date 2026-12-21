"""The MCP prompts (contracts/mcp.md "Prompts"): start work, draft a handoff, resolve a conflict.

A prompt never holds another person's text unframed, nor a name or title outside ``sanitize_inline()``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from mcp import types

type PromptFunction = Callable[[Mapping[str, Any]], Awaitable[types.GetPromptResult]]


class PromptSet(ABC):
    @abstractmethod
    def prompts(self) -> Mapping[str, PromptFunction]:
        """The prompt functions by prompt name."""
