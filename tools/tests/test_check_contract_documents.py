from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tools.check_contract_documents import ROOT, problems, schema_safety

CONTRACTS = ROOT / "contracts"


def _copy(tmp_path: Path) -> Path:
    root = tmp_path / "contracts"
    shutil.copytree(CONTRACTS / "schemas", root / "schemas")
    shutil.copytree(CONTRACTS / "playbooks", root / "playbooks")
    return root


def _edit(root: Path, relative: str, change: Callable[[dict[str, Any]], None]) -> None:
    path = root / relative
    document = json.loads(path.read_text(encoding="utf-8"))
    change(document)
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")


def _step(document: dict[str, Any], key: str) -> dict[str, Any]:
    return next(step for step in document["steps"] if step["key"] == key)


def test_the_shipped_documents_are_valid() -> None:
    assert problems(CONTRACTS) == []


def test_an_unknown_property_fails_the_meta_schema(tmp_path: Path) -> None:
    root = _copy(tmp_path)
    _edit(root, "schemas/item-types/research.v1.json", lambda d: d.update(colour="blue"))

    found = problems(root)

    assert len(found) == 1
    assert found[0].startswith("schemas/item-types/research.v1.json: /: Unevaluated properties")


def test_a_reserved_prefix_fails(tmp_path: Path) -> None:
    root = _copy(tmp_path)
    _edit(root, "schemas/item-types/research.v1.json", lambda d: d.update(prefix="P"))

    assert [p for p in problems(root) if "/prefix" in p] != []


def test_two_types_with_one_prefix_fail(tmp_path: Path) -> None:
    root = _copy(tmp_path)
    _edit(root, "schemas/item-types/analysis.v1.json", lambda d: d.update(prefix="RS"))

    assert "item type prefix 'RS' is used 2 times" in problems(root)


def test_a_ref_that_disagrees_with_its_file_fails(tmp_path: Path) -> None:
    root = _copy(tmp_path)
    _edit(root, "schemas/check-kinds/tests.v1.json", lambda d: d.update(ref="baton:check-kind/tests@2"))

    assert problems(root) == [
        "schemas/check-kinds/tests.v1.json: ref 'baton:check-kind/tests@2' does not match the file "
        "('baton:check-kind/tests@1')"
    ]


def test_a_transition_to_an_unknown_step_fails(tmp_path: Path) -> None:
    root = _copy(tmp_path)
    _edit(root, "playbooks/code-change.v1.json", lambda d: _step(d, "implement")["transitions"][0].update(to="deploy"))

    found = problems(root)

    assert "playbooks/code-change.v1.json: step 'implement': transition to unknown step 'deploy'" in found
    assert "playbooks/code-change.v1.json: step 'tests-and-ci' is not reachable from the start" in found


def test_an_outcome_without_a_transition_fails(tmp_path: Path) -> None:
    root = _copy(tmp_path)
    _edit(root, "playbooks/code-change.v1.json", lambda d: _step(d, "code-review")["transitions"].pop())

    assert problems(root) == [
        "playbooks/code-change.v1.json: step 'code-review': outcome 'changes_requested' has 0 transitions, not 1"
    ]


def test_a_loop_that_never_reaches_the_end_fails(tmp_path: Path) -> None:
    root = _copy(tmp_path)

    def loop(document: dict[str, Any]) -> None:
        _step(document, "merge-and-release")["transitions"] = [{"on": "done", "to": "plan"}]

    _edit(root, "playbooks/code-change.v1.json", loop)

    assert "playbooks/code-change.v1.json: step 'merge-and-release' can never reach the end" in problems(root)


def test_a_check_on_a_result_kind_it_does_not_apply_to_fails(tmp_path: Path) -> None:
    root = _copy(tmp_path)
    _edit(root, "playbooks/data-analysis.v1.json", lambda d: _step(d, "validate")["checks"][0].update(on="commit"))

    assert problems(root) == [
        "playbooks/data-analysis.v1.json: step 'validate': check kind 'data_validation' does not apply to 'commit'"
    ]


def test_an_unknown_capability_fails(tmp_path: Path) -> None:
    root = _copy(tmp_path)
    _edit(
        root,
        "playbooks/market-research.v1.json",
        lambda d: _step(d, "collect").update(performer={"capability": "scraping"}),
    )

    assert problems(root) == ["playbooks/market-research.v1.json: step 'collect': capability 'scraping' does not exist"]


def test_a_criterion_naming_an_outcome_its_step_lacks_fails(tmp_path: Path) -> None:
    root = _copy(tmp_path)
    _edit(
        root,
        "playbooks/market-research.v1.json",
        lambda d: _step(d, "synthesize")["entry_criteria"][0].update(outcome="approved"),
    )

    assert problems(root) == [
        "playbooks/market-research.v1.json: step 'synthesize': criterion names outcome 'approved' that step "
        "'fact-check' cannot close with"
    ]


def test_a_natural_key_placeholder_outside_the_details_fails(tmp_path: Path) -> None:
    root = _copy(tmp_path)
    _edit(root, "schemas/result-kinds/commit.v1.json", lambda d: d.update(natural_key="commit:{repository}:{hash}"))

    assert problems(root) == [
        "schemas/result-kinds/commit.v1.json: natural key placeholder {hash} is not a details property"
    ]


def test_a_remote_reference_in_an_embedded_schema_is_refused() -> None:
    schema = {"type": "object", "properties": {"x": {"$ref": "https://example.org/evil.json"}}}

    assert schema_safety(schema) == ["$ref 'https://example.org/evil.json' is neither local nor a registry reference"]


def test_a_pattern_with_a_quantified_quantifier_is_refused() -> None:
    schema = {"type": "object", "properties": {"x": {"type": "string", "pattern": "^(a+)+$"}}}

    assert schema_safety(schema) == ["pattern '^(a+)+$' quantifies a group that holds a quantifier"]


def test_a_plain_pattern_and_a_registry_reference_are_accepted() -> None:
    schema = {
        "type": "object",
        "properties": {
            "x": {"type": "string", "pattern": "^[a-z]{1,40}(-[a-z]{1,40})?$"},
            "y": {"$ref": "baton:result-kind/finding@1"},
        },
    }

    assert schema_safety(schema) == []
