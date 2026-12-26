"""The Claude Code parser (2.1.353; contracts/hooks.md, "Claude Code").

Edit tools are ``Edit``, ``Write``, ``MultiEdit`` (older clients) and ``NotebookEdit``; their path is the absolute
``tool_input.file_path`` or ``notebook_path``. Every other tool, Read and Bash included, is ignored: reads send
nothing, and shell commands are caught by the git hooks (R12.3, R12.5).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

from baton_protocol.hooks.event import DetectedBy, Done, HookEvent, Outcome, PathOp, Tool, ToolKind
from baton_protocol.hooks.parse import (
    HOST_EVENTS,
    Ignored,
    ParseContext,
    ParseResult,
    ShapeError,
    host,
    optional_text,
    text,
    tool_input,
    usage,
    wire_paths,
)

EDIT_TOOLS: Mapping[str, ToolKind] = {
    "Edit": "modify",
    "MultiEdit": "modify",
    "Write": "create",
    "NotebookEdit": "notebook",
}


def parse(payload: Mapping[str, object], detected_by: DetectedBy, context: ParseContext) -> ParseResult:
    name = text(payload, "hook_event_name", required=True)
    event = HOST_EVENTS.get(name)
    if event is None:
        return Ignored(f"{name} is not a hook event baton uses")
    if event not in ("edit.intent", "edit.done"):
        return HookEvent(
            event=event,
            host=host(payload, "claude-code", detected_by, name, tool_event=False),
            client=context.client,
            repo=context.repo,
            usage=usage(payload) if event == "turn.end" else None,
        )
    tool_name = text(payload, "tool_name", required=True)
    kind = EDIT_TOOLS.get(tool_name)
    if kind is None:
        return Ignored(f"{tool_name} does not write files")
    arguments = tool_input(payload)
    path = optional_text(arguments, "notebook_path" if tool_name == "NotebookEdit" else "file_path")
    if path is None:
        raise ShapeError(f"tool_input has no path for {tool_name}")
    op: PathOp = _write_op(payload, event, path, context) if tool_name == "Write" else "modify"
    paths, outside = wire_paths([(path, op)], context, cwd=optional_text(payload, "cwd"))
    duration = payload.get("duration_ms")
    return HookEvent(
        event=event,
        host=host(payload, "claude-code", detected_by, name, tool_event=True),
        client=context.client,
        repo=context.repo,
        tool=Tool(name=tool_name, kind=kind),
        paths=tuple(paths),
        outside_count=outside,
        done=None
        if event == "edit.intent"
        else Done(
            outcome=_outcome(payload.get("tool_response")),
            duration_ms=duration
            if isinstance(duration, int) and not isinstance(duration, bool) and duration >= 0
            else None,
        ),
    )


def _write_op(payload: Mapping[str, object], event: str, path: str, context: ParseContext) -> PathOp:
    """``create`` or ``modify`` for a Write: after the write from the response's ``type`` flag, before it from
    whether the file exists (the file always exists once the write ran)."""
    if event == "edit.done":
        response = payload.get("tool_response")
        kind = cast(dict[str, object], response).get("type") if isinstance(response, dict) else None
        if kind in ("create", "update"):
            return "create" if kind == "create" else "modify"
    return "modify" if context.exists is not None and context.exists(path) else "create"


def _outcome(response: object) -> Outcome:
    """``error`` when the tool response says so; only the flags are read, never the contents."""
    if isinstance(response, dict):
        fields = cast(dict[str, object], response)
        if fields.get("success") is False:
            return "error"
        error = fields.get("error")
        if isinstance(error, str) and error:
            return "error"
    return "ok"
