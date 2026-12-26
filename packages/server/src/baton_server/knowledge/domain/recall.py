"""Recall (R29.3): which lessons a session's files, commands, errors, kind of work or stack bring back.

File anchors are claim-language patterns tested with ``covers`` against the path's key; command anchors match
their words in order inside a command's words; error anchors are casefolded substrings of an error text, reported
by their index so no error text reaches the journal; kinds of work and stack match whole, casefolded. A lesson is
shown to a session at most once an hour (``RECALL_WINDOW``) and at most three per hook answer.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from pyfly.domain import ValueObject

from baton_protocol.paths import InvalidPathError, parse_pattern, path_key, validate_wire_path
from baton_server.knowledge.domain.lessons import Lesson, Severity

RECALL_WINDOW: Final = dt.timedelta(hours=1)
PER_ANSWER: Final = 3
_SEVERITY_RANK: Final = {Severity.CRITICAL: 0, Severity.HIGH: 1, Severity.MEDIUM: 2, Severity.LOW: 3}


@dataclass(frozen=True, slots=True)
class RecallQuery(ValueObject):
    paths: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    kind_of_work: str | None = None
    stack: tuple[str, ...] = ()
    case_sensitive: bool = False


@dataclass(frozen=True, slots=True)
class RecallMatch:
    lesson: Lesson
    anchor_kind: str
    anchor: str


def _keys(paths: Iterable[str], case_sensitive: bool) -> list[tuple[str, ...]]:
    keys: list[tuple[str, ...]] = []
    for path in paths:
        try:
            keys.append(path_key(validate_wire_path(path), case_sensitive=case_sensitive))
        except InvalidPathError:
            continue
    return keys


def _contains_words(command: str, anchor: str) -> bool:
    words, wanted = command.split(), anchor.split()
    return bool(wanted) and any(words[i : i + len(wanted)] == wanted for i in range(len(words) - len(wanted) + 1))


def match_lesson(lesson: Lesson, query: RecallQuery) -> RecallMatch | None:
    """The first anchor of an active lesson that the query matches, in the order files, commands, errors,
    kind of work, stack."""
    if not lesson.active:
        return None
    anchors = lesson.anchors
    if anchors.files and query.paths:
        keys = _keys(query.paths, query.case_sensitive)
        for pattern in anchors.files:
            parsed = parse_pattern(pattern, case_sensitive=query.case_sensitive)
            if any(parsed.covers_path(key) for key in keys):
                return RecallMatch(lesson, "file", pattern)
    for anchor in anchors.commands:
        if any(_contains_words(command, anchor) for command in query.commands):
            return RecallMatch(lesson, "command", anchor)
    for index, anchor in enumerate(anchors.errors):
        folded = anchor.casefold()
        if any(folded in error.casefold() for error in query.errors):
            return RecallMatch(lesson, "error", str(index))
    if query.kind_of_work is not None:
        wanted = query.kind_of_work.casefold()
        for anchor in anchors.activities:
            if anchor.casefold() == wanted:
                return RecallMatch(lesson, "activity", anchor)
    stack = {entry.casefold() for entry in query.stack}
    for anchor in anchors.stack:
        if anchor.casefold() in stack:
            return RecallMatch(lesson, "stack", anchor)
    return None


def rank(matches: Sequence[RecallMatch]) -> list[RecallMatch]:
    """Most severe first, then the most repeated, then the most recently seen, then by id, so equal matches come back
    in one order on every replica whatever order they were read in (R50.2)."""
    return sorted(
        matches,
        key=lambda m: (
            _SEVERITY_RANK[m.lesson.severity],
            -m.lesson.occurrences,
            -m.lesson.last_seen.toordinal(),
            m.lesson.id,
        ),
    )
