# devkit: allow-stub-words (this file defines the markers it looks for)
"""Fail on unfinished work left in delivered files: the rules of devkit's ``dev stubs``, outside tests and docs.

A marker of unfinished work is allowed only when it is tracked: the line names its work item (``T-xxxxxxxxxx``), its
issue (``#123`` or an issue URL), or gives a reason (``devkit: allow-stub <reason>``). A file whose first 30 lines
carry ``devkit: allow-stub-words`` defines such markers itself and is not scanned. Everything else is reported:

- todo: TODO, FIXME, XXX, HACK
- not-implemented: ``raise NotImplementedError``, ``NotImplementedException``, ``throw new Error("not implemented")``
  and the like
- placeholder: TBD, "to be implemented", "coming soon", lorem ipsum, and "placeholder" or "stub" in a comment that
  says so ("# placeholder", or in one clause with "for now", "until", "temporary" and the like)
- empty-body: a Python function whose body is only ``...`` (abstract methods, Protocols, overloads and ``.pyi`` files
  are fine)

Tests (``tests/``, ``e2e/``, ``test_*.py``, ``conftest.py``, ``*.spec.ts``, fixtures) and docs (``docs/``, Markdown)
are left out: they talk about unfinished work without being unfinished. The files scanned are the ones git tracks
plus the new files it does not ignore, so a local run sees what the next commit will hold.

Usage: uv run python tools/ci_unfinished_work.py [PATH ...]
"""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]

CODE_SUFFIXES = frozenset(
    {
        ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".java", ".kt", ".kts", ".go", ".rs", ".rb",
        ".php", ".cs", ".swift", ".scala", ".c", ".h", ".cpp", ".hpp", ".m", ".sh", ".bash", ".zsh", ".sql", ".vue",
        ".svelte", ".html", ".css", ".scss", ".yml", ".yaml", ".toml", ".tf", ".gradle", ".xml",
    }
)  # fmt: skip
CODE_NAMES = frozenset({"Dockerfile", "Makefile"})
SKIPPED_PARTS = frozenset(
    {"node_modules", "vendor", "dist", "build", ".git", "__pycache__", ".venv", "venv", "target", ".next", "coverage"}
)
TEST_PARTS = frozenset({"tests", "test", "e2e", "fixtures", "testing"})
DOC_PARTS = frozenset({"docs"})
DOC_SUFFIXES = frozenset({".md", ".mdx"})
FILE_PRAGMA = "devkit: allow-stub-words"
PRAGMA_LINES = 30

_COMMENT = r"(?:(?:^|\s)(?:#|//|/\*|<!--|--)|^\s*\*)\s*"
# Up to 40 characters inside one clause: a stub word and its time word belong to the same statement only when no
# sentence boundary (; ! ? or a period before a space) separates them.
_CLAUSE = r"(?:[^.;!?]|\.(?=\S)){0,40}"
RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("todo", re.compile(r"\b(TODO|FIXME)\b|\b(XXX|HACK)\b(?=\s*[:(\-]|\s*$)")),
    (
        "not-implemented",
        re.compile(
            r"raise\s+NotImplementedError|NotImplementedException|"
            r"throw\s+new\s+(?:Error|UnsupportedOperationException|RuntimeException|IllegalStateException)\(\s*['\"]"
            r"\s*(?:not\s+(?:yet\s+)?implemented|todo|implement\s+me)|"
            r"\btodo!\(|\bunimplemented!\(|panic\(\s*['\"](?:todo|not\s+implemented)",
            re.IGNORECASE,
        ),
    ),
    (
        "placeholder",
        re.compile(
            r"\bTBD\b|\bto\s+be\s+implemented\b|\bcoming\s+soon\b|\blorem\s+ipsum\b|"
            + _COMMENT
            + r"(?:placeholder|stub(?:bed)?)\b|"
            + _COMMENT
            + r".*\b(?:placeholder|stub(?:bed)?|dummy|fake)\b"
            + _CLAUSE
            + r"\b(?:for\s+now|until|later|temporar\w*|implementation|replace\s+(?:this|with|me))\b|"
            + _COMMENT
            + r".*\b(?:for\s+now|temporar\w*)\b"
            + _CLAUSE
            + r"\b(?:placeholder|stub(?:bed)?)\b",
            re.IGNORECASE,
        ),
    ),
)
ALLOWED = re.compile(r"\bT-[0-9a-z]{6,}\b|(?<![\w&])#\d{1,7}\b|/issues/\d+|devkit:\s*allow-stub\b\s*\S+", re.IGNORECASE)
_ELLIPSIS_BODY = re.compile(r"\s*\.\.\.\s*(#.*)?")
_DEFINITION_END = re.compile(r"\s*(async\s+)?def\s|.*\)\s*(->.*)?:\s*$")
_ELLIPSIS_ALLOWED = re.compile(r"@(abc\.)?abstractmethod|@(typing\.)?overload|\(\s*(typing\.)?Protocol\b|Protocol\[")
_ABSTRACT = re.compile(r"\babstract\b", re.IGNORECASE)


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    text: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}: {self.text}"


