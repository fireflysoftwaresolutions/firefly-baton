"""The briefing's text form (R29.4, C-SN-01): what an agent reads at session start, at most 2,000 characters.

Every value a person or agent wrote reaches the text only through ``sanitize_inline`` (names, titles, branches,
paths in a template slot) or ``frame`` (longer authored text, quoted with its author). The lists keep the order of
R29.4, show at most five entries each and count the rest. baton's own words never ask the agent to run anything.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from baton_server.shared.kernel.text import frame, sanitize_inline

BRIEFING_LIMIT: Final = 2_000
SHOWN: Final = 5
_FRAMED_MINIMUM: Final = 40

# An entry: a fixed template with ``{}`` slots, the values for those slots, and an optional authored text with its
# author and role, framed after the line.
type Entry = tuple[str, tuple[str, ...], tuple[str, str, str | None] | None]


@dataclass(frozen=True, slots=True)
class BriefingSection:
    title: str
    entries: Sequence[Entry]
    more: int
    """Entries beyond the ones given (the list's total minus what is shown)."""
    fold: int | None = None
    """Its place in the order whole sections fold to their title and count when the text is too long (0 first);
    None: it never folds (pending handoffs, claims by others overlapping the session's place)."""

    @property
    def count(self) -> int:
        return len(self.entries) + self.more


@dataclass(frozen=True, slots=True)
class AdoptedClaims:
    """The claims parked for the session's member that its start adopted (R35.14), which the first line names: the
    first ones' resource keys, how many the start adopted, and how many are still being adopted after it."""

    keys: Sequence[str]
    total: int
    pending: int = 0


@dataclass(frozen=True, slots=True)
class ComposedText:
    text: str
    shown: Mapping[str, int]
    """How many entries the text shows of each section, by title: a lesson the text does not show is not recalled."""


def _line(entry: Entry, framed_limit: int) -> str:
    template, values, authored = entry
    line = "- " + template.format(*(sanitize_inline(value) for value in values))
    if authored is not None:
        text, author, role = authored
        line += " " + frame(text, author, role, framed_limit)
    return line


def _claims(count: int) -> str:
    return f"{count} claim" if count == 1 else f"{count} claims"


def first_line(header: str, adopted: AdoptedClaims | None = None) -> str:
    """The header and, when the session's start adopted claims parked for its member, those claims by key, the
    count of the rest and how many are still being adopted (R35.14): a fixed line, never cut."""
    line = sanitize_inline(header, 80)
    if adopted is None or (adopted.total == 0 and adopted.pending == 0):
        return line
    line += f"; this session adopted {_claims(adopted.total)} parked for you"
    if adopted.keys:
        line += ": " + ", ".join(sanitize_inline(key) for key in adopted.keys)
    if rest := adopted.total - len(adopted.keys):
        line += f" and {rest} more"
    if adopted.pending:
        line += f"; {adopted.pending} more are being adopted"
    return line


def _render(
    sections: Sequence[BriefingSection], header: str, framed: int, visible: Sequence[int], folded: Collection[int]
) -> list[str]:
    """The text's lines: the first line and each section's title are fixed lines; a folded section is its title
    and count alone."""
    lines = [header]
    for index, section in enumerate(sections):
        if index in folded:
            lines.append(f"{section.title}: {section.count}, not shown")
            continue
        lines.append(f"{section.title}:")
        shown = section.entries[: visible[index]]
        lines.extend(_line(entry, framed) for entry in shown)
        if hidden := section.count - len(shown):
            lines.append(f"  and {hidden} more")
    return lines


def compose(
    sections: Sequence[BriefingSection], *, header: str, reserve: int = 0, adopted: AdoptedClaims | None = None
) -> ComposedText:
    """The sections that have entries, in their order, after the first line (the header and the claims the start
    ``adopted``), within ``BRIEFING_LIMIT`` minus ``reserve``: the length of the fixed lines the caller adds (a hook
    answer's session handle and the line on what baton checks), which are never cut (contracts/hooks.md, "The
    briefing and how it is cut").

    While the text is over: framed texts shrink by halves down to 40 characters; then every list shows one entry
    fewer, down to one; then whole sections fold to their title and count in their ``fold`` order; then entries drop
    from the end of the sections. A fixed line never drops, and a line is never cut, so no frame loses its closing
    mark. The same sections give the same text.
    """
    present = [section for section in sections if section.entries]
    header = first_line(header, adopted)
    limit = BRIEFING_LIMIT - reserve
    framed = BRIEFING_LIMIT
    visible = [min(SHOWN, len(section.entries)) for section in present]
    folding = sorted((i for i, s in enumerate(present) if s.fold is not None), key=lambda i: (present[i].fold, i))
    folded: list[int] = []

    def fits() -> bool:
        return len("\n".join(_render(present, header, framed, visible, folded))) <= limit

    while not fits():
        if framed > _FRAMED_MINIMUM:
            framed = max(_FRAMED_MINIMUM, framed // 2)
        elif any(count > 1 for count in visible):
            visible = [max(1, count - 1) for count in visible]
        elif len(folded) < len(folding):
            folded.append(folding[len(folded)])
        else:
            last = [i for i, count in enumerate(visible) if count > 0 and i not in folded]
            if not last:
                break
            visible[last[-1]] -= 1
    text = "\n".join(_render(present, header, framed, visible, folded))
    shown = {section.title: 0 if i in folded else visible[i] for i, section in enumerate(present)}
    return ComposedText(text, shown)


def compose_text(
    sections: Sequence[BriefingSection], *, header: str, reserve: int = 0, adopted: AdoptedClaims | None = None
) -> str:
    """:func:`compose`'s text alone."""
    return compose(sections, header=header, reserve=reserve, adopted=adopted).text
