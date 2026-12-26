"""What a tool answers: the structured content (the REST body), one text part, and the answer's ``_meta``.

Hosts show the structured content to the model too, so every ``AuthoredText`` in it carries its frame in ``text`` as
well as in ``framed``, and a session's run goal, a plain string, carries its frame in its place: text another person
wrote reaches the model cleaned and framed as the text part has it, never as written. The live board's snapshot is
framed too, since a host without MCP Apps can call ``baton_board``; the MCP App shows people the texts as written,
which travel in the answer's ``_meta`` (``AS_WRITTEN_META``, ``written_texts``), the part hosts do not give the model.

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

from baton_server.integration.mcp.text import (
    CONFLICT_LIMIT,
    Lines,
    author_name,
    baton_line,
    holder_name,
    member_name,
    name,
    quoted,
    until,
    whole_name,
)
from baton_server.shared.kernel.text import frame
from baton_server.shared.web.problems import problem_response, unwrap

POSITION_META = "io.firefly.baton/journal_position"
SESSION_REQUIRED = "session-required"
CLAIM_CONFLICT = "claim-conflict"
REASON = "; reason "
MIN_REASON = 20
# Coordination's conflict detail names the first three conflicts, each reason framed at 120 characters.
DETAIL_CONFLICTS = 3
NAMED_CONFLICTS = 3
"""The text names at most three conflicting claims and counts the rest (R6.2), as the hook answer does."""
DETAIL_REASON_LIMIT = 120
START_A_SESSION = "Start a baton session first: call baton_session."
PARKED = "parked"
WAYS_ON = "Wait for it (baton_claim with wait), ask for a handoff (baton_request_handoff) or pick other work."
WAYS_ON_BESIDE_RESERVED = (
    "Wait for it (baton_claim with wait), ask for a handoff of a held claim (baton_request_handoff) or pick other work."
)
WAYS_ON_RESERVED = "Wait for it (baton_claim with wait) or pick other work."
AS_OF_META = "io.firefly.baton/as_of"
AS_WRITTEN_META = "io.firefly.baton/as_written"


AUTHORED_KEYS = frozenset({"text", "author", "framed"})
GOAL_LIMIT = 2000
"""``Session.run.goal``'s ``maxLength``: the goal's frame fits in it."""
GROWTH = 3
"""The most characters ``frame()`` writes for one character of the author's: a newline and the quote mark after it."""


def framed_for_agents(value: Any) -> Any:
    """``value`` with the ``text`` of every ``AuthoredText`` in it replaced by its ``framed``, and the goal of every
    session's run, a plain string in the REST body, replaced by its frame: the text as the model may read it (control
    and invisible characters removed, the frame's marks escaped, wrapped with its author)."""
    if isinstance(value, Mapping):
        found = cast("Mapping[str, Any]", value)
        if (
            set(found) <= AUTHORED_KEYS
            and {"text", "author"} <= set(found)
            and isinstance(found.get("text"), str)
            and isinstance(found.get("framed"), str)
        ):
            return {**found, "text": found["framed"]}
        return _with_framed_goal({key: framed_for_agents(item) for key, item in found.items()})
    if isinstance(value, list):
        return [framed_for_agents(item) for item in cast("list[Any]", value)]
    return value


def written_texts(body: Mapping[str, Any]) -> dict[str, str]:
    """Each string of ``body`` that ``framed_for_agents`` frames (an ``AuthoredText.text``, a session's run goal), as
    written, by its JSON Pointer (RFC 6901) in the framed body: what the MCP App puts back before it shows people the
    board, in the order the body has them."""
    found: dict[str, str] = {}
    _differing(body, framed_for_agents(body), "", found)
    return found


