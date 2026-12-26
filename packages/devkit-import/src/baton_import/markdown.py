"""devkit's record files read the way devkit reads them: front matter, the record's own changelog, fenced code.

A devkit record (work item, plan, lesson, handoff note) is Markdown with a front matter block between two ``---``
lines, a body, and the record's changelog: the last ``## Changelog`` heading outside fenced code, followed by
nothing but ``- `` entries. These readers follow devkit's (``work.split_frontmatter``, ``work.read_frontmatter``,
``work.split_changelog``, ``plans._unquote``) line for line, so a body that quotes a changelog heading inside a
code block, a byte order mark, Windows line ends and a reason written over several lines read the same here.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

CHANGELOG = "## Changelog"
_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
_HEADING = re.compile(r"^ {0,3}#{1,6}(\s|$)")
_KEY = re.compile(r"^([A-Za-z_][\w.-]*)[ \t]*:(.*)$")


@dataclass(frozen=True, slots=True)
class Record:
    """One record file: its front matter values, the front matter lines devkit does not know, body and entries."""

    meta: dict[str, str | list[str]]
    extra: tuple[str, ...]
    body: str
    changelog: tuple[str, ...]
    has_front_matter: bool = field(default=True)

    def text(self, key: str) -> str:
        value = self.meta.get(key, "")
        return ", ".join(value) if isinstance(value, list) else value

    def items(self, key: str) -> list[str]:
        value = self.meta.get(key, [])
        return list(value) if isinstance(value, list) else [v for v in (value,) if v]


def split_front_matter(text: str) -> tuple[str | None, str]:
    """``(front matter or None, the rest)``; a byte order mark and Windows line ends are read past."""
    text = text.removeprefix("\ufeff")
    text = text.replace("\r\n", "\n")
    if text.startswith("---\n"):
        end = text.find("\n---\n", 3)
        if end != -1:
            return text[4:end], text[end + 5 :]
    return None, text


def read_front_matter(front: str, lists: Iterable[str]) -> tuple[dict[str, str | list[str]], tuple[str, ...]]:
    """Each ``key: value`` line; the ``lists`` keys written ``[a, b]`` as lists. Lines that are not ``key: value``
    are kept in ``extra`` as they are."""
    list_keys = frozenset(lists)
    meta: dict[str, str | list[str]] = {}
    extra: list[str] = []
    for line in front.splitlines():
        match = _KEY.match(line)
        if not match:
            extra.append(line)
            continue
        key, value = match.group(1), match.group(2).strip()
        if key in list_keys and value.startswith("[") and value.endswith("]"):
            meta[key] = [part.strip() for part in value[1:-1].split(",") if part.strip()]
        else:
            meta[key] = unquote(value)
    return meta, tuple(extra)


def unquote(value: str) -> str:
    """A YAML double- or single-quoted scalar read back to its text (devkit quotes a plan title that YAML would
    not read bare); any other value as it is."""
    if len(value) >= 2 and value[0] == value[-1] == '"':
        try:
            decoded = json.loads(value)
        except ValueError:
            return value
        return decoded if isinstance(decoded, str) else value
    if len(value) >= 2 and value[0] == value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return value


def _closes(line: str, mark: str) -> bool:
    match = _FENCE.match(line)
    return (
        bool(match) and match.group(1)[0] == mark[0] and len(match.group(1)) >= len(mark) and not match.group(2).strip()
    )


def fenced_lines(lines: list[str]) -> set[int]:
    """Indexes of the lines inside fenced code blocks, fences included; a fence that never closes hides nothing."""
    inside: set[int] = set()
    index = 0
    while index < len(lines):
        match = _FENCE.match(lines[index])
        if match and not (match.group(1)[0] == "`" and "`" in match.group(2)):
            end = next((j for j in range(index + 1, len(lines)) if _closes(lines[j], match.group(1))), None)
            if end is not None:
                inside.update(range(index, end + 1))
                index = end + 1
                continue
        index += 1
    return inside


def split_changelog(body: str) -> tuple[str, tuple[str, ...]]:
    """``(the body without the record's changelog, its entries)``. An entry's later lines are indented two spaces
    (or are any non-heading line), so a reason over several lines stays one entry. A ``## Changelog`` followed by
    anything but entries is body text."""
    lines = body.split("\n")
    fenced = fenced_lines(lines)
    head = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].rstrip() == CHANGELOG and i not in fenced), None)
    if head is None:
        return body, ()
    entries: list[str] = []
    for line in lines[head + 1 :]:
        if entries and line.startswith("  "):
            entries[-1] += "\n" + line[2:].rstrip()
        elif line.startswith("- "):
            entries.append(line[2:].strip())
        elif entries and line.strip() and not _HEADING.match(line):
            entries[-1] += "\n" + line.rstrip()
        elif line.strip():
            return body, ()
    return "\n".join(lines[:head]), tuple(entries)


def read_record(text: str, lists: Iterable[str] = ()) -> Record:
    front, rest = split_front_matter(text)
    meta, extra = read_front_matter(front, lists) if front is not None else ({}, ())
    body, changelog = split_changelog(rest)
    return Record(meta, extra, body.strip("\n"), changelog, has_front_matter=front is not None)


def first_heading(body: str) -> str | None:
    """The text of the first ``# `` heading outside fenced code, or None."""
    lines = body.split("\n")
    fenced = fenced_lines(lines)
    return next((line[2:].strip() for i, line in enumerate(lines) if line.startswith("# ") and i not in fenced), None)


def without_first_heading(body: str) -> str:
    return re.sub(r"^# .+\n?", "", body.strip(), count=1).strip()


_GENERATED = re.compile(r"<!-- dev:(auto|tasks):start -->.*?<!-- dev:\1:end -->\n?", re.S)


def sections(body: str) -> dict[str, str]:
    """A note's ``## `` sections (outside fenced code), title -> text, in order, without the blocks devkit
    generates (``dev:auto`` and ``dev:tasks``), which baton computes from its own data."""
    body = _GENERATED.sub("", body)
    lines = body.split("\n")
    fenced = fenced_lines(lines)
    out: dict[str, list[str]] = {}
    current: str | None = None
    for index, line in enumerate(lines):
        if line.startswith("## ") and index not in fenced:
            current = line[3:].strip()
            out.setdefault(current, [])
            continue
        if current is not None:
            out[current].append(line)
    return {name: "\n".join(text).strip() for name, text in out.items()}
