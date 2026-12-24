"""docs/architecture/data-model.md names every index the server's migrations leave in the database.

The revisions are read in order: each ``CREATE [UNIQUE] INDEX <name> ON <table>`` in their SQL and each entry of
their ``CONCURRENT_INDEXES`` adds an index; ``DROP INDEX``, a ``ConcurrentIndex``'s ``drops``, a ``DROP TABLE`` of its
table and ``ALTER INDEX … RENAME TO`` remove or rename one. An index is named when the page writes its name, or a
family the page writes with a placeholder, such as ``<t>_history_retention_ix`` for one index per history table.
"""

from __future__ import annotations

import ast
import importlib.util
import re
import sys
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "packages" / "server" / "migrations"
PAGE = ROOT / "docs" / "architecture" / "data-model.md"

NAME = r"(?:baton\.)?([a-z][a-z0-9_]*)"
CREATE = re.compile(
    rf"CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?{NAME}\s+ON\s+(?:ONLY\s+)?{NAME}"
)
DROP = re.compile(rf"DROP\s+INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+EXISTS\s+)?{NAME}")
RENAME = re.compile(rf"ALTER\s+INDEX\s+(?:IF\s+EXISTS\s+)?{NAME}\s+RENAME\s+TO\s+{NAME}")
DROP_TABLE = re.compile(rf"DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?{NAME}")
FAMILY = re.compile(r"`([a-z0-9_]*<[a-z]+>[a-z0-9_<>]*)`")


def _revision(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"baton_revision_{path.stem}", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(MIGRATIONS))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(MIGRATIONS))
    return module


def _sql(path: Path, module: ModuleType) -> str:
    """The revision's SQL in source order: each string literal, and each module-level string it builds (an f-string,
    a join) as built."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    built: list[tuple[int, int, str]] = []
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and not isinstance(statement.value, ast.Constant):
            for target in statement.targets:
                value: object = getattr(module, target.id, None) if isinstance(target, ast.Name) else None
                if isinstance(value, str):
                    built.append((statement.lineno, statement.col_offset, value))
    literals = [
        (node.lineno, node.col_offset, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]
    return "\n".join(text for _, _, text in sorted(literals + built))


def _changes(sql: str) -> Iterator[tuple[str, str, str]]:
    found = [(m.start(), "create", m.group(1), m.group(2)) for m in CREATE.finditer(sql)]
    found += [(m.start(), "drop", m.group(1), "") for m in DROP.finditer(sql)]
    found += [(m.start(), "rename", m.group(1), m.group(2)) for m in RENAME.finditer(sql)]
    found += [(m.start(), "drop table", m.group(1), "") for m in DROP_TABLE.finditer(sql)]
    for _, kind, first, second in sorted(found):
        yield kind, first, second


@cache
def live_indexes() -> dict[str, str]:
    """The indexes the migrations leave, each with its table."""
    live: dict[str, str] = {}
    for path in sorted((MIGRATIONS / "versions").glob("[0-9]*.py")):
        module = _revision(path)
        for kind, first, second in _changes(_sql(path, module)):
            if kind == "create":
                live[first] = second
            elif kind == "drop":
                live.pop(first, None)
            elif kind == "rename" and first in live:
                live[second] = live.pop(first)
            elif kind == "drop table":
                live = {name: table for name, table in live.items() if table != first}
        for index in getattr(module, "CONCURRENT_INDEXES", ()):
            live[index.name] = index.table
            for dropped in index.drops:
                live.pop(dropped, None)
    return live


def unnamed(indexes: dict[str, str], page: str) -> list[str]:
    words = set(re.findall(r"[a-z][a-z0-9_]*", page))
    families = [re.compile("^" + re.sub(r"<[a-z]+>", "[a-z0-9_]+", family) + "$") for family in FAMILY.findall(page)]
    return sorted(name for name in indexes if name not in words and not any(family.match(name) for family in families))


def test_the_scan_sees_created_moved_and_dropped_indexes() -> None:
    indexes = live_indexes()

    assert indexes["work_items_human_uq"] == "work_items"  # CREATE UNIQUE INDEX in a revision's SQL
    assert indexes["work_items_board_team_ix"] == "work_items"  # a revision's CONCURRENT_INDEXES
    assert indexes["devices_cloud_uq"] == "devices"  # dropped, then renamed into its place
    assert "claims_doc_ix" not in indexes  # replaced through a ConcurrentIndex's drops
    assert "agent_split_plan_keeper_uq" not in indexes  # its table is dropped in the same revision


def test_the_data_model_names_every_index_the_migrations_leave() -> None:
    assert unnamed(live_indexes(), PAGE.read_text(encoding="utf-8")) == []
