"""Place a server answer in the host's hook output shape (contracts/hooks.md, "Rendering answers per host").

The renderer only places text the server built (or the CLI's own fixed fail-open and fail-closed texts); it never
adds payload text (C-DX-10). It always prints one JSON object, ASCII only, and the hook exits 0: exit code 2 and
stderr are read differently by each host and shell. Claude Code and Codex share these shapes in the recorded
versions; ``ask`` is never used because Codex does not support it.
"""

from __future__ import annotations

import json
from typing import Literal

from baton_protocol.hooks.event import EventName

Decision = Literal["allow", "warn", "deny"]
RenderHost = Literal["claude-code", "codex", "unknown"]

_CONTEXT_EVENTS: dict[str, str] = {
    "session.start": "SessionStart",
    "turn.start": "UserPromptSubmit",
    "edit.done": "PostToolUse",
}
_DEFAULT_DENY = "baton: this edit is not allowed now."


def render(host: RenderHost, event: EventName, decision: Decision, text: str, *, degraded: bool = False) -> str:
    """Return the exact stdout for ``event`` with the server's ``decision`` and ``text``.

    ``degraded`` marks a host version whose fixtures for warn texts and post-tool context failed: it gets deny or
    nothing, never a warn text (the board shows ``hooks degraded``). ``host`` is kept for hosts whose shapes will
    differ; Claude Code and Codex print the same objects.
    """
    del host  # both v1 hosts share one shape
    if event == "edit.intent":
        if decision == "deny":
            return _dump(
                {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": text or _DEFAULT_DENY,
                }
            )
        if not text or degraded:
            return "{}"
        return _dump({"hookEventName": "PreToolUse", "permissionDecision": "allow", "permissionDecisionReason": text})
    host_event = _CONTEXT_EVENTS.get(event)
    if host_event is None or not text or (degraded and event == "edit.done"):
        return "{}"
    return _dump({"hookEventName": host_event, "additionalContext": text})


def _dump(specific: dict[str, str]) -> str:
    return json.dumps({"hookSpecificOutput": specific}, ensure_ascii=True, separators=(",", ":"))
