"""The plan check of the hot queries (ADR 0038, R53.3): each hot query's plan, reduced to its shape, must be one a
reviewer accepted in query_plans.json, so a change that alters a plan fails CI until the pull request that makes it
also records the new plan there.

A shape is the plan's nodes in their order and depth, each with what decides its work: the node type, the join kind,
the aggregate strategy, the index and the table, and whether it runs as an init plan or a subplan. Costs, row counts
and times are left out, as are filters, which follow from the query.

A partition's scan is one line, ``Partition scan on <table>``, its table found in pg_inherits (:data:`PARENTS`): each
month partition is read by its own size and its own sampled statistics, which move with the date and with each
ANALYZE, so its index or bitmap is no part of the shape. test_query_plans.py's own rules still hold each hot query to
its index and every large partition to no sequential scan. The partitions an Append or a Merge Append reads are then
one line, and the Append itself is left out, as PostgreSQL leaves it out when one partition remains.

query_plans.json maps each hot query's name to the shapes a reviewer accepted, one or more: ANALYZE samples the
large tables, so a query on the edge between two plans may take either on a fresh load, and both are accepted.
"""

from __future__ import annotations

import difflib
import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

ACCEPTED = Path(__file__).with_name("query_plans.json")
ACCEPT_VARIABLE = "BATON_ACCEPT_PLANS"
ACCEPT_COMMAND = f"BATON_NFR6=1 {ACCEPT_VARIABLE}=1 uv run pytest packages/server/tests/integration/test_query_plans.py"

PARENTS = """
SELECT child.relname, parent.relname FROM pg_catalog.pg_inherits i
  JOIN pg_catalog.pg_class child ON child.oid = i.inhrelid
  JOIN pg_catalog.pg_class parent ON parent.oid = i.inhparent
  JOIN pg_catalog.pg_namespace n ON n.oid = child.relnamespace
 WHERE n.nspname = 'baton'"""
"""Each partition's table by name (a partition index's index too, which no shape names)."""

_APPENDS = frozenset({"Append", "Merge Append"})
_AGGREGATES = {"Hashed": "HashAggregate", "Sorted": "GroupAggregate", "Mixed": "MixedAggregate"}
_SUBPLANS = frozenset({"InitPlan", "SubPlan"})
_INDENT = "  "


def _named(name: str, parents: Mapping[str, str]) -> str:
    """A partition named as its table: ``journal_entries_y2026m12`` is ``journal_entries``."""
    while name in parents:
        name = parents[name]
    return name


def _label(node: Mapping[str, Any]) -> str:
    kind = str(node["Node Type"])
    if kind == "Aggregate":
        kind = _AGGREGATES.get(str(node.get("Strategy", "Plain")), "Aggregate")
        if node.get("Partial Mode", "Simple") != "Simple":
            kind = f"{node['Partial Mode']} {kind}"
    if node.get("Join Type", "Inner") != "Inner":
        kind = f"{kind} ({str(node['Join Type']).lower()})"
    if node.get("Index Name"):
        kind = f"{kind} using {node['Index Name']}"
    for key in ("Relation Name", "CTE Name", "Function Name"):
        if node.get(key):
            kind = f"{kind} on {node[key]}"
    return _related(node, kind)


def _related(node: Mapping[str, Any], line: str) -> str:
    relationship = node.get("Parent Relationship")
    return f"{relationship}: {line}" if relationship in _SUBPLANS and not line.startswith(f"{relationship}: ") else line


def _indented(lines: Sequence[str]) -> list[str]:
    return [f"{_INDENT}{line}" for line in lines]


def shape(plan: Mapping[str, Any], parents: Mapping[str, str]) -> list[str]:
    """The shape of ``plan`` (the ``Plan`` node of ``EXPLAIN (FORMAT JSON)``), one line per node, indented by depth;
    ``parents`` (the rows of :data:`PARENTS`) tells a partition's scan and names its table."""
    relation = str(plan.get("Relation Name", ""))
    if relation in parents:
        return [_related(plan, f"Partition scan on {_named(relation, parents)}")]
    children = [shape(child, parents) for child in cast("list[Mapping[str, Any]]", plan.get("Plans", []))]
    if plan["Node Type"] in _APPENDS:
        members = sorted({tuple(child) for child in children})
        if len(members) == 1:
            only = list(members[0])
            return [_related(plan, only[0]), *only[1:]]
        children = [list(member) for member in members]
    return [_label(plan), *(line for child in children for line in _indented(child))]


def accepted_plans(path: Path = ACCEPTED) -> dict[str, list[list[str]]]:
    """Each hot query's accepted shapes; none while the file does not exist."""
    if not path.is_file():
        return {}
    return cast("dict[str, list[list[str]]]", json.loads(path.read_text(encoding="utf-8")))


def _accepting() -> bool:
    if os.environ.get(ACCEPT_VARIABLE) != "1":
        return False
    if os.environ.get("CI"):
        raise AssertionError(
            f"{ACCEPT_VARIABLE} is refused in CI: CI checks plans, a reviewer accepts a changed one on their machine"
        )
    return True


def _shown(path: Path) -> str:
    root = Path(__file__).resolve().parents[4]
    resolved = path.resolve()
    return str(resolved.relative_to(root)) if resolved.is_relative_to(root) else str(path)


def check(name: str, planned: list[str], path: Path = ACCEPTED, *, accept: bool | None = None) -> None:
    """Pass when ``planned`` is a shape a reviewer accepted for the hot query ``name``; otherwise fail naming the query
    with a diff from the closest accepted shape, or, when accepting (``accept``, by default ``BATON_ACCEPT_PLANS=1``
    outside CI), record ``planned`` beside the accepted shapes."""
    accepting = _accepting() if accept is None else accept
    plans = accepted_plans(path)
    known = plans.get(name, [])
    if planned in known:
        return
    if accepting:
        plans[name] = [*known, planned]
        path.write_text(json.dumps(plans, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        return
    closest = max(known, key=lambda shown: difflib.SequenceMatcher(a=shown, b=planned).ratio(), default=[])
    diff = "\n".join(difflib.unified_diff(closest, planned, "accepted", "planned", lineterm=""))
    found = (
        f"The plan of {name!r} is not one a reviewer accepted in {_shown(path)}"
        if known
        else f"{name!r} has no accepted plan in {_shown(path)}"
    )
    raise AssertionError(
        f"{found}:\n{diff}\n"
        f"Review the plan; to accept it, run {ACCEPT_COMMAND} and commit {_shown(path)} in the same pull request."
    )
