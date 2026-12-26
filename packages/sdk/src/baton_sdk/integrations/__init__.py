"""Helpers that coordinate agents built on host SDKs through baton, in process.

- :mod:`baton_sdk.integrations.claude_agent_sdk`: hook callbacks for the Claude Agent SDK (extra
  ``claude-agent-sdk``).
- :mod:`baton_sdk.integrations.openai_agents`: a tool guardrail and run hooks for the OpenAI Agents SDK (extra
  ``openai-agents``).

Both call the same endpoints as the CLI hooks through :class:`BatonAgentSession`. Importing this package imports
neither host SDK: each helper imports its SDK only inside the functions that build the SDK's own objects.
"""

from baton_sdk.integrations._session import FAIL_OPEN_TEXT, BatonAgentSession, HookReply

__all__ = ["FAIL_OPEN_TEXT", "BatonAgentSession", "HookReply"]