def is_scanned(path: str) -> bool:
    """Whether a repository-relative POSIX path is delivered code or configuration (not a test, a doc or output)."""
    pure = PurePosixPath(path)
    directories = set(pure.parts[:-1])
    if directories & (SKIPPED_PARTS | TEST_PARTS | DOC_PARTS):
        return False
    name = pure.name
    if pure.suffix.lower() in DOC_SUFFIXES:
        return False
    if name.startswith("test_") or name == "conftest.py" or name.endswith(("_test.py", ".spec.ts", ".test.ts")):
        return False
    return pure.suffix.lower() in CODE_SUFFIXES or name in CODE_NAMES


def _ellipsis_allowed(lines: list[str], index: int, path: str) -> bool:
    if path.endswith(".pyi"):
        return True
    return bool(_ELLIPSIS_ALLOWED.search("\n".join(lines[max(0, index - 8) : index])))


def _empty_body(lines: list[str], index: int, path: str) -> str | None:
    """The definition line when line ``index`` is a Python function body that is only ``...``."""
    previous = next((lines[j] for j in range(index - 1, max(-1, index - 5), -1) if lines[j].strip()), "")
    if _DEFINITION_END.match(previous) and not _ellipsis_allowed(lines, index, path):
        return previous.strip()
    return None


def scan_text(path: str, text: str) -> list[Finding]:
    """The unfinished work in one file's text."""
    lines = text.splitlines()
    if FILE_PRAGMA in "\n".join(lines[:PRAGMA_LINES]):
        return []
    found: list[Finding] = []
    python = path.endswith((".py", ".pyi"))
    for index, line in enumerate(lines):
        if ALLOWED.search(line):
            continue
        matched = next((rule for rule, pattern in RULES if pattern.search(line)), None)
        if matched == "not-implemented" and _ABSTRACT.search("\n".join(lines[max(0, index - 3) : index + 1])):
            continue  # an abstract hook of a base class: its subclasses implement it
        if matched is not None:
            found.append(Finding(path, index + 1, matched, line.strip()[:140]))
        elif python and _ELLIPSIS_BODY.fullmatch(line):
            definition = _empty_body(lines, index, path)
            if definition is not None:
                found.append(Finding(path, index + 1, "empty-body", definition[:140]))
    return found


def candidate_files(root: Path, paths: list[str]) -> list[str]:
    """Tracked files plus new files git does not ignore, under ``paths`` (the whole tree without any)."""
    listed = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--cached", "--others", "--exclude-standard", "--", *paths],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return sorted({line for line in listed.splitlines() if line})


def scan(root: Path, paths: list[str]) -> list[Finding]:
    found: list[Finding] = []
    for path in candidate_files(root, paths):
        file = root / path
        if not is_scanned(path) or not file.is_file():
            continue
        found += scan_text(path, file.read_bytes().decode("utf-8", errors="replace"))
    return found


def main(argv: list[str] | None = None) -> int:
    paths = sys.argv[1:] if argv is None else argv
    found = scan(ROOT, paths)
    if not found:
        print("No unfinished work: no stubs, placeholders or untracked TODOs outside tests and docs.")
        return 0
    for finding in found:
        print(finding)
    print(
        f"{len(found)} line(s) leave unfinished work. Build it for real, or name its work item on the line "
        "(TODO(T-…): …) or its issue (#123).",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
