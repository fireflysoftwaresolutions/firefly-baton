"""Sessions, status blocks, the briefing and activities (contracts/mcp.md: ``baton_session_end``,
``baton_status_post``, ``baton_briefing``, ``baton_activity_start``, ``baton_activity_end``) and ``baton_session``,
which opens a session (``startSession`` with the MCP request) or resumes the one ``resume`` names. The request names
the project and the place the caller gives (a source and a part of it); a session in a project without a place or
a repository works in the project's first bound source, and execution keeps the named project even when that source
is bound to other projects too.

Each acts in the session the ``session`` argument names (or the only live one, contracts/mcp.md "Sessions") and
sends execution's command or query of its REST operation (``endSession``, ``postStatusBlock``, ``getBriefing``,
``startActivity``, ``transitionActivity``). The briefing's text is the one execution composed for agents (R29.4,
at most 2,000 characters).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any, cast

from pyfly.container import component

from baton_server.execution.application.commands import (
    EndSession,
    GetBriefing,
    PostStatusBlock,
    StartActivity,
    TransitionActivity,
)
from baton_server.execution.domain.sessions import EndReason
from baton_server.integration.hooks.commands import ResumeSession, StartSession
from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import BRIEFING_LIMIT, Lines, name, quoted
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.integration.mcp.tools.projects import project_id
from baton_server.portfolio.application.commands import ListBindings
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.web.commands import Answer
from baton_server.shared.web.representation import typeid

SESSION_TOKEN_FIELD = "session_token"  # noqa: S105 - the name of the field that holds a secret
# The chat hosts by the exact names their clients send (clientInfo.name, case and outer spaces aside): claude.ai and
# Claude Desktop through the Claude connector, ChatGPT through its app. A chat host's session is one fact the
# person-only writes rely on (tools/chat.py), so a name is never matched by a part of it (C-AI-10).
CHAT_CLIENTS = {
    "claude-ai": "claude-ai",
    "claude.ai": "claude-ai",
    "claude": "claude-ai",
    "claude desktop": "claude-ai",
    "chatgpt": "chatgpt",
    "openai-mcp": "chatgpt",
    "openai": "chatgpt",
}
# The coding hosts of mcp-auth.md, by a part of their clients' names; any other client is "other" (R38.6).
CODING_CLIENTS = (("claude-code", "claude-code"), ("claude code", "claude-code"), ("codex", "codex"),
                  ("vscode", "vscode"), ("visual studio code", "vscode"))  # fmt: skip
# The briefing line of contracts/mcp.md "Briefing for hosts without hooks", word for word.
HOOKLESS = (
    "Changes are not checked automatically in this host: before you change shared work (a document, a sheet, a dataset "
    "or a file), claim the parts you will change with baton_claim; for files and folders, call baton_check first."
)


def host_of(client: str | None) -> str:
    """The ``<host>`` of the agent ``mcp:<host>`` for the client's name."""
    known = (client or "").strip().lower()
    chat = CHAT_CLIENTS.get(known)
    if chat is not None:
        return chat
    return next((host for needle, host in CODING_CLIENTS if needle in known), "other")


def only_project(principal: Principal) -> uuid.UUID | None:
    """The one project a token is limited to (a delegation that names one), where a session that names no project,
    repository or place opens; None for a token limited to several projects or to none."""
    projects = principal.project_ids
    return next(iter(projects)) if projects is not None and len(projects) == 1 else None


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
            answer = await self._kit.send(call, ResumeSession(call.principal, resumed))
            opened = {"session": answer["session"], "briefing": answer["briefing"], "resumed": True, "lost_claims": []}
            return ToolAnswer(opened, opened_text(opened, None), position_meta())
        repo = call.mapping("repo")
        body: dict[str, Any] = {"host_kind": f"mcp:{host_of(call.client)}", "hooks": "none"}
        if call.text("host_session_id") is not None:
            body["host_session_id"] = call.text("host_session_id")
        if call.text("agent_label") is not None:
            body["agent_label"] = call.text("agent_label")
        if repo:
            body["repo"] = dict(repo)
        place = call.mapping("place")
        project = await project_id(self._kit, call)
        if project is None and not repo and not place:
            project = only_project(call.principal)
        if project is not None:
            body["project"] = typeid("prj", project)
        if place:
            body["place"] = dict(place)
        elif project is not None and not repo:
            # A session without a repository or a place works in a source of the named project; a project with no
            # source yet (R41.6) gets a session with no place.
            source = await self._source_of(call, project)
            if source is not None:
                body["place"] = {"source": source}
        started = await self._kit.send(
            call,
            StartSession(call.principal, body, tool_call=True),
            lambda value: Answer(value),
            omit=(SESSION_TOKEN_FIELD,),
        )
        answer = started.get("answer")
        hook_text = str(answer.get("text") or "") if isinstance(answer, Mapping) else None
        opened = {key: started[key] for key in ("session", "briefing", "resumed", "lost_claims") if key in started}
        return ToolAnswer(opened, opened_text(opened, hook_text), position_meta())

    async def _source_of(self, call: ToolCall, project: uuid.UUID) -> str | None:
        """The project's first bound source, in the order portfolio lists them; None for a project without one,
        whose sessions have no place."""
        bindings = cast("list[Mapping[str, Any]]", await self._kit.ask(ListBindings(call.principal, project)))
        if not bindings:
            return None
        return str(cast("Mapping[str, Any]", bindings[0]["source"])["id"])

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
        return ToolAnswer(briefing, text, position_meta())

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
