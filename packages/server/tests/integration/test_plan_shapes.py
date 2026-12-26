"""The plan check's own rules (ADR 0038, R53.3): a plan's shape, its comparison with the plans a reviewer accepted in
query_plans.json, and how a reviewer accepts a changed one. No database: test_query_plans.py runs the check on the
NFR-6 data set."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from packages.server.tests.integration import plan_shapes
from packages.server.tests.integration.test_query_plans import BUILT, HOT

CLAIM_CHECK = "claim check of one path (P2)"
ON_ITS_INDEX = [
    "Nested Loop",
    "  Index Scan using claim_patterns_candidates_ix on claim_patterns",
    "  Index Scan using claims_pkey on claims",
]
SEQUENTIAL = ["Nested Loop", "  Seq Scan on claim_patterns", "  Index Scan using claims_pkey on claims"]


def scan(kind: str, relation: str, index: str | None = None, **more: Any) -> dict[str, Any]:
    node: dict[str, Any] = {"Node Type": kind, "Relation Name": relation, "Alias": relation, **more}
    if index is not None:
        node["Index Name"] = index
    return node


def journal(**months: dict[str, Any]) -> dict[str, Any]:
    """A page of the journal's month partitions, each read as given, joined to its transactions on their key."""
    members = [{**read, "Relation Name": f"journal_entries_{month}"} for month, read in months.items()]
    return {
        "Node Type": "Nested Loop",
        "Join Type": "Inner",
        "Plans": [
            {
                "Node Type": "Limit",
                "Parent Relationship": "Outer",
                "Plans": [{"Node Type": "Merge Append", "Parent Relationship": "Outer", "Plans": members}],
            },
            scan("Index Scan", "journal_transactions", "journal_transactions_org_id_txn_id_key"),
        ],
    }


def on_index(kind: str, month: str, index: str) -> dict[str, Any]:
    return {"Node Type": kind, "Index Name": f"journal_entries_{month}_{index}"}


def on_bitmap(month: str, index: str) -> dict[str, Any]:
    return {"Node Type": "Bitmap Heap Scan", "Plans": [on_index("Bitmap Index Scan", month, index)]}


SCANNED = {"Node Type": "Seq Scan"}


MONTHS = ("y2026m10", "y2026m11", "y2026m12", "y2027m01", "y2027m02", "y2027m03", "y2027m04", "y2027m05")
PARENTS = {
    name: parent
    for month in MONTHS
    for name, parent in (
        (f"journal_entries_{month}", "journal_entries"),
        # a partition the migrations created carries the index's own name; one created later, PostgreSQL's
        (f"journal_entries_{month}_time_ix", "journal_entries_time_ix"),
        (f"journal_entries_{month}_org_id_recorded_at_idx", "journal_entries_time_ix"),
    )
}
"""What pg_inherits holds for the journal's month partitions and their indexes."""


def accepted_file(tmp_path: Path, plans: dict[str, list[list[str]]]) -> Path:
    path = tmp_path / "query_plans.json"
    path.write_text(json.dumps(plans), encoding="utf-8")
    return path


def test_a_shape_names_each_node_its_index_and_its_table_in_join_order() -> None:
    plan = {
        "Node Type": "Aggregate",
        "Strategy": "Hashed",
        "Partial Mode": "Simple",
        "Plans": [
            {
                "Node Type": "Hash Join",
                "Join Type": "Anti",
                "Parent Relationship": "Outer",
                "Plans": [
                    scan("Seq Scan", "sessions", **{"Parent Relationship": "Outer", "Filter": "(state <> 'ended')"}),
                    {
                        "Node Type": "Hash",
                        "Parent Relationship": "Inner",
                        "Plans": [
                            {
                                **scan("Bitmap Heap Scan", "claims"),
                                "Plans": [{"Node Type": "Bitmap Index Scan", "Index Name": "claims_scope_live_ix"}],
                            }
                        ],
                    },
                ],
            },
            {"Node Type": "Result", "Parent Relationship": "InitPlan", "Subplan Name": "InitPlan 1"},
        ],
    }

    assert plan_shapes.shape(plan, {}) == [
        "HashAggregate",
        "  Hash Join (anti)",
        "    Seq Scan on sessions",
        "    Hash",
        "      Bitmap Heap Scan on claims",
        "        Bitmap Index Scan using claims_scope_live_ix",
        "  InitPlan: Result",
    ]


