"""baton for agents built on the Claude Agent SDK: in-process hook callbacks that do what the CLI hooks do.

```python
from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient
from baton_sdk.integrations.claude_agent_sdk import BatonClaudeHooks

hooks = BatonClaudeHooks(origin, token, root="/work/pricing-study", place=place, agent_label="drafting agent")
async with hooks as baton:
    options = ClaudeAgentOptions(cwd="/work/pricing-study", hooks=baton.matchers())
    async with ClaudeSDKClient(options=options) as claude:
        await claude.query("Draft the refund chapter")
        async for message in claude.receive_response():
            print(message)
```

- **Session.** Entering the ``async with`` opens the baton session (``startSession``, host kind
  ``claude-agent-sdk``); leaving it ends the session and releases its session-bound claims. The Python SDK has no
  ``SessionStart`` or ``SessionEnd`` callbacks (claude-agent-sdk 0.2.200), so the context manager stands in for them.
  Without it, the first hook starts the session and the lease ends it.
- **Briefing.** The first ``UserPromptSubmit`` adds the briefing to the model's context, as the CLI's SessionStart
  hook does; :attr:`BatonClaudeHooks.briefing` holds it for a system prompt too.
- **Edits.** ``PreToolUse`` and ``PostToolUse`` on ``Edit|Write|MultiEdit|NotebookEdit`` send ``edit.intent`` and
  ``edit.done``: an edit inside another holder's claim is denied with baton's reason; a warning is allowed and
  reaches the model after the edit. Reads and shell commands are never checked before they run (R12.5).
- **Turns and sub-agents.** ``UserPromptSubmit``, ``Stop``, ``SubagentStart`` and ``SubagentStop`` send
  ``turn.start``, ``turn.end`` and the lane events.

Payloads are read by baton's Claude Code parser, because the SDK runs Claude Code and passes its hook input
unchanged: only ids, paths, tool names and outcomes are read; prompts, file contents and tool output never leave the
process. Install the extra ``firefly-baton-sdk[claude-agent-sdk]``; this module imports the SDK only in
:meth:`BatonClaudeHooks.matchers`.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import time
from collections.abc import Awaitable, Callable, Mapping
from types import TracebackType
from typing import Any, Self, cast

import httpx

from baton_protocol.hooks import HookEvent
from baton_protocol.hooks import claude_code as claude_code_parser
from baton_protocol.hooks.parse import Ignored, ShapeError
from baton_protocol.hooks.render import render
from baton_sdk.integrations._session import BatonAgentSession, HookReply
from baton_sdk.models import SessionStartRequestRepo, WorkPlaceWrite

EDIT_MATCHER = "Edit|Write|MultiEdit|NotebookEdit"
"""The tools whose edits are checked, as the Claude Code plugin's hooks match them (never ``*``: Read has a path)."""
UNPARSABLE_TEXT = "baton: this hook payload could not be read; working uncoordinated for it"
TOOL_TIMEOUT = 5.0
"""Seconds the SDK waits for a callback, as the plugin's ``timeout`` (baton's own budget is 1.5 s)."""
_EVENTS = ("UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "SubagentStart", "SubagentStop")
_TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse"})

HookCallback = Callable[[Mapping[str, Any], str | None, Any], Awaitable[dict[str, Any]]]


class BatonClaudeHooks:
    """The hook callbacks of one Claude Agent SDK session; see the module documentation."""

    def __init__(
        self,
        origin: str,
        token: str,
        *,
        root: str | os.PathLike[str] | None,
        project: str | None = None,
        place: WorkPlaceWrite | None = None,
        repo: SessionStartRequestRepo | None = None,
        agent_label: str | None = None,
        case_insensitive: bool | None = None,
        transport: httpx.BaseTransport | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.session = BatonAgentSession(
            origin,
            token,
            host_kind="claude-agent-sdk",
            root=root,
            project=project,
            place=place,
            repo=repo,
            agent_label=agent_label,
            case_insensitive=case_insensitive,
            transport=transport,
            monotonic=monotonic,
        )
        self._said_unparsable = False

    @property
    def briefing(self) -> str | None:
        """The session's briefing once it started: what needs this agent, who holds what, and the session handle."""
        return self.session.briefing

    async def start(self) -> bool:
        return await asyncio.to_thread(self.session.start)

    async def end(self, *, outcome: str | None = None) -> None:
        await asyncio.to_thread(self.session.end, outcome=outcome)

    async def __aenter__(self) -> Self:
        await self.start()
        return self

    async def __aexit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        await self.end()

    def callbacks(self) -> dict[str, HookCallback]:
        """The callback of each hook event baton uses, with the SDK's ``HookCallback`` signature."""
        return dict.fromkeys(_EVENTS, self._on_event)

    def matchers(self) -> dict[str, list[Any]]:
        """``ClaudeAgentOptions.hooks``: the callbacks in ``claude_agent_sdk.HookMatcher`` objects, under the
        plugin's matchers and timeouts."""
        sdk: Any = importlib.import_module("claude_agent_sdk")
        matchers: dict[str, list[Any]] = {}
        for event, callback in self.callbacks().items():
            matcher = EDIT_MATCHER if event in _TOOL_EVENTS else None
            matchers[event] = [sdk.HookMatcher(matcher=matcher, hooks=[callback], timeout=TOOL_TIMEOUT)]
        return matchers

    async def _on_event(self, data: Mapping[str, Any], tool_use_id: str | None, context: Any) -> dict[str, Any]:
        del tool_use_id, context  # the payload carries the tool use id; the context holds nothing yet
        name = data.get("hook_event_name")
        try:
            parsed = claude_code_parser.parse(dict(data), "declared", self.session.parse_context())
        except ShapeError:
            return self._unparsable(name)
        if isinstance(parsed, Ignored) or not isinstance(parsed, HookEvent):
            return {}
        reply: HookReply = await asyncio.to_thread(self.session.send, parsed)
        return cast(dict[str, Any], json.loads(render("claude-code", parsed.event, reply.decision, reply.text)))

    def _unparsable(self, name: object) -> dict[str, Any]:
        """Allow, and say it once per session; the payload's values are never repeated (C-DX-08)."""
        if self._said_unparsable or name != "PreToolUse":
            return {}
        self._said_unparsable = True
        return cast(dict[str, Any], json.loads(render("claude-code", "edit.intent", "warn", UNPARSABLE_TEXT)))
