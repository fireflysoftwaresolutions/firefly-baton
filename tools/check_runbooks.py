"""Check that every failure of the catalog has a complete runbook (R52.10, ADR 0037).

The catalog is the table under "Failure catalog" in ``docs/architecture/overview.md``: its first column names each
failure. A runbook is a page in ``docs/operations/runbooks/`` whose ``#`` title is that name, with the sections
``## Detection``, ``## Impact``, ``## Steps`` and ``## Verification`` in that order, none of them empty. The folder's
``README.md`` is the index and links every runbook.

It fails when a catalog entry has no runbook, a runbook names no catalog entry, two runbooks name the same one, a
section is missing, empty or out of order, or the index leaves a runbook out. Names are compared without
backticks, case or repeated spaces.

It also reads each runbook's shell command blocks (```bash, ```sh, ```shell, ```zsh), since an operator runs each
step's block on its own, often in a new shell after a lost session:

- each block sets every variable it uses before it uses it (``name=…``, ``export name=…``, ``for name in``), so a
  lost shell loses nothing;
- a variable two or more blocks set is read anew in one block only, which writes it to a file as ``name=value``
  (``printf 'since=%s\\n' "$since" > restore-record.txt``); every other block reads it from that file. The restore
  runbook's ``since`` is the case: read again from the restored database after the restore's writes, it has moved;
- each file a block writes with ``>`` or ``>>`` (``/dev/…`` aside) is written after ``umask 077`` in the same
  group, ``(umask 077; … > revocations.jsonl)``, so only the operator can read the lists and the record a restore
  leaves on the server host.

A use is ``$name`` or ``${name}`` outside single quotes, a comment, an escape and a quoted heredoc (``<<'SQL'``),
whose body the shell does not expand; an unquoted heredoc's body is read for uses. A placeholder such as
``<key>`` or ``<the person's id>`` is one word, never a redirect or a quote.

Usage: uv run python tools/check_runbooks.py [--catalog docs/architecture/overview.md]
                                             [--runbooks docs/operations/runbooks]

Exit codes: 0 every entry has a complete runbook, 1 something is missing (each problem is printed).
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "docs/architecture/overview.md"
RUNBOOKS = ROOT / "docs/operations/runbooks"
INDEX = "README.md"
CATALOG_HEADING = "## Failure catalog"
SECTIONS = ("Detection", "Impact", "Steps", "Verification")
SHELLS = frozenset({"bash", "sh", "shell", "zsh"})
NAME = r"[A-Za-z_][A-Za-z0-9_]*"
FENCE = re.compile(r"^\s*(`{3,}|~{3,})\s*([\w+-]*)")
HEREDOC = re.compile(rf"<<-?\s*(['\"]?)({NAME})\1")
USE = re.compile(rf"\{{?({NAME})")
ASSIGNMENT = re.compile(rf"(?:export\s+)?({NAME})=|for\s+({NAME})\s+in\b")
REDIRECT = re.compile(r">>?\s*['\"]?([^\s;&|()<>'\"]+)")
WRITE = re.compile(r">>?\|?\s*['\"]?([^\s;&|()<>'\"]+)")
UMASK = re.compile(r"umask\s+0*77(?![0-9])")
PLACEHOLDER = re.compile(r"<(?![<\s(])[^<>\n]*>")


def normalized(name: str) -> str:
    return " ".join(name.replace("`", "").split()).casefold()


def catalog_entries(overview: str) -> list[str]:
    """The first cell of every body row of the first table under the catalog heading, in order."""
    lines = overview.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == CATALOG_HEADING)
    except StopIteration:
        return []
    rows: list[str] = []
    in_table = False
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        if not line.startswith("|"):
            if in_table:
                break
            continue
        in_table = True
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        rows.append(cells[0])
    # The header row and the separator row come first.
    body = rows[2:] if len(rows) >= 2 and set(rows[1]) <= set("-: ") else rows[1:]
    return [row for row in body if row]


@dataclass(frozen=True)
class Runbook:
    title: str | None
    sections: tuple[tuple[str, str], ...]
    """Each ``##`` section in order: its heading and its text."""


def parse_runbook(text: str) -> Runbook:
    title: str | None = None
    sections: list[tuple[str, list[str]]] = []
    fenced = False
    for line in text.splitlines():
        if line.startswith("```"):
            fenced = not fenced
        if not fenced and line.startswith("# ") and title is None:
            title = line[2:].strip()
        elif not fenced and line.startswith("## "):
            sections.append((line[3:].strip(), []))
        elif sections:
            sections[-1][1].append(line)
    return Runbook(title, tuple((heading, "\n".join(body).strip()) for heading, body in sections))


def problems_of(name: str, runbook: Runbook) -> list[str]:
    found = [heading for heading, _ in runbook.sections if heading in SECTIONS]
    problems = [f"{name}: no ## {section} section" for section in SECTIONS if section not in found]
    if not problems and tuple(found) != SECTIONS:
        problems.append(f"{name}: the sections are not in the order {', '.join(SECTIONS)}")
    problems += [
        f"{name}: the ## {heading} section is empty"
        for heading, body in runbook.sections
        if heading in SECTIONS and not body
    ]
    return problems