def _differing(written: Any, framed: Any, pointer: str, found: dict[str, str]) -> None:
    if isinstance(written, str):
        if written != framed:
            found[pointer] = written
    elif isinstance(written, Mapping):
        mapping = cast("Mapping[str, Any]", written)
        framed_mapping = cast("Mapping[str, Any]", framed)
        for key, item in mapping.items():
            _differing(item, framed_mapping[key], f"{pointer}/{_pointer_token(key)}", found)
    elif isinstance(written, list):
        framed_list = cast("list[Any]", framed)
        for index, item in enumerate(cast("list[Any]", written)):
            _differing(item, framed_list[index], f"{pointer}/{index}", found)


def _pointer_token(key: str) -> str:
    """A key as a JSON Pointer reference token: ``~`` as ``~0``, then ``/`` as ``~1`` (RFC 6901, section 3)."""
    return key.replace("~", "~0").replace("/", "~1")


def _with_framed_goal(body: dict[str, Any]) -> dict[str, Any]:
    """A ``Session`` (its id ``ses_…``) with its run's goal in its frame, by the session's member: a run's goal is its
    owner's, and only the owner's sessions carry the run. Any other mapping as it is."""
    run, session_id = body.get("run"), body.get("id")
    if not (isinstance(session_id, str) and session_id.startswith("ses_") and isinstance(run, Mapping)):
        return body
    goal = cast("Mapping[str, Any]", run).get("goal")
    if not isinstance(goal, str):
        return body
    framed = fitted_frame(goal, author_name(body.get("member")), GOAL_LIMIT)
    return {**body, "run": {**cast("Mapping[str, Any]", run), "goal": framed}}


def fitted_frame(text: str, author: str, ceiling: int) -> str:
    """``frame()`` of as much of ``text`` as lets the whole frame fit in ``ceiling`` characters, the author's text cut
    and never the frame. The cut starts at the room the frame around it leaves, which holds a text the frame does not
    grow whole; one character of the author's makes at most ``GROWTH`` of the frame's, so each later step drops a
    ``GROWTH``-th of the excess, rounded up, and the cut stays near the longest that fits."""
    limit = ceiling - (len(frame("x", author, None, 1)) - 1)
    framed = frame(text, author, None, limit)
    while len(framed) > ceiling:
        limit -= -(-(len(framed) - ceiling) // GROWTH)
        framed = frame(text, author, None, limit)
    return framed


@dataclass(frozen=True, slots=True)
class ToolAnswer:
    """A tool's answer before it is checked against the tool's output schema; its structured content leaves framed
    (``framed_for_agents``)."""

    body: Mapping[str, Any]
    text: str
    meta: Mapping[str, Any] = field(default_factory=dict[str, Any])

    def result(self) -> types.CallToolResult:
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=self.text)],
            structured_content=framed_for_agents(self.body),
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


def reason_in_detail(conflict: Mapping[str, Any], detail: str) -> bool:
    """Whether coordination's detail framed this conflict's reason: the frame it writes for the conflict's own reason
    and author (a parked claim's line has none, and a detail cut short may have lost one)."""
    reason = conflict.get("reason")
    if not isinstance(reason, Mapping):
        return False
    authored = cast("Mapping[str, Any]", reason)
    author = cast("Mapping[str, Any]", authored.get("author") or {}).get("display_name")
    holder = cast("Mapping[str, Any]", conflict.get("holder") or {})
    name_of = author or cast("Mapping[str, Any]", holder.get("member") or {}).get("display_name") or ""
    # The detail is one of baton's lines, so the frame is looked for as it reads there: without its newlines.
    return baton_line(frame(str(authored.get("text") or ""), str(name_of), None, DETAIL_REASON_LIMIT)) in detail


