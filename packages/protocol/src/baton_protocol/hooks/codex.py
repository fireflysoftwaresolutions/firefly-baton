"""The Codex parser (0.177.4; contracts/hooks.md, "Codex").

The only edit tool is ``apply_patch``: its paths come from the patch headers in ``tool_input.command``, absolute or
relative to ``cwd``. PostToolUse parses the headers again from its own payload; a rewritten ``updatedInput`` of
another hook is never trusted. Shell commands (``Bash``, also for PowerShell on Windows) are ignored.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from itertools import pairwise

from baton_protocol.hooks.event import DetectedBy, Done, HookEvent, Move, Outcome, PathOp, Tool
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
from baton_protocol.hooks.patch import patch_paths

EDIT_TOOLS = frozenset({"apply_patch"})
_EXIT_CODE = re.compile(r"^Exit code: (-?\d+)", re.MULTILINE)


def parse(payload: Mapping[str, object], detected_by: DetectedBy, context: ParseContext) -> ParseResult:
    name = text(payload, "hook_event_name", required=True)
    event = HOST_EVENTS.get(name)
    if event is None:
        return Ignored(f"{name} is not a hook event baton uses")
    if event not in ("edit.intent", "edit.done"):
        return HookEvent(
            event=event,
            host=host(payload, "codex", detected_by, name, tool_event=False),
            client=context.client,
            repo=context.repo,
            usage=usage(payload) if event == "turn.end" else None,
        )
    tool_name = text(payload, "tool_name", required=True)
    if tool_name not in EDIT_TOOLS:
        return Ignored(f"{tool_name} does not write files through a patch")
    command = optional_text(tool_input(payload), "command")
    if command is None:
        raise ShapeError("tool_input.command is missing")
    named = patch_paths(command)
    if not named:
        return Ignored("the patch names no file")
    cwd = optional_text(payload, "cwd")
    paths, outside = wire_paths(named, context, cwd=cwd)
    done = None
    if event == "edit.done":
        done = Done(outcome=_outcome(payload.get("tool_response")), moves=_moves(named, context, cwd))
    return HookEvent(
        event=event,
        host=host(payload, "codex", detected_by, name, tool_event=True),
        client=context.client,
        repo=context.repo,
        tool=Tool(name=tool_name, kind="patch"),
        paths=tuple(paths),
        outside_count=outside,
        done=done,
    )


def _moves(named: list[tuple[str, PathOp]], context: ParseContext, cwd: str | None) -> tuple[Move, ...]:
    """Each ``Update File`` followed by ``Move to``, when both sides are inside the repository."""
    moves: list[Move] = []
    for (source, first), (target, second) in pairwise(named):
        if first == "move_from" and second == "move_to":
            sides, outside = wire_paths([(source, first), (target, second)], context, cwd=cwd)
            if not outside:
                moves.append(Move(source=sides[0].path, target=sides[1].path))
    return tuple(moves)


def _outcome(response: object) -> Outcome:
    """Read only the exit code line of the tool response; its output text is never kept."""
    if isinstance(response, str):
        match = _EXIT_CODE.search(response)
        if match is not None and int(match.group(1)) != 0:
            return "error"
    return "ok"
