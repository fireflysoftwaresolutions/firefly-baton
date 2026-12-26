"""The text part of every MCP answer, built from fixed templates (contracts/mcp.md "Answers", ADR 0026).

A model reads the text part; a host shows the structured content. The text is baton's own sentences with values in
fixed slots: every name, title, label, branch, path, key or option label through ``sanitize_inline()``, every free
text a person or agent wrote through ``frame()`` (or the ``framed`` form an ``AuthoredText`` already carries, which
``frame()`` made), never concatenated as it was written (C-AI-03). Baton's own lines that may carry a value baton
did not write (a problem's detail) lose the code points ``frame()`` removes and every newline.

``Lines`` keeps a tool's budget (``x-baton.budget.text_chars``, ADR 0038): lines are added in order of importance,
and the first one that does not fit ends the text with a count of what was left out.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any, cast

from baton_server.shared.kernel.text import ELLIPSIS, frame, is_removed, sanitize_inline

ANSWER_LIMIT = 6000
"""The longest text part of any tool (contracts/mcp.md): about 1,500 tokens."""
CONFLICT_LIMIT = 600
"""The conflict part of an answer (R6.2)."""
BRIEFING_LIMIT = 2000
"""The briefing (R29.4)."""
QUOTE_LIMIT = 300
"""A quoted text inside a list line, such as a reason or a status block."""
NAME_SLOT = 80
"""The longest value ``sanitize_inline()`` keeps in one slot."""
RESERVE = 40
"""Room kept at the end of a text part for the count of the lines left out."""


def name(value: object, limit: int = 80) -> str:
    """A short value for one slot: a name, title, label, branch, path, key or option label."""
    return sanitize_inline(str(value), limit) if value is not None else "-"


def long_name(value: object, limit: int = QUOTE_LIMIT) -> str:
    """A value longer than one name slot (a summary baton wrote around names and titles): sanitized word by word in
    pieces of at most one slot, so every piece loses what ``sanitize_inline()`` removes, then cut at ``limit``."""
    if value is None:
        return "-"
    pieces: list[str] = []
    piece = ""
    for word in str(value).split():
        if piece and len(piece) + 1 + len(word) > NAME_SLOT:
            pieces.append(piece)
            piece = word
        else:
            piece = f"{piece} {word}" if piece else word
    if piece:
        pieces.append(piece)
    kept = " ".join(sanitize_inline(part, NAME_SLOT) for part in pieces)
    return kept if len(kept) <= limit else kept[: limit - 1] + ELLIPSIS


def whole_name(value: object, limit: int = QUOTE_LIMIT) -> str | None:
    """A value that is only right whole, such as a command to run or a page to open: ``long_name()`` without its cut,
    or ``None`` when it is longer than ``limit``, so the caller names where the structured answer has it instead."""
    kept = long_name(value, ANSWER_LIMIT)
    return kept if len(kept) <= limit else None


def baton_line(text: str, limit: int = ANSWER_LIMIT) -> str:
    """One of baton's own lines that may hold a value baton did not write: removed code points and newlines go."""
    kept = "".join(" " if character == "\n" else character for character in text if not is_removed(character))
    kept = unicodedata.normalize("NFC", kept)
    return kept if len(kept) <= limit else kept[: limit - 1] + ELLIPSIS


def author_name(author: object) -> str:
    if isinstance(author, Mapping):
        display = cast("Mapping[str, Any]", author).get("display_name")
        if isinstance(display, str) and display.strip():
            return display
    return "unknown"


def quoted(text: object, limit: int = QUOTE_LIMIT, *, author: object = None) -> str:
    """A free text a person or agent wrote, framed with its author.

    ``text`` is an ``AuthoredText`` (``text``, ``author``, ``framed``) or a plain string with its author given apart.
    An ``AuthoredText`` is framed again from its ``text`` at ``limit``: its ``framed`` form may be longer than the
    slot it goes into, and ``frame()`` is the only function that writes the frame.
    """
    if isinstance(text, Mapping):
        authored = cast("Mapping[str, Any]", text)
        return frame(str(authored.get("text") or ""), author_name(authored.get("author")), None, limit)
    return frame(str(text or ""), author_name(author), None, limit)


class Lines:
    """The lines of one text part, within its budget. ``reserve`` keeps room for the count of the lines left out; a
    caller that fits every line itself and counts what it leaves out, as the conflict text does, passes 0."""

    def __init__(self, budget: int = ANSWER_LIMIT, *, reserve: int = RESERVE) -> None:
        self._budget = min(budget, ANSWER_LIMIT)
        self._reserve = reserve
        self._lines: list[str] = []
        self._used = 0
        self._left_out = 0

    @property
    def full(self) -> bool:
        return self._left_out > 0

    def room(self) -> int:
        """The characters the next line may still take."""
        if self._left_out:
            return 0
        return max(0, self._budget - self._reserve - self._used - (1 if self._lines else 0))

    def add(self, line: str) -> Lines:
        """Add one line; once one does not fit, every later line counts as left out."""
        cost = len(line) + (1 if self._lines else 0)
        if self._left_out or self._used + cost > self._budget - self._reserve:
            self._left_out += 1
            return self
        self._lines.append(line)
        self._used += cost
        return self

    def extend(self, lines: Iterable[str]) -> Lines:
        for line in lines:
            self.add(line)
        return self

    def text(self) -> str:
        lines = list(self._lines)
        if self._left_out:
            lines.append(f"({self._left_out} more lines in the structured answer)")
        return "\n".join(lines)


