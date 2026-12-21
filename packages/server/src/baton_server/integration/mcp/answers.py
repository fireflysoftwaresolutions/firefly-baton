"""What a tool answers: the structured content (the REST body), one text part, and the answer's ``_meta``.

A refusal about the call's content (a conflict, a stale token, a forbidden action, arguments that break the input
schema) is a tool result with ``isError: true`` whose structured content is ``{"problem": <the REST problem>}``,
rendered by the same function as the REST problem advice; protocol errors are left for malformed requests
(contracts/mcp.md "Answers").
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, cast

from mcp import types

from baton_server.integration.mcp.text import CONFLICT_LIMIT, Lines, baton_line, holder_name, name, quoted, until
from baton_server.shared.web.problems import problem_response, unwrap

POSITION_META = "io.firefly.baton/journal_position"
SESSION_REQUIRED = "session-required"
CLAIM_CONFLICT = "claim-conflict"
REASON = "; reason "
MIN_REASON = 20
START_A_SESSION = "Start a baton session first: call baton_session."
AS_OF_META = "io.firefly.baton/as_of"


@dataclass(frozen=True, slots=True)
class ToolAnswer:
    """A tool's answer before it is checked against the tool's output schema."""

    body: Mapping[str, Any]
    text: str
    meta: Mapping[str, Any] = field(default_factory=dict[str, Any])

    def result(self) -> types.CallToolResult:
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=self.text)],
            structured_content=dict(self.body),
            is_error=False,
            _meta=dict(self.meta) if self.meta else None,
        )


class RefusedError(Exception):
    """An answer the REST operation sends with an error status (a denied claim commits its record and answers 409):
    its body is the problem."""

    def __init__(self, problem: Mapping[str, Any]) -> None:
        super().__init__(str(problem.get("detail") or problem.get("slug")))
        self.problem = dict(problem)


def problem_of(error: BaseException) -> dict[str, Any]:
    """The REST problem body of ``error`` (an error a bus wrapped is unwrapped first)."""
    if isinstance(error, RefusedError):
        return dict(error.problem)
    response = problem_response(unwrap(error))
    return cast("dict[str, Any]", json.loads(bytes(response.body)))


def problem_text(problem: Mapping[str, Any]) -> str:
    """The text part of a refusal: what was refused and why, then what the problem names that a model acts on."""
    lines = Lines(CONFLICT_LIMIT if problem.get("slug") == CLAIM_CONFLICT else 1200)
    if problem.get("slug") == SESSION_REQUIRED:
        lines.add(START_A_SESSION)
    conflict = problem.get("slug") == CLAIM_CONFLICT
    title = baton_line(str(problem.get("title") or "Refused"), 40 if conflict else 120)
    # A conflict's detail is coordination's own answer for agents, with the reasons framed in it; the lines below
    # say the same within the budget, so the detail stays in the structured problem only.
    detail = "" if conflict else baton_line(str(problem.get("detail") or ""), 400)
    lines.add(f"Refused ({name(problem.get('slug') or 'error', 60)}): {title}. {detail}".rstrip())
    for conflict in cast("list[Mapping[str, Any]]", problem.get("conflicts") or [])[:5]:
        patterns = ", ".join(str(pattern) for pattern in cast("list[Any]", conflict.get("patterns") or []))
        line = (
            f"- {name(patterns or '-', 60)}: {name(conflict.get('mode'), 20)} claim {name(conflict.get('claim'), 40)} "
            f"held by {holder_name(conflict.get('holder'))} {until(conflict.get('lease_end'))}"
        )
        reason = conflict.get("reason")
        # The reason takes what the line leaves of the budget, so the holder and the lease always reach the model.
        if reason:
            overhead = len(quoted(reason, 1)) - 1  # the frame around one character of the text
            room = lines.room() - len(line) - len(REASON) - overhead
            if room >= MIN_REASON:
                line += REASON + quoted(reason, min(room, 160))
        lines.add(line)
    if problem.get("conflicts"):
        lines.add("Wait for it (baton_claim with wait), ask for a handoff (baton_request_handoff) or pick other work.")
    return lines.text()


def refusal(problem: Mapping[str, Any], meta: Mapping[str, Any] | None = None) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=problem_text(problem))],
        structured_content={"problem": dict(problem)},
        is_error=True,
        _meta=dict(meta) if meta else None,
    )
