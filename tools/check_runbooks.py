"""Check that every failure of the catalog has a complete runbook (R52.10, ADR 0037).

The catalog is the table under "Failure catalog" in ``docs/architecture/overview.md``: its first column names each
failure. A runbook is a page in ``docs/operations/runbooks/`` whose ``#`` title is that name, with the sections
``## Detection``, ``## Impact``, ``## Steps`` and ``## Verification`` in that order, none of them empty. The folder's
``README.md`` is the index and links every runbook.

It fails when a catalog entry has no runbook, a runbook names no catalog entry, two runbooks name the same one, a
section is missing, empty or out of order, or the index leaves a runbook out. Names are compared without
backticks, case or repeated spaces.

Usage: uv run python tools/check_runbooks.py [--catalog docs/architecture/overview.md]
                                             [--runbooks docs/operations/runbooks]

Exit codes: 0 every entry has a complete runbook, 1 something is missing (each problem is printed).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "docs/architecture/overview.md"
RUNBOOKS = ROOT / "docs/operations/runbooks"
INDEX = "README.md"
CATALOG_HEADING = "## Failure catalog"
SECTIONS = ("Detection", "Impact", "Steps", "Verification")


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