@dataclass
class Block:
    """One shell command block of a runbook: where it starts, and the variables its code uses, sets and keeps."""

    line: int
    """The line of its opening fence, counted from 1."""
    uses: list[tuple[int, str]] = field(default_factory=list[tuple[int, str]])
    """Each use as ``(position, name)``."""
    assignments: list[tuple[int, str, str | None]] = field(default_factory=list[tuple[int, str, str | None]])
    """Each assignment as ``(position, name, value)``; a ``for`` loop's value is None."""
    kept: dict[str, set[str]] = field(default_factory=dict[str, set[str]])
    """The files each variable is written to as ``name=value``."""
    unmasked: list[str] = field(default_factory=list[str])
    """The files it writes with no ``umask 077`` before, in the same group."""


def word_end(text: str, start: int) -> int:
    """Where the shell word at ``start`` ends: its quotes and ``$( … )`` are read whole."""
    index, depth, quote = start, 0, None
    while index < len(text):
        character = text[index]
        if quote is not None:
            if character == quote:
                quote = None
            elif character == "\\" and quote == '"':
                index += 1
        elif character == "\\":
            index += 1
        elif character in "'\"":
            quote = character
        elif character == "(":
            depth += 1
        elif character == ")":
            if depth == 0:
                break
            depth -= 1
        elif depth == 0 and (character.isspace() or character in ";&|<>"):
            break
        index += 1
    return index


def scan(text: str, offset: int, block: Block, *, heredoc: bool) -> None:
    """The uses, assignments and writes of ``text`` into ``block``: shell code, or the body of an unquoted heredoc,
    where only ``$`` and ``\\`` mean anything. ``offset`` is where ``text`` starts in the block, so positions order its
    uses and assignments. Each ``( … )`` is a group of its own, with the umask it sets."""
    quote: str | None = None
    command = not heredoc
    index = 0
    groups, opened, umasked = [0], 0, set[int]()
    while index < len(text):
        character = text[index]
        if quote == "'":
            quote = None if character == "'" else quote
            index += 1
            continue
        if character == "\\":
            index += 2
            continue
        if character == "$" and (use := USE.match(text, index + 1)):
            block.uses.append((offset + index, use[1]))
            index, command = use.end(), False
            continue
        if heredoc or quote == '"':
            quote = None if character == '"' and not heredoc else quote
            index += 1
            continue
        if command and (assigned := ASSIGNMENT.match(text, index)):
            value = text[assigned.end() : word_end(text, assigned.end())] if assigned[1] else None
            block.assignments.append((offset + index, assigned[1] or assigned[2], value))
            index, command = assigned.end(), False
            continue
        if command and (umask := UMASK.match(text, index)):
            umasked.add(groups[-1])
            index, command = umask.end(), False
            continue
        if character == "<" and (placeholder := PLACEHOLDER.match(text, index)):
            index, command = placeholder.end(), False
            continue
        if character == ">" and (written := WRITE.match(text, index)):
            if not written[1].startswith("/dev/") and groups[-1] not in umasked:
                block.unmasked.append(written[1])
            index, command = written.end(), False
            continue
        if character == "(":
            opened += 1
            groups.append(opened)
        elif character == ")" and len(groups) > 1:
            groups.pop()
        if character in "'\"":
            quote = character
        elif character == "#" and (index == 0 or text[index - 1].isspace()):
            index = text.find("\n", index)
            if index < 0:
                return
            continue
        command = character in "\n;&|({" or (command and character.isspace())
        index += 1


def read_shell(line: int, body: Sequence[str]) -> Block:
    """A shell block's code: quoted heredoc bodies left out, unquoted ones read for their uses, and each line that
    writes ``name=%s`` or ``name=$name`` to a file keeping ``name`` in it."""
    block = Block(line)
    code: list[str] = []
    position = 0
    heredoc: tuple[str, bool] | None = None

    def flush() -> None:
        nonlocal position
        text = "".join(code)
        scan(text, position, block, heredoc=False)
        for logical in text.replace("\\\n", " ").splitlines():
            for target in REDIRECT.findall(logical):
                for name in re.findall(rf"\b({NAME})=(?:%s|\$\{{?\1\b)", logical):
                    block.kept.setdefault(name, set()).add(target)
        position += len(text)
        code.clear()

    for raw in body:
        if heredoc is not None:
            terminator, expanded = heredoc
            if raw.strip() == terminator:
                heredoc = None
            elif expanded:
                scan(raw + "\n", position, block, heredoc=True)
            position += len(raw) + 1
            continue
        code.append(raw + "\n")
        if opened := HEREDOC.search(raw):
            flush()
            heredoc = (opened[2], not opened[1])
    flush()
    return block