def test_a_partition_is_one_line_named_by_its_table_so_a_shape_holds_from_month_to_month_and_load_to_load() -> None:
    december = journal(
        y2026m11=on_index("Index Scan", "y2026m11", "org_id_recorded_at_idx"),
        y2026m12=on_bitmap("y2026m12", "time_ix"),
        y2027m01=SCANNED,
        y2027m02=SCANNED,
    )
    # another load samples other statistics: the full month is read on its index, the current one too
    next_load = journal(
        y2026m11=on_index("Index Scan", "y2026m11", "org_id_recorded_at_idx"),
        y2026m12=on_index("Index Only Scan", "y2026m12", "time_ix"),
        y2027m01=SCANNED,
        y2027m02=SCANNED,
    )
    # on the first of February the month is all but empty and scanned
    first_of_february = journal(
        y2026m12=on_index("Index Scan", "y2026m12", "org_id_recorded_at_idx"),
        y2027m01=on_index("Index Scan", "y2027m01", "org_id_recorded_at_idx"),
        y2027m02=SCANNED,
        y2027m03=SCANNED,
    )
    one_partition = journal(y2026m12=on_index("Index Scan", "y2026m12", "time_ix"))

    assert plan_shapes.shape(december, PARENTS) == [
        "Nested Loop",
        "  Limit",
        "    Partition scan on journal_entries",
        "  Index Scan using journal_transactions_org_id_txn_id_key on journal_transactions",
    ]
    assert plan_shapes.shape(next_load, PARENTS) == plan_shapes.shape(december, PARENTS)
    assert plan_shapes.shape(first_of_february, PARENTS) == plan_shapes.shape(december, PARENTS)
    assert plan_shapes.shape(one_partition, PARENTS) == plan_shapes.shape(december, PARENTS)


def test_a_plan_a_reviewer_accepted_passes(tmp_path: Path) -> None:
    accepted = accepted_file(tmp_path, {CLAIM_CHECK: [SEQUENTIAL, ON_ITS_INDEX]})

    plan_shapes.check(CLAIM_CHECK, ON_ITS_INDEX, accepted, accept=False)


def test_a_changed_plan_fails_naming_its_query_with_a_diff_and_how_to_accept_it(tmp_path: Path) -> None:
    accepted = accepted_file(tmp_path, {CLAIM_CHECK: [ON_ITS_INDEX]})

    with pytest.raises(AssertionError) as failure:
        plan_shapes.check(CLAIM_CHECK, SEQUENTIAL, accepted, accept=False)

    message = str(failure.value)
    assert f"The plan of {CLAIM_CHECK!r} is not one a reviewer accepted" in message
    assert (
        "-  Index Scan using claim_patterns_candidates_ix on claim_patterns\n+  Seq Scan on claim_patterns" in message
    )
    assert plan_shapes.ACCEPT_COMMAND in message
    assert json.loads(accepted.read_text(encoding="utf-8")) == {CLAIM_CHECK: [ON_ITS_INDEX]}


def test_a_query_with_no_accepted_plan_fails_naming_it(tmp_path: Path) -> None:
    accepted = accepted_file(tmp_path, {})

    with pytest.raises(AssertionError) as failure:
        plan_shapes.check(CLAIM_CHECK, ON_ITS_INDEX, accepted, accept=False)

    assert f"{CLAIM_CHECK!r} has no accepted plan" in str(failure.value)
    assert "+  Index Scan using claims_pkey on claims" in str(failure.value)


def test_accepting_a_plan_records_it_beside_the_accepted_ones_and_the_check_then_passes(tmp_path: Path) -> None:
    other = "stale detection"  # listed first: the file keeps the queries in name order, so a diff shows only changes
    accepted = accepted_file(tmp_path, {other: [["Index Scan using x on sessions"]], CLAIM_CHECK: [ON_ITS_INDEX]})

    plan_shapes.check(CLAIM_CHECK, SEQUENTIAL, accepted, accept=True)
    plan_shapes.check(CLAIM_CHECK, SEQUENTIAL, accepted, accept=False)

    assert accepted.read_text(encoding="utf-8") == (
        json.dumps(
            {CLAIM_CHECK: [ON_ITS_INDEX, SEQUENTIAL], other: [["Index Scan using x on sessions"]]},
            indent=2,
            ensure_ascii=False,
        )
        + "\n"
    )


def test_the_accept_variable_records_a_plan_on_a_reviewers_machine_and_is_refused_in_ci(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    accepted = accepted_file(tmp_path, {CLAIM_CHECK: [ON_ITS_INDEX]})
    monkeypatch.setenv(plan_shapes.ACCEPT_VARIABLE, "1")
    monkeypatch.delenv("CI", raising=False)

    plan_shapes.check(CLAIM_CHECK, SEQUENTIAL, accepted)
    assert json.loads(accepted.read_text(encoding="utf-8")) == {CLAIM_CHECK: [ON_ITS_INDEX, SEQUENTIAL]}

    monkeypatch.setenv("CI", "true")
    changed = ["Nested Loop", "  Seq Scan on claim_patterns", "  Seq Scan on claims"]
    with pytest.raises(AssertionError, match=f"{plan_shapes.ACCEPT_VARIABLE} is refused in CI"):
        plan_shapes.check(CLAIM_CHECK, changed, accepted)
    assert json.loads(accepted.read_text(encoding="utf-8")) == {CLAIM_CHECK: [ON_ITS_INDEX, SEQUENTIAL]}


def test_the_committed_plans_are_those_of_the_hot_queries_each_with_at_least_one_shape() -> None:
    names = [hot.name for hot in [*HOT, *BUILT]]
    committed = plan_shapes.accepted_plans()

    assert len(names) == len(set(names))
    assert sorted(committed) == sorted(names)
    assert [name for name, shapes in committed.items() if not shapes or not all(shapes)] == []