def person_next(problem: Mapping[str, Any]) -> list[str]:
    """What the person does next when only they may make the change: the console page and the command a
    ``person-required`` (or ``session-not-eligible``) problem names in ``how``, or the confirmation page a
    ``person-confirmation-required`` problem names, so the model tells the person instead of trying again."""
    lines: list[str] = []
    how = problem.get("how")
    if isinstance(how, Mapping):
        named = cast("Mapping[str, Any]", how)
        command = named.get("command")
        console = whole_name(named.get("console_path")) or "the page the structured answer names (how.console_path)"
        if command:
            whole = whole_name(command)
            console += (
                f", or with the command {whole}"
                if whole
                else ", or with the command in the structured answer (how.command)"
            )
        lines.append(f"Your person does it in the baton console at {console}; nothing changed.")
    confirmation = problem.get("confirmation")
    if isinstance(confirmation, Mapping):
        pending = cast("Mapping[str, Any]", confirmation)
        page = (
            whole_name(pending.get("console_path"))
            or "the page the structured answer names (confirmation.console_path)"
        )
        lines.append(
            f"Your person approves this exact request in the baton console at {page}"
            f" until {name(pending.get('expires_at'), 40)}; nothing changed, so do not send it again until they do."
        )
    return lines


def reserved(held: Mapping[str, Any]) -> bool:
    """Whether the claim is parked for its member's next session after an accepted handoff (``lease_class``
    parked): no session holds it, and the handoff it came from already happened."""
    return held.get("lease_class") == PARKED


