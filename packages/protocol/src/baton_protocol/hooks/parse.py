"""Turn one host hook payload into a canonical event (contracts/hooks.md, "The canonical hook event").

:func:`parse_payload` detects the host from the payload and the environment, then hands the payload to that
host's parser. Every parser reads an allowlist of fields (paths, ids, tool names, outcomes, durations); tool input
contents, prompt text and transcripts never reach the event (C-DX-07). The result is one of:

- a :class:`HookEvent` to send;
- :class:`Ignored`: a payload baton does not act on (a read, a shell command, a host event baton does not use);
- :class:`Unparsable`: a payload whose shape the parser cannot read; the hook allows the action and reports the
  payload's top-level keys only (R12.6, C-DX-08).

The parsers do no I/O of their own: the caller passes the repository root and the session's client fields, and may
pass ``realpath`` and ``exists`` for the two checks that need the file system.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Literal, cast

from baton_protocol.hooks.detect import detect_host
from baton_protocol.hooks.event import (
    MAX_KEY_LENGTH,
    MAX_PATHS,
    MAX_UNKNOWN_KEYS,
    Client,
    DetectedBy,
    EventName,
    HookEvent,
    Host,
    HostKind,
    PathEntry,
    PathOp,
    Repo,
    Usage,
)
from baton_protocol.paths import to_wire_path

DeclaredHost = Literal["claude-code", "codex"]

HOST_EVENTS: Mapping[str, EventName] = {
    "SessionStart": "session.start",
    "UserPromptSubmit": "turn.start",
    "PreToolUse": "edit.intent",
    "PostToolUse": "edit.done",
    "Stop": "turn.end",
    "SessionEnd": "session.end",
    "SubagentStart": "agent.start",
    "SubagentStop": "agent.stop",
}
"""The host events baton uses; Claude Code and Codex name them the same way."""

CLOUD_MARKER = "CLAUDE_CODE_REMOTE"
"""``true`` in the environment of Claude Code on the web and its cloud sessions."""
_WINDOWS_ABSOLUTE = re.compile(r"^[A-Za-z]:[\\/]")


@dataclass(frozen=True, slots=True)
class ParseContext:
    """What the CLI knows before parsing: the repository and the client fields of this event."""

    root: str | None
    repo: Repo | None
    client: Client
    case_insensitive: bool = False
    realpath: Callable[[str], str] | None = None
    exists: Callable[[str], bool] | None = None


@dataclass(frozen=True, slots=True)
class Ignored:
    """A payload baton does not act on; nothing is sent and the hook prints ``{}``."""

    reason: str


@dataclass(frozen=True, slots=True)
class Unparsable:
    """A payload the parser cannot read; ``keys`` are its top-level field names, never values."""

    reason: str
    keys: tuple[str, ...]
    event_name: str | None = None


ParseResult = HookEvent | Ignored | Unparsable


class ShapeError(Exception):
    """Raised inside a host parser when a field it needs is missing or has the wrong type."""


def parse_payload(
    payload: object,
    environment: Mapping[str, str],
    context: ParseContext,
    *,
    declared: DeclaredHost,
) -> ParseResult:
    """Parse one payload that the hook ``baton hook <declared> …`` received."""
    from baton_protocol.hooks import claude_code, codex

    if not isinstance(payload, dict):
        return Unparsable("the payload is not a JSON object", ())
    fields = cast(dict[str, object], payload)
    detection = detect_host(fields, environment)
    try:
        if detection.kind == "unknown":
            return unknown_host_event(fields, context, declared)
        parser = claude_code.parse if detection.kind == "claude-code" else codex.parse
        parsed = parser(fields, detection.detected_by, context)
    except ShapeError as error:
        name = fields.get("hook_event_name")
        return Unparsable(str(error), top_level_keys(fields), name if isinstance(name, str) else None)
    if isinstance(parsed, HookEvent) and detection.kind == "claude-code" and environment.get(CLOUD_MARKER) == "true":
        # Claude Code on the web and its cloud sessions (contracts/hooks.md "Cloud sessions"): the session advises.
        return replace(parsed, host=replace(parsed.host, cloud=True))
    return parsed


def unknown_host_event(payload: Mapping[str, object], context: ParseContext, declared: DeclaredHost) -> ParseResult:
    """The event of a payload whose host cannot be told: host ``unknown`` with the payload's keys only."""
    del declared  # the host is unknown whatever the hook was installed for
    name = text(payload, "hook_event_name", required=True)
    event = HOST_EVENTS.get(name)
    if event is None:
        return Ignored(f"{name} is not a hook event baton uses")
    return HookEvent(
        event=event,
        host=Host(kind="unknown", detected_by="declared", event_name=name, session_id=session_id(payload)),
        client=context.client,
        repo=context.repo,
        unknown_keys=top_level_keys(payload),
    )


