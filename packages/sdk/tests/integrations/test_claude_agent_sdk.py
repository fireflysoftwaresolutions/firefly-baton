"""Hook callbacks for the Claude Agent SDK: the CLI hooks' behavior, in process."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest

from baton_sdk.integrations.claude_agent_sdk import BatonClaudeHooks

CONFLICT = "baton: chapters/2/refunds.md is held by Ana (drafting agent on ana-mbp) since 10:02: refund chapter."
CLAUDE_SESSION = "eb6a40b4-c653-47cf-8c41-c0d38782d622"
SECRET_TEXT = "Draft numbers nobody outside the team may see: 4,812 refunds."  # noqa: S105 (document text)


def hooks_for(baton: Any, clock: Any, workspace: Any, **options: Any) -> BatonClaudeHooks:
    return BatonClaudeHooks(
        baton.origin,
        baton.device_token,
        root=workspace,
        place={"source": "src_01jfb0q4z6x8n2m4k6h8g0f2d4", "part": {"kind": "folder", "label": "chapters"}},
        transport=baton.transport(),
        monotonic=clock,
        **options,
    )


def payload(workspace: Any, event: str, tool: str | None = None, **fields: Any) -> dict[str, Any]:
    """A hook input as the SDK passes it (claude-agent-sdk 0.2.200 types: ``PreToolUseHookInput`` and the rest)."""
    base: dict[str, Any] = {
        "session_id": CLAUDE_SESSION,
        "transcript_path": f"/home/ana/.claude/projects/chapters/{CLAUDE_SESSION}.jsonl",
        "cwd": str(workspace),
        "hook_event_name": event,
        "permission_mode": "default",
    }
    if tool is not None:
        base.update(tool_name=tool, tool_use_id="toolu_013MofFNMLiBKEWQBZ92MDWd")
    base.update(fields)
    return base


def edit_input(workspace: Any, event: str = "PreToolUse", **fields: Any) -> dict[str, Any]:
    path = str(workspace / "chapters" / "2" / "refunds.md")
    tool_input = {"file_path": path, "old_string": "# Refunds", "new_string": SECRET_TEXT}
    return payload(workspace, event, "Edit", tool_input=tool_input, **fields)


async def call(hooks: BatonClaudeHooks, data: dict[str, Any]) -> dict[str, Any]:
    callback = hooks.callbacks()[data["hook_event_name"]]
    return await callback(data, data.get("tool_use_id"), {"signal": None})


async def test_an_edit_inside_another_holders_claim_is_denied_with_the_servers_reason(
    baton: Any, clock: Any, workspace: Any
) -> None:
    async with hooks_for(baton, clock, workspace) as hooks:
        baton.answer_next(decision="deny", text=CONFLICT)
        output = await call(hooks, edit_input(workspace))

    assert output == {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": CONFLICT,
        }
    }
    sent = baton.events()[0]
    assert sent["event"] == "edit.intent"
    assert sent["paths"] == [{"path": "chapters/2/refunds.md", "op": "modify", "is_dir": False}]
    assert sent["host"]["session_id"] == CLAUDE_SESSION


async def test_the_first_prompt_brings_the_briefing_to_the_model(baton: Any, clock: Any, workspace: Any) -> None:
    async with hooks_for(baton, clock, workspace) as hooks:
        first = await call(hooks, payload(workspace, "UserPromptSubmit", prompt="Draft the refund chapter"))
        second = await call(hooks, payload(workspace, "UserPromptSubmit", prompt="Now the summary"))

    assert first == {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": baton.briefing}}
    assert second == {}
    assert all(b"Draft the refund chapter" not in sent.raw and b"summary" not in sent.raw for sent in baton.sent)


async def test_reads_and_shell_commands_send_nothing(baton: Any, clock: Any, workspace: Any) -> None:
    """AC-57 (in part: the duration): Reads send nothing."""
    async with hooks_for(baton, clock, workspace) as hooks:
        read = await call(hooks, payload(workspace, "PreToolUse", "Read", tool_input={"file_path": "/etc/hosts"}))
        shell = await call(hooks, payload(workspace, "PreToolUse", "Bash", tool_input={"command": "rm -rf build"}))

    assert (read, shell) == ({}, {})
    assert baton.events() == []


async def test_the_contents_an_agent_writes_never_reach_baton(baton: Any, clock: Any, workspace: Any) -> None:
    """AC-47 (in part: commands, exports and database tables): Content an agent writes never reaches baton."""
    write = {"file_path": str(workspace / "chapters" / "3.md"), "content": SECRET_TEXT}
    async with hooks_for(baton, clock, workspace) as hooks:
        await call(hooks, payload(workspace, "PreToolUse", "Write", tool_input=write))
        response = {"type": "create", "filePath": write["file_path"], "content": SECRET_TEXT}
        await call(hooks, payload(workspace, "PostToolUse", "Write", tool_input=write, tool_response=response))
        await call(hooks, edit_input(workspace))

    assert len(baton.events()) == 3
    assert all(SECRET_TEXT.encode() not in sent.raw for sent in baton.sent)
    assert baton.events()[0]["paths"] == [{"path": "chapters/3.md", "op": "create", "is_dir": False}]


async def test_a_finished_edit_is_recorded_with_its_outcome(baton: Any, clock: Any, workspace: Any) -> None:
    async with hooks_for(baton, clock, workspace) as hooks:
        failed = {"success": False, "error": "old_string not found"}
        output = await call(hooks, edit_input(workspace, "PostToolUse", tool_response=failed, duration_ms=12))

    assert output == {}
    sent = baton.events()[0]
    assert sent["event"] == "edit.done"
    assert sent["done"] == {"outcome": "error", "duration_ms": 12, "content_hashes": {}, "moves": []}


async def test_a_sub_agent_opens_and_closes_a_lane(baton: Any, clock: Any, workspace: Any) -> None:
    async with hooks_for(baton, clock, workspace) as hooks:
        agent = {"agent_id": "agent-7", "agent_type": "fact-checker"}
        await call(hooks, payload(workspace, "SubagentStart", **agent))
        await call(hooks, payload(workspace, "SubagentStop", stop_hook_active=False, **agent))
        await call(hooks, payload(workspace, "Stop", stop_hook_active=False))

    sent = baton.events()
    assert [event["event"] for event in sent] == ["agent.start", "agent.stop", "turn.end"]
    assert sent[0]["host"]["agent_id"] == "agent-7"
    assert sent[0]["host"]["agent_type"] == "fact-checker"


async def test_an_unreadable_payload_is_allowed_and_said_once(baton: Any, clock: Any, workspace: Any) -> None:
    async with hooks_for(baton, clock, workspace) as hooks:
        broken = payload(workspace, "PreToolUse", "Edit", tool_input={"new_string": SECRET_TEXT})
        first = await call(hooks, broken)
        second = await call(hooks, broken)

    assert first == {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "permissionDecisionReason": "baton: this hook payload could not be read; working uncoordinated for it",
        }
    }
    assert second == {}
    assert baton.events() == []


async def test_the_session_starts_on_entry_and_ends_on_exit(baton: Any, clock: Any, workspace: Any) -> None:
    async with hooks_for(baton, clock, workspace, agent_label="drafting agent") as hooks:
        assert hooks.briefing == baton.briefing

    assert [sent.path for sent in baton.sent] == ["/v1/sessions", f"/v1/sessions/{baton.session}:end"]
    assert baton.sent[0].body["host_kind"] == "claude-agent-sdk"


async def test_the_sdk_registers_the_callbacks_and_dispatches_its_hooks_to_them(
    baton: Any, clock: Any, workspace: Any
) -> None:
    sdk = pytest.importorskip("claude_agent_sdk", reason="the claude-agent-sdk extra is not installed")
    baton.answer_next(text="baton: Ben handed you the pricing table.")
    baton.answer_next(decision="deny", text=CONFLICT)
    async with hooks_for(baton, clock, workspace) as hooks:
        matchers = hooks.matchers()
        assert all(isinstance(matcher, sdk.HookMatcher) for group in matchers.values() for matcher in group)
        claude = FakeClaudeCode(
            [
                ("UserPromptSubmit", payload(workspace, "UserPromptSubmit", prompt="Draft the refund chapter")),
                ("PreToolUse", edit_input(workspace)),
            ]
        )
        options = sdk.ClaudeAgentOptions(hooks=matchers)
        async with sdk.ClaudeSDKClient(options=options, transport=claude):
            await asyncio.wait_for(claude.answered.wait(), timeout=5)

    # The plugin's matcher (contracts/packaging.md): never every tool, since Read carries a path too.
    assert claude.registered["PreToolUse"][0]["matcher"] == "Edit|Write|MultiEdit|NotebookEdit"
    assert claude.registered["PostToolUse"][0]["matcher"] == "Edit|Write|MultiEdit|NotebookEdit"
    assert claude.registered["UserPromptSubmit"][0]["matcher"] is None
    prompt, edit = claude.responses
    assert prompt["hookSpecificOutput"]["additionalContext"] == (
        f"{baton.briefing}\nbaton: Ben handed you the pricing table."
    )
    assert edit["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert edit["hookSpecificOutput"]["permissionDecisionReason"] == CONFLICT


class FakeClaudeCode:
    """The Claude Code side of the SDK's control protocol: it answers ``initialize``, then sends one
    ``hook_callback`` request per scripted payload to the callback the SDK registered for its event."""

    def __init__(self, script: list[tuple[str, dict[str, Any]]]) -> None:
        self.script = script
        self.registered: dict[str, list[dict[str, Any]]] = {}
        self.responses: list[dict[str, Any]] = []
        self.answered = asyncio.Event()
        self._inbox: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def connect(self) -> None:
        return None

    def is_ready(self) -> bool:
        return True

    async def write(self, data: str) -> None:
        message = json.loads(data)
        if message.get("type") == "control_request" and message["request"]["subtype"] == "initialize":
            self.registered = message["request"]["hooks"] or {}
            reply = {"subtype": "success", "request_id": message["request_id"], "response": {}}
            await self._inbox.put({"type": "control_response", "response": reply})
            await self._next_hook()
        elif message.get("type") == "control_response":
            self.responses.append(message["response"]["response"])
            if len(self.responses) == len(self.script):
                self.answered.set()
            else:
                await self._next_hook()

    async def _next_hook(self) -> None:
        """One hook at a time, as Claude Code runs the hooks of successive events."""
        index = len(self.responses)
        event, data_in = self.script[index]
        callback = self.registered[event][0]["hookCallbackIds"][0]
        request = {"subtype": "hook_callback", "callback_id": callback, "input": data_in}
        request["tool_use_id"] = data_in.get("tool_use_id")
        await self._inbox.put({"type": "control_request", "request_id": f"cli-{index}", "request": request})

    async def read_messages(self) -> AsyncIterator[dict[str, Any]]:
        while (message := await self._inbox.get()) is not None:
            yield message

    async def end_input(self) -> None:
        return None

    async def close(self) -> None:
        with contextlib.suppress(asyncio.QueueFull):
            self._inbox.put_nowait(None)