def carried(held: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """``Conflict.carried_by`` of a claim a pending handoff carries: it waits for that handoff's receiver."""
    found = held.get("carried_by")
    return cast("Mapping[str, Any]", found) if isinstance(found, Mapping) else None


def conflict_line(held: Mapping[str, Any]) -> str:
    """One conflict as baton names it, without its reason: the parts, the mode, the claim, who holds it, the handoff
    that carries it and its receiver, or whose next session it is parked for, and the lease. A parked claim reads in
    the glossary's word with its project and no pronoun, which baton does not know: "parked for Ben Okafor's next
    session in Payments, until …" (D413); a carried one "waits in handoff hof_… to Ben Okafor until …"."""
    patterns = ", ".join(str(pattern) for pattern in cast("list[Any]", held.get("patterns") or []))
    handoff = carried(held)
    if handoff is not None:
        receiver = handoff.get("receiver")
        to = f" to {name(receiver, 80)}" if receiver else ""
        holder = f"waits in handoff {name(handoff.get('handoff'), 40)}{to}"
    elif reserved(held):
        member = cast("Mapping[str, Any]", held.get("holder") or {}).get("member")
        project = cast("Mapping[str, Any]", held.get("parked_project") or {}).get("name")
        where = f" in {name(project, 80)}" if project else ""
        holder = f"parked for {member_name(member)}'s next session{where},"
    else:
        holder = f"held by {holder_name(held.get('holder'))}"
    return (
        f"- {name(patterns or '-', 60)}: {name(held.get('mode'), 20)} claim {name(held.get('claim'), 40)} "
        f"{holder} {until(held.get('lease_end'))}"
    )


def ways_on(conflicts: list[Mapping[str, Any]]) -> str:
    """The closing line: a handoff is suggested only for a claim a session holds, never for a parked one or one a
    pending handoff already carries."""
    parked = sum(1 for held in conflicts if reserved(held) or carried(held) is not None)
    if parked == len(conflicts):
        return WAYS_ON_RESERVED
    return WAYS_ON_BESIDE_RESERVED if parked else WAYS_ON


def rest_line(rest: int) -> str:
    """The count of the conflicting claims the text does not name (R6.2)."""
    return f"- and {rest} more conflicting claims in the structured answer"


def tail_of(every: list[Mapping[str, Any]], named: int) -> list[str]:
    """What closes a conflict text that names ``named`` of ``every`` conflict: the count of the rest, then the ways on,
    which count every conflict (a held one past the named can still be handed over)."""
    rest = len(every) - named
    return ([rest_line(rest)] if rest else []) + [ways_on(every)]


def cost(lines: list[str]) -> int:
    """The characters ``lines`` take after a line already written, each after its newline."""
    return sum(len(line) + 1 for line in lines)


def framed_reason(reason: object, room: int) -> str:
    """``; reason`` and the reason framed with its author in at most ``room`` characters, or nothing when less than
    ``MIN_REASON`` of the text would fit.

    ``frame()`` cuts the text first and then escapes each ``[baton`` and starts each later line with its quote mark,
    so the framed text can be longer than its cut: the cut shrinks by what the frame overshoots until it fits.
    """
    overhead = len(REASON) + len(quoted(reason, 1)) - 1  # the prefix and the frame around one character of text
    limit = min(room - overhead, 160)
    while limit >= MIN_REASON:
        text = REASON + quoted(reason, limit)
        if len(text) <= room:
            return text
        limit -= len(text) - room
    return ""


def problem_text(problem: Mapping[str, Any]) -> str:
    """The text part of a refusal: what was refused and why, then what the problem names that a model acts on.

    A claim conflict's detail is coordination's own answer for agents (the holder, the lease, the reason framed with
    its author, the options); it comes first when the conflict lines still fit after it, and those lines add each
    claim's id, mode and lease, without the reasons the detail already framed: every reason reaches the model framed
    once. The holder and the lease always reach the model: a detail that would leave no room for the conflict lines
    is left out, and a reason the detail does not carry (it was left out, or coordination named fewer conflicts) goes
    on its line in what the budget leaves once the holder lines after it are kept.
    """
    conflict = problem.get("slug") == CLAIM_CONFLICT
    # A conflict text fits each of its lines below and counts the conflicts it leaves out, so it keeps no reserve.
    lines = Lines(CONFLICT_LIMIT, reserve=0) if conflict else Lines(1200)
    if problem.get("slug") == SESSION_REQUIRED:
        lines.add(START_A_SESSION)
    title = baton_line(str(problem.get("title") or "Refused"), 40 if conflict else 120)
    slug = name(problem.get("slug") or "error", 60)
    if not conflict:
        detail = baton_line(str(problem.get("detail") or ""), 400)
        lines.add(f"Refused ({slug}): {title}. {detail}".rstrip())
        return lines.extend(person_next(problem)).text()
    lines.add(f"Refused ({slug}): {title}.")
    every = cast("list[Mapping[str, Any]]", problem.get("conflicts") or [])
    if not every:
        return lines.text()
    conflicts = every[:NAMED_CONFLICTS]
    held_lines = [conflict_line(held) for held in conflicts]
    detail = baton_line(str(problem.get("detail") or "")).strip()
    # The detail goes first only when the conflict lines and the closing lines still fit after it, so it never
    # crowds out the holder and the lease; otherwise the conflict lines carry the reasons.
    fits = bool(detail) and len(detail) + cost(held_lines) + cost(tail_of(every, len(held_lines))) <= lines.room()
    if fits:
        lines.add(detail)
    # The closing lines are always kept: the conflict lines take what they leave, and a conflict line that does not
    # fit is counted with the rest. ``room()`` already counts the newline before the next line, which ``cost`` adds.
    kept = next(
        count
        for count in range(len(held_lines), -1, -1)
        if cost(held_lines[:count]) + cost(tail_of(every, count)) <= lines.room() + 1
    )
    tail = tail_of(every, kept)
    for index, (held, line) in enumerate(zip(conflicts[:kept], held_lines[:kept], strict=True)):
        reason = held.get("reason")
        framed = fits and index < DETAIL_CONFLICTS and reason_in_detail(held, detail)
        if reason and not framed:
            # A reason the detail does not carry takes what is left once the lines after it are kept.
            later = cost(held_lines[index + 1 : kept]) + cost(tail)
            line += framed_reason(reason, lines.room() - later - len(line))
        lines.add(line)
    return lines.extend(tail).text()


def refusal(problem: Mapping[str, Any], meta: Mapping[str, Any] | None = None) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=problem_text(problem))],
        structured_content={"problem": framed_for_agents(problem)},
        is_error=True,
        _meta=dict(meta) if meta else None,
    )