def member_name(member: object) -> str:
    if isinstance(member, Mapping):
        return name(cast("Mapping[str, Any]", member).get("display_name") or "someone")
    return "someone"


def assignee_name(assignee: object) -> str:
    """Who holds a role on a unit (``AssigneeRef``), the person first on every agent and lane (R46.5): "Ana Ruiz",
    "Ana Ruiz's agent Claude", "team Research"; "nobody" when the role is empty."""
    if not isinstance(assignee, Mapping):
        return "nobody"
    ref = cast("Mapping[str, Any]", assignee)
    kind = ref.get("kind")
    if kind == "team":
        return f"team {name(cast('Mapping[str, Any]', ref.get('team') or {}).get('name') or 'unnamed')}"
    person = member_name(ref.get("member"))
    if kind == "agent":
        agent = cast("Mapping[str, Any]", ref.get("agent") or {})
        return f"{person}'s agent {name(agent.get('label') or agent.get('host_kind') or 'agent', 60)}"
    if kind == "lane":
        lane = cast("Mapping[str, Any]", ref.get("lane") or {})
        return f"{person}'s lane {name(lane.get('label') or '-', 60)}"
    return person


def holder_name(holder: object) -> str:
    """Who holds a claim, as the ``HolderSummary`` names them."""
    if not isinstance(holder, Mapping):
        return "someone"
    summary = cast("Mapping[str, Any]", holder)
    if summary.get("your_other_session"):
        return "your other session"
    return member_name(summary.get("member"))


def moment(seconds: Mapping[str, Any]) -> str:
    """A ``Seconds`` value as "2026-12-23T09:30:00Z (in 8 min)": the server's time and the minutes left."""
    remaining = int(seconds.get("seconds_remaining") or 0)
    minutes = max(1, round(remaining / 60)) if remaining else 0
    return f"{name(seconds.get('at'), 40)} (in {minutes} min)"


def until(seconds: object) -> str:
    """A ``Seconds`` value as "until 14:05:00Z (in 8 min)"."""
    if not isinstance(seconds, Mapping):
        return "with no lease end"
    return f"until {moment(cast('Mapping[str, Any]', seconds))}"


def handoff_claims(claims: Iterable[Mapping[str, Any]]) -> tuple[int, str]:
    """A handoff's claims as its texts count them: how many it still carries, and the words for them, with those a
    revocation released before an answer counted apart, as the console's Inbox row does (D356): ``2 claims``, or
    ``0 claims, 7 released``."""
    states = [claim.get("state") for claim in claims]
    released = states.count("released")
    carried = len(states) - released
    return carried, f"{carried} claims, {released} released" if released else f"{carried} claims"


def expires(seconds: object) -> str:
    """When something ends on its own, as "expires at 14:05:00Z (in 8 min)"."""
    if not isinstance(seconds, Mapping):
        return "with no expiry"
    return f"expires at {moment(cast('Mapping[str, Any]', seconds))}"


def source_label(claim: object) -> str:
    """ " in Market research drive": the source a claim's resource belongs to (``Claim.source``), or nothing for a
    claim no source holds (a named, item or activity claim, a document no source of the project binds)."""
    if not isinstance(claim, Mapping):
        return ""
    source = cast("Mapping[str, Any]", claim).get("source")
    if not isinstance(source, Mapping):
        return ""
    named = cast("Mapping[str, Any]", source).get("name")
    return f" in {name(named)}" if named else ""


def resource_label(claim: object, limit: int = 200) -> str:
    """What a claim covers, as people name it: a section of a document; a dataset with its kind first, its namespace
    and name ("Dataset: warehouse.sales.orders") and its partition; a named resource with its kind first ("Question:
    eu-fees-de"); an item; or a source's patterns; the claim's ``resource_key`` when its resource is not given."""
    if not isinstance(claim, Mapping):
        return "-"
    held = cast("Mapping[str, Any]", claim)
    resource = held.get("resource")
    if not isinstance(resource, Mapping):
        return name(held.get("resource_key"), limit)
    ref = cast("Mapping[str, Any]", resource)
    kind = ref.get("kind")
    if kind in ("doc", "doc_part"):
        document = name(ref.get("document") or ref.get("uri"), limit // 2)
        part = cast("Mapping[str, Any]", ref.get("part") or {})
        label = part.get("label") or part.get("path") or part.get("sheet") or part.get("id")
        return f"{name(label, limit // 2)} of {document}" if kind == "doc_part" and label else document
    if kind == "dataset":
        dataset = cast("Mapping[str, Any]", ref.get("dataset") or {})
        partition = dataset.get("partition")
        whole = f"{dataset.get('namespace') or ''}.{dataset.get('name') or ''}".strip(".")
        named = f"Dataset: {name(whole, limit // 2)}"
        return f"{named} ({name(partition, limit // 2)})" if partition else named
    if kind == "named":
        # A named resource with only a key reads its kind in words first, as the console shows it: "Question: …".
        key = str(ref.get("named") or "")
        named_kind, _, rest = key.partition(":")
        return f"{name(named_kind.capitalize(), 40)}: {name(rest, limit)}" if rest else name(key, limit)
    if kind in ("item", "activity"):
        return name(ref.get(kind), limit)
    patterns = cast("list[Any]", ref.get("patterns") or [])
    if patterns:
        covered = name(", ".join(str(pattern) for pattern in patterns), limit)
        branches = ref.get("branches")
        return covered if branches in (None, "**") else f"{covered} on {name(branches, 60)}"
    return name(held.get("resource_key"), limit)