def top_level_keys(payload: Mapping[str, object]) -> tuple[str, ...]:
    """The payload's field names, sorted, each cut to 100 characters, at most 200: never values."""
    return tuple(sorted(key[:MAX_KEY_LENGTH] for key in payload)[:MAX_UNKNOWN_KEYS])


def text(payload: Mapping[str, object], key: str, *, required: bool = False) -> str:
    value = payload.get(key)
    if isinstance(value, str) and value:
        return value
    if required:
        raise ShapeError(f"{key} is missing or not a string")
    return ""


def optional_text(payload: Mapping[str, object], key: str) -> str | None:
    value = payload.get(key)
    return value if isinstance(value, str) and value else None


def session_id(payload: Mapping[str, object]) -> str:
    value = text(payload, "session_id", required=True)
    if len(value) > 200:
        raise ShapeError("session_id is longer than 200 characters")
    return value


def tool_input(payload: Mapping[str, object]) -> Mapping[str, object]:
    value = payload.get("tool_input")
    if not isinstance(value, dict):
        raise ShapeError("tool_input is missing or not an object")
    return cast(dict[str, object], value)


def host(
    payload: Mapping[str, object],
    kind: HostKind,
    detected_by: DetectedBy,
    name: str,
    *,
    tool_event: bool,
) -> Host:
    """The ``host`` part of the event from the allowlisted id fields."""
    return Host(
        kind=kind,
        detected_by=detected_by,
        event_name=name,
        session_id=session_id(payload),
        agent_id=optional_text(payload, "agent_id"),
        agent_type=optional_text(payload, "agent_type"),
        tool_use_id=optional_text(payload, "tool_use_id") if tool_event else None,
        turn_id=optional_text(payload, "turn_id"),
        source=optional_text(payload, "source") if name == "SessionStart" else None,
        permission_mode=optional_text(payload, "permission_mode"),
        model=optional_text(payload, "model"),
    )


def usage(payload: Mapping[str, object]) -> Usage | None:
    """Token usage of a finished turn, when the payload has it."""
    value = payload.get("usage")
    if not isinstance(value, dict):
        return None
    counts = cast(dict[str, object], value)

    def count(key: str) -> int | None:
        item = counts.get(key)
        return item if isinstance(item, int) and not isinstance(item, bool) and item >= 0 else None

    return Usage(
        model=optional_text(payload, "model"), input_tokens=count("input_tokens"), output_tokens=count("output_tokens")
    )


def is_absolute(path: str) -> bool:
    return path.startswith(("/", "\\")) or bool(_WINDOWS_ABSOLUTE.match(path))


def wire_paths(
    raw: Iterable[tuple[str, PathOp]], context: ParseContext, *, cwd: str | None
) -> tuple[list[PathEntry], int]:
    """Wire paths of the paths a tool named, and how many fall outside the repository (not sent, R39.2).

    A relative path is taken relative to the session's working directory ``cwd``. Each path that does not fall
    under the root is retried once with the real path of both sides (symbolic links, 8.3 short names).
    """
    entries: list[PathEntry] = []
    outside = 0
    base = cwd.rstrip("/\\") if cwd else None
    for path, op in raw:
        absolute = path if is_absolute(path) or base is None else base + "/" + path
        key = _to_wire(absolute, context)
        if key is None:
            outside += 1
        else:
            entries.append(PathEntry(path=key, op=op))
    if len(entries) > MAX_PATHS:
        raise ShapeError(f"more than {MAX_PATHS} paths in one event")
    return entries, outside


def _to_wire(path: str, context: ParseContext) -> str | None:
    if context.root is None:
        return None
    key = to_wire_path(context.root, path, case_insensitive=context.case_insensitive)
    if key is None and context.realpath is not None:
        key = to_wire_path(
            context.realpath(context.root), context.realpath(path), case_insensitive=context.case_insensitive
        )
    return key