def shell_blocks(text: str) -> list[Block]:
    """Every shell command block of a page, indented ones in lists included, in order."""
    blocks: list[Block] = []
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        opening = FENCE.match(lines[index])
        index += 1
        if opening is None:
            continue
        fence, language, start = opening[1], opening[2], index
        while index < len(lines) and not (
            len(lines[index].strip()) >= len(fence) and set(lines[index].strip()) == {fence[0]}
        ):
            index += 1
        if language in SHELLS:
            blocks.append(read_shell(start, lines[start:index]))
        index += 1
    return blocks


def reads(value: str, files: set[str]) -> bool:
    return any(re.search(rf"(?<![\w./-]){re.escape(path)}(?![\w./-])", value) for path in files)


def shell_problems(name: str, text: str) -> list[str]:
    """Each block sets what it uses first; a value two blocks set is read anew once and kept in a file there."""
    blocks = shell_blocks(text)
    problems: list[str] = []
    for block in blocks:
        unset = dict.fromkeys(
            used
            for position, used in block.uses
            if not any(at < position and assigned == used for at, assigned, _ in block.assignments)
        )
        problems += [
            f"{name}: the command block at line {block.line} uses ${used} without setting it first: each block must "
            "work in a new shell"
            for used in unset
        ]
        problems += [
            f"{name}: the command block at line {block.line} writes {path} outside umask 077: write it in "
            "(umask 077; …), so only you can read it"
            for path in dict.fromkeys(block.unmasked)
        ]
    setters: dict[str, list[Block]] = {}
    for block in blocks:
        for assigned in dict.fromkeys(assigned for _, assigned, value in block.assignments if value is not None):
            setters.setdefault(assigned, []).append(block)
    for variable, setting in setters.items():
        if len(setting) < 2:
            continue
        files = {path for block in setting for path in block.kept.get(variable, ())}
        anew = [
            block
            for block in setting
            if any(
                assigned == variable and value.startswith(("$(", "`")) and not reads(value, files)
                for _, assigned, value in block.assignments
                if value is not None
            )
        ]
        writer = next((block for block in setting if block.kept.get(variable)), None)
        if writer is None and len(anew) > 1:
            problems.append(
                f"{name}: the command blocks at lines {', '.join(str(block.line) for block in anew)} each read "
                f"${variable} anew: read it in one, write it to a file there, and read that file in the others, so "
                "every step keeps the first value"
            )
        elif writer is not None:
            problems += [
                f"{name}: the command block at line {block.line} reads ${variable} anew: read it from "
                f"{', '.join(sorted(writer.kept[variable]))}, which the block at line {writer.line} writes"
                for block in anew
                if block is not writer
            ]
    return problems


def check(entries: Sequence[str], runbooks: Mapping[str, str], index: str | None) -> list[str]:
    """Every problem with ``runbooks`` (file name to text) against the catalog's ``entries`` and the ``index``."""
    problems: list[str] = []
    wanted = {normalized(entry): entry for entry in entries}
    if not wanted:
        problems.append(f"the catalog has no entries: is the table under {CATALOG_HEADING!r} still there?")
    covered: dict[str, str] = {}
    for name, text in sorted(runbooks.items()):
        runbook = parse_runbook(text)
        if runbook.title is None:
            problems.append(f"{name}: no # title naming its catalog entry")
            continue
        key = normalized(runbook.title)
        if key not in wanted:
            problems.append(f"{name}: its title {runbook.title!r} is not a catalog entry")
        elif key in covered:
            problems.append(f"{name}: {runbook.title!r} has a runbook already, {covered[key]}")
        else:
            covered[key] = name
        problems += problems_of(name, runbook)
        problems += shell_problems(name, text)
    problems += [f"no runbook for the catalog entry {entry!r}" for key, entry in wanted.items() if key not in covered]
    if index is None:
        problems.append(f"no {INDEX} indexing the runbooks")
    else:
        problems += [f"{INDEX} does not link {name}" for name in sorted(runbooks) if f"({name})" not in index]
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--catalog", type=Path, default=CATALOG, help="the page that holds the failure catalog")
    parser.add_argument("--runbooks", type=Path, default=RUNBOOKS, help="the folder of the runbooks")
    arguments = parser.parse_args(argv)
    entries = catalog_entries(arguments.catalog.read_text(encoding="utf-8"))
    folder: Path = arguments.runbooks
    pages = sorted(folder.glob("*.md")) if folder.is_dir() else []
    runbooks = {page.name: page.read_text(encoding="utf-8") for page in pages if page.name != INDEX}
    index_page = folder / INDEX
    index = index_page.read_text(encoding="utf-8") if index_page.is_file() else None
    problems = check(entries, runbooks, index)
    if problems:
        for problem in problems:
            print(f"runbooks: {problem}", file=sys.stderr)
        print(f"runbooks: {len(problems)} problems; {len(entries)} catalog entries, {len(runbooks)} runbooks")
        return 1
    print(f"runbooks: every one of the {len(entries)} catalog entries has a complete runbook")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
