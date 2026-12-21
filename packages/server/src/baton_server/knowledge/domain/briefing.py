"""The briefing's text form (R29.4, C-SN-01): what an agent reads at session start, at most 2,000 characters.

Every value a person or agent wrote reaches the text only through ``sanitize_inline`` (names, titles, branches,
paths in a template slot) or ``frame`` (longer authored text, quoted with its author). The lists keep the order of
R29.4, show at most five entries each and count the rest. baton's own words never ask the agent to run anything.
"""

from __future__ import annotations

from collections.abc import Sequence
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


def _line(entry: Entry, framed_limit: int) -> str:
    template, values, authored = entry
    line = "- " + template.format(*(sanitize_inline(value) for value in values))
    if authored is not None:
        text, author, role = authored
        line += " " + frame(text, author, role, framed_limit)
    return line


def _render(sections: Sequence[BriefingSection], header: str, framed: int, shown: int) -> list[str]:
    lines = [sanitize_inline(header, 80)]
    for section in sections:
        lines.append(f"{section.title}:")
        visible = section.entries[:shown]
        hidden = section.more + len(section.entries) - len(visible)
        lines.extend(_line(entry, framed) for entry in visible)
        if hidden:
            lines.append(f"  and {hidden} more")
    return lines


def compose_text(sections: Sequence[BriefingSection], *, header: str) -> str:
    """The sections that have entries, in their order, within ``BRIEFING_LIMIT``.

    To fit, framed texts shrink first (down to 40 characters), then each list shows fewer entries (down to one),
    then whole lines are dropped from the end. A line is never cut, so no frame loses its closing mark.
    """
    shown_sections = [section for section in sections if section.entries]
    framed, shown = BRIEFING_LIMIT, SHOWN
    while True:
        lines = _render(shown_sections, header, framed, shown)
        if len("\n".join(lines)) <= BRIEFING_LIMIT:
            return "\n".join(lines)
        if framed > _FRAMED_MINIMUM:
            framed = max(_FRAMED_MINIMUM, framed // 2)
        elif shown > 1:
            shown -= 1
        else:
            break
    while lines and len("\n".join([*lines, "…"])) > BRIEFING_LIMIT:
        lines.pop()
    return "\n".join([*lines, "…"])
