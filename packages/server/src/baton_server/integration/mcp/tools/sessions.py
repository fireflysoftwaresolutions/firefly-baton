"""Sessions, status blocks, the briefing and activities (contracts/mcp.md: ``baton_session_end``,
``baton_status_post``, ``baton_briefing``, ``baton_activity_start``, ``baton_activity_end``) and ``baton_session``,
which opens a session (``startSession`` with the MCP request) or resumes the one ``resume`` names.

Each acts in the session the ``session`` argument names (or the only live one, contracts/mcp.md "Sessions") and
sends execution's command or query of its REST operation (``endSession``, ``postStatusBlock``, ``getBriefing``,
``startActivity``, ``transitionActivity``). The briefing's text is the one execution composed for agents (R29.4,
at most 2,000 characters).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pyfly.container import component

from baton_server.execution.application.commands import (
    EndSession,
    GetBriefing,
    GetSession,
    PostStatusBlock,
    ResolveSession,
    StartActivity,
    TouchSession,
    TransitionActivity,
)
from baton_server.execution.domain.sessions import EndReason
from baton_server.integration.hooks.commands import StartSession
from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import BRIEFING_LIMIT, Lines, name, quoted
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.shared.web.commands import Answer
from baton_server.shared.web.representation import body_id, typeid

SESSION_TOKEN_FIELD = "session_token"  # noqa: S105 - the name of the field that holds a secret
# What the hosts of mcp-auth.md call themselves; any other client is "other" (agent mcp:<host>, R38.6).
HOSTS = (("claude-code", "claude-code"), ("codex", "codex"), ("chatgpt", "chatgpt"), ("openai", "chatgpt"),
         ("vscode", "vscode"), ("visual studio code", "vscode"), ("claude", "claude-ai"))  # fmt: skip
HOOKLESS = (
    "Edits are not checked automatically in this host: call baton_check before editing and baton_claim for what "
    "you will change."
)


def host_of(client: str | None) -> str:
    """The ``<host>`` of the agent ``mcp:<host>`` for the client's name."""
    known = (client or "").strip().lower()
    return next((host for needle, host in HOSTS if needle in known), "other")


def opened_text(opened: Mapping[str, Any], hook_text: str | None) -> str:
    session = opened.get("session")
    handle = name(session.get("id")) if isinstance(session, Mapping) else "-"
    lines = Lines(6000).add(f"baton session: {handle}. Pass it as session to every later baton call.")
    lines.add(HOOKLESS)
    briefing = opened.get("briefing")
    text = hook_text
    if text is None:
        text = str(briefing.get("text") or "") if isinstance(briefing, Mapping) else ""
    lines.extend(line for line in text.split("\n")[:60] if line)
    return lines.text()


def activity_text(activity: Mapping[str, Any]) -> str:
    return (
        f"Activity {name(activity.get('id'))} on {name(activity.get('item'))} "
        f"({name(activity.get('title'), 200)}): {name(activity.get('state'))}."
    )


@component
class SessionTools(ToolSet):
    def __init__(self, kit: ToolKit) -> None:
        self._kit = kit

    def tools(self) -> Mapping[str, ToolFunction]:
        return {
            "baton_session": self.open,
            "baton_session_end": self.end,
            "baton_status_post": self.post_status,
            "baton_briefing": self.briefing,
            "baton_activity_start": self.start_activity,
            "baton_activity_end": self.end_activity,
        }

    async def open(self, call: ToolCall) -> ToolAnswer:
        resumed = call.id("resume", "ses")
        if resumed is not None:
            session_id = await self._kit.ask(ResolveSession(call.principal, resumed))
            await self._kit.run(call, TouchSession(call.principal, session_id), lambda body: Answer(body))
            opened = {
                "session": await self._kit.ask(GetSession(call.principal, session_id)),
                "briefing": await self._kit.ask(GetBriefing(call.principal, session_id)),
                "resumed": True,
                "lost_claims": [],
            }
            return ToolAnswer(opened, opened_text(opened, None), position_meta())
        repo = call.mapping("repo")
        body: dict[str, Any] = {"host_kind": f"mcp:{host_of(call.client)}", "hooks": "none"}
        if call.text("host_session_id") is not None:
            body["host_session_id"] = call.text("host_session_id")
        if call.text("agent_label") is not None:
            body["agent_label"] = call.text("agent_label")
        if repo:
            body["repo"] = dict(repo)
        project = body_id(call.text("project"), "prj", "/project") if call.text("project") else None
        if project is not None:
            body["project"] = typeid("prj", project)
        started = await self._kit.send(
            call, StartSession(call.principal, body), lambda value: Answer(value), omit=(SESSION_TOKEN_FIELD,)
        )
        answer = started.get("answer")
        hook_text = str(answer.get("text") or "") if isinstance(answer, Mapping) else None
        opened = {key: started[key] for key in ("session", "briefing", "resumed", "lost_claims") if key in started}
        return ToolAnswer(opened, opened_text(opened, hook_text), position_meta())

    async def end(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        command = EndSession(call.principal, session, EndReason.HOST_END, outcome=call.text("outcome"))
        await self._kit.run(call, command, lambda _: Answer({"ended": True}))
        text = f"Ended session {typeid('ses', session)}; its claims are released."
        return ToolAnswer({"ended": True}, text, position_meta())

    async def post_status(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        block = await self._kit.send(call, PostStatusBlock(call.principal, session, str(call.get("text"))))
        text = Lines(1200).add(f"Posted status block {name(block.get('id'))}:").add(quoted(block.get("text"))).text()
        return ToolAnswer(block, text, position_meta())

    async def briefing(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        briefing = await self._kit.ask(GetBriefing(call.principal, session))
        text = Lines(BRIEFING_LIMIT).extend(str(briefing.get("text") or "").split("\n")).text()
        return ToolAnswer(briefing, text, position_meta(call.text("as_of")))

    async def start_activity(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        command = StartActivity(
            call.principal,
            str(call.get("item")),
            str(call.get("title")),
            session_id=session,
            step_id=call.id("step", "stp"),
        )
        activity = await self._kit.send(call, command)
        return ToolAnswer(activity, activity_text(activity), position_meta())

    async def end_activity(self, call: ToolCall) -> ToolAnswer:
        await self._kit.session(call)
        command = TransitionActivity(call.principal, call.required_id("activity", "act"), str(call.get("event")))
        activity = await self._kit.send(call, command)
        return ToolAnswer(activity, activity_text(activity), position_meta())
