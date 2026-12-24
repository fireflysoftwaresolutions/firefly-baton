"""baton for agents built on the OpenAI Agents SDK: a tool guardrail and run hooks that do what the CLI hooks do.

```python
from pathlib import Path

from agents import Agent, Runner, function_tool
from baton_sdk.integrations.openai_agents import BatonAgentsHooks

hooks = BatonAgentsHooks(origin, token, root="/work/pricing-study", place=place, agent_label="research agent")
async with hooks as baton:

    @function_tool(tool_input_guardrails=[baton.edit_guardrail("path")])
    def write_section(path: str, text: str) -> str:
        (Path("/work/pricing-study") / path).write_text(text, encoding="utf-8")
        return "written"

    agent = Agent(name="drafter", instructions=baton.briefing or "Draft the chapters.", tools=[write_section])
    await Runner.run(agent, "Draft the refund chapter", hooks=baton.run_hooks())
```

- **Session.** Entering the ``async with`` opens the baton session (``startSession``, host kind
  ``openai-agents-sdk``); leaving it ends it. Put :attr:`BatonAgentsHooks.briefing` in the agent's instructions:
  the SDK's run hooks cannot add text to the model's context.
- **The claim check.** :meth:`BatonAgentsHooks.edit_guardrail` is a tool input guardrail for each function tool that
  changes shared work. It reads the paths from the tool's arguments (argument names, or a function of the parsed
  arguments), sends ``edit.intent``, and rejects the call with baton's text when the edit falls inside another
  holder's claim, so the tool does not run and the model reads why. Tool guardrails wrap function tools only;
  hosted tools and handoffs do not pass through them.
- **Run hooks.** :meth:`BatonAgentsHooks.run_hooks` sends ``turn.start`` when an agent starts, ``edit.done`` after a
  checked tool ran, and ``turn.end`` when an agent ends.

Only the paths are taken from the arguments: the rest (the text the tool writes) never leaves the process.
Install the extra ``firefly-baton-sdk[openai-agents]``; this module imports the SDK only in the methods that build
its objects.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from types import TracebackType
from typing import Any, Self, cast

import httpx

from baton_protocol.hooks import ToolKind
from baton_protocol.hooks.parse import ShapeError
from baton_sdk.integrations._session import ALLOW, BatonAgentSession, HookReply
from baton_sdk.models import SessionStartRequestRepo, WorkPlaceWrite

UNREADABLE_TEXT = "baton: the paths of this tool call could not be read; working uncoordinated for it"
TOO_MANY_TEXT = "baton: this tool call names more than 10,000 paths; split it into smaller calls"
PathArguments = str | Sequence[str] | Callable[[Mapping[str, Any]], Iterable[str]]
"""Where a tool's paths are: one argument name, several, or a function of the parsed arguments."""


class BatonAgentsHooks:
    """The guardrail and run hooks of one OpenAI Agents SDK session; see the module documentation."""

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
            host_kind="openai-agents-sdk",
            root=root,
            project=project,
            place=place,
            repo=repo,
            agent_label=agent_label,
            case_insensitive=case_insensitive,
            transport=transport,
            monotonic=monotonic,
        )
        self._checked: dict[str, tuple[str, ToolKind, tuple[str, ...]]] = {}
        self._said_unreadable = False

    @property
    def briefing(self) -> str | None:
        """The session's briefing once it started, for the agent's instructions."""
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

    # -- the claim check ---------------------------------------------------------------------------------------

    async def check_tool_call(
        self, tool: str, call_id: str, arguments: str, *, paths: PathArguments, kind: ToolKind = "modify"
    ) -> HookReply:
        """``edit.intent`` for one tool call whose JSON ``arguments`` name the paths it changes."""
        named = _paths(arguments, paths)
        if named is None:
            return self._unreadable()
        try:
            event = self.session.tool_event("edit.intent", tool=tool, kind=kind, paths=named, tool_use_id=call_id)
        except ShapeError:
            # One event holds at most 10,000 paths; a larger call is refused rather than let through unchecked.
            return HookReply("deny", TOO_MANY_TEXT)
        reply = await asyncio.to_thread(self.session.send, event)
        if reply.decision != "deny" and event.paths:
            self._checked[call_id] = (tool, kind, named)
        return reply

    async def tool_finished(self, call_id: str) -> None:
        """``edit.done`` for a checked call that ran; nothing for any other call."""
        checked = self._checked.pop(call_id, None)
        if checked is None:
            return
        tool, kind, named = checked
        event = self.session.tool_event("edit.done", tool=tool, kind=kind, paths=named, tool_use_id=call_id)
        await asyncio.to_thread(self.session.send, event)

    def edit_guardrail(
        self, paths: PathArguments = "path", *, kind: ToolKind = "modify", name: str = "baton_claim_check"
    ) -> Any:
        """A tool input guardrail (``agents.ToolInputGuardrail``) that rejects a call inside another holder's claim
        with baton's text; attach it with ``function_tool(tool_input_guardrails=[...])``."""
        sdk: Any = importlib.import_module("agents")

        async def check(data: Any) -> Any:
            tool = data.context
            reply = await self.check_tool_call(
                str(tool.tool_name), str(tool.tool_call_id), str(tool.tool_arguments), paths=paths, kind=kind
            )
            if reply.decision == "deny":
                return sdk.ToolGuardrailFunctionOutput.reject_content(reply.text, output_info=reply)
            return sdk.ToolGuardrailFunctionOutput.allow(output_info=reply)

        return sdk.ToolInputGuardrail(guardrail_function=check, name=name)

    def run_hooks(self) -> Any:
        """``Runner.run(..., hooks=...)`` (an ``agents.RunHooks``): turns and the record of each checked call that
        ran."""
        sdk: Any = importlib.import_module("agents")
        base: Any = sdk.RunHooks
        owner = self

        class BatonRunHooks(base):
            async def on_agent_start(self, context: Any, agent: Any) -> None:
                await owner._turn("turn.start")

            async def on_agent_end(self, context: Any, agent: Any, output: Any) -> None:
                await owner._turn("turn.end")

            async def on_tool_end(self, context: Any, agent: Any, tool: Any, result: object) -> None:
                call_id = getattr(context, "tool_call_id", None)
                if isinstance(call_id, str):
                    await owner.tool_finished(call_id)

        return BatonRunHooks()

    async def _turn(self, event: str) -> None:
        if event in ("turn.start", "turn.end"):
            built = self.session.turn_event("turn.start" if event == "turn.start" else "turn.end")
            await asyncio.to_thread(self.session.send, built)

    def _unreadable(self) -> HookReply:
        """Allow, and say it once per session; the arguments are never repeated."""
        if self._said_unreadable:
            return ALLOW
        self._said_unreadable = True
        return HookReply("allow", UNREADABLE_TEXT)


def _paths(arguments: str, where: PathArguments) -> tuple[str, ...] | None:
    """The paths a call names, or None when its arguments cannot be read for them."""
    try:
        parsed: object = json.loads(arguments) if arguments else {}
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    given = cast(dict[str, Any], parsed)
    found: list[object] = []
    try:
        if callable(where):
            found.extend(where(given))
        else:
            for key in (where,) if isinstance(where, str) else where:
                value: object = given.get(key)
                if isinstance(value, list):
                    found.extend(cast(list[object], value))
                elif value is not None:
                    found.append(value)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        return None
    named = tuple(path for path in found if isinstance(path, str) and path)
    return named or None
