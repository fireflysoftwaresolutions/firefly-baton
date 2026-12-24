"""How the release check judges a measured budget (R53.2, R53.5): a miss blocks the release and names the budget, and
passes only with the Product owner's waiver for that version and the profile that shows its cause. These need no
server, so they run in every suite."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import pytest

from e2e.perf.budgets import ONE_PATH_P99, TEN_THOUSAND_PATHS, Waiver, blocking, judge, load_waivers

P99_OF_260 = [20.0] * 98 + [260.0] * 2
"""100 one-path checks whose 99th percentile is 260 ms."""


@pytest.mark.criteria("AC-241")
def test_a_p99_of_260_ms_on_the_claim_check_blocks_the_release_naming_the_budget(tmp_path: Path) -> None:
    verdict = judge(ONE_PATH_P99, P99_OF_260, version="26.12.0", waivers=[], root=tmp_path)

    assert not verdict.passed
    assert blocking(verdict).startswith(
        "Claim check, one path (NFR-1): p99 260 ms over 100 measurements, budget 200 ms: missed. The release is blocked"
    )


@pytest.mark.criteria("AC-241")
def test_a_miss_passes_only_with_a_waiver_of_its_budget_for_this_version_whose_profile_is_attached(
    tmp_path: Path,
) -> None:
    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles" / "check-p99.svg").write_text("<svg/>", encoding="utf-8")
    waiver = Waiver(ONE_PATH_P99.name, "26.12.0", "profiles/check-p99.svg", "Councillor Hamann", "a cold index")
    waivers = tmp_path / "waivers.json"
    others = [
        Waiver(ONE_PATH_P99.name, "26.12.1", waiver.profile, waiver.approved_by, waiver.reason),
        Waiver(ONE_PATH_P99.name, "26.12.0", "profiles/missing.svg", waiver.approved_by, waiver.reason),
        Waiver(TEN_THOUSAND_PATHS.name, "26.12.0", waiver.profile, waiver.approved_by, waiver.reason),
    ]
    waivers.write_text(json.dumps({"waivers": [asdict(each) for each in others]}), encoding="utf-8")

    unwaived = judge(ONE_PATH_P99, P99_OF_260, version="26.12.0", waivers=load_waivers(waivers), root=tmp_path)
    waivers.write_text(json.dumps({"waivers": [asdict(each) for each in [*others, waiver]]}), encoding="utf-8")
    waived = judge(ONE_PATH_P99, P99_OF_260, version="26.12.0", waivers=load_waivers(waivers), root=tmp_path)

    assert (unwaived.passed, unwaived.waiver) == (False, None)
    assert (waived.passed, waived.waiver) == (True, waiver)
    assert waived.line().endswith("budget 200 ms: missed, waived")


def test_the_committed_waivers_file_loads() -> None:
    assert all(isinstance(waiver, Waiver) for waiver in load_waivers())
