"""docs/testing/strategy.md and the tests agree: each mapped test exists and proves its id, and nothing is unmapped."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from e2e.harness.paths import REPO_ROOT

STRATEGY = REPO_ROOT / "docs" / "testing" / "strategy.md"
ABUSE_CASES = REPO_ROOT / "docs" / "security" / "abuse-cases.md"
# Criteria without [e2e] that the scenarios prove too; the strategy names them in one sentence.
ALSO_COVERED = frozenset({"AC-13", "AC-19", "AC-24"})
_ROW = re.compile(r"^\| (A[CB]-\d+) \|(.*)$")
_REFERENCE = re.compile(r"`(e2e/[^`:]+\.py)::(\w+)`")


def mapped() -> dict[str, list[tuple[str, str]]]:
    rows: dict[str, list[tuple[str, str]]] = {}
    for line in STRATEGY.read_text(encoding="utf-8").splitlines():
        found = _ROW.match(line)
        if found:
            rows.setdefault(found.group(1), []).extend(_REFERENCE.findall(found.group(2)))
    return rows


def criteria_of(path: Path) -> dict[str, set[str]]:
    """Test function name to the ids its ``criteria`` marker names."""
    marked: dict[str, set[str]] = {}
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test_"):
            ids: set[str] = set()
            for decorator in node.decorator_list:
                if isinstance(decorator, ast.Call) and ast.unparse(decorator.func).endswith("mark.criteria"):
                    ids |= {
                        arg.value
                        for arg in decorator.args
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                    }
            marked[node.name] = ids
    return marked


def test_every_mapped_test_exists_and_names_its_id() -> None:
    problems = []
    for identifier, references in mapped().items():
        for file, name in references:
            tests = criteria_of(REPO_ROOT / file) if (REPO_ROOT / file).is_file() else {}
            if identifier not in tests.get(name, set()):
                problems.append(f"{identifier}: {file}::{name}")
    assert problems == []


def test_every_id_a_test_proves_is_in_the_map() -> None:
    rows = mapped()
    unmapped = [
        f"{path.relative_to(REPO_ROOT)}::{name} {identifier}"
        for path in sorted((REPO_ROOT / "e2e").rglob("test_*.py"))
        for name, ids in criteria_of(path).items()
        for identifier in ids
        if (str(path.relative_to(REPO_ROOT)), name) not in rows.get(identifier, []) and identifier not in ALSO_COVERED
    ]
    assert unmapped == []


def test_every_end_to_end_abuse_case_has_a_row() -> None:
    cases = set()
    for line in ABUSE_CASES.read_text(encoding="utf-8").splitlines():
        found = re.match(r"\| (AB-\d+)(?: \(overview \d\))? \| .*? \| .*? \| (.*?) \| .*? \|$", line)
        if found and "e2e" in found.group(2):
            cases.add(found.group(1))
    assert sorted(cases - set(mapped())) == []


def test_the_map_lists_the_39_end_to_end_criteria() -> None:
    assert len([identifier for identifier in mapped() if identifier.startswith("AC-")]) == 39
