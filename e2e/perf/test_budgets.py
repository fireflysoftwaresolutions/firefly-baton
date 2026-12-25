"""How the release check judges a measured budget (R53.2, R53.5): a miss blocks the release and names the budget, and
passes only with the Product owner's waiver for that version and the profile that shows its cause. These need no
server, so they run in every suite."""

from __future__ import annotations

import json
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from e2e.perf.budgets import (
    BURST_ONE_PATH_P99,
    ONE_PATH_P50,
    ONE_PATH_P99,
    PROFILES,
    TEN_THOUSAND_PATHS,
    Budget,
    Waiver,
    blocking,
    judge,
    load_waivers,
)

P99_OF_260 = [20.0] * 98 + [260.0] * 2
"""100 one-path checks whose 99th percentile is 260 ms."""


def attached(root: Path, name: str) -> str:
    """A profile committed in ``root``'s profiles folder; answers its path as a waiver names it."""
    (root / PROFILES).mkdir(parents=True, exist_ok=True)
    (root / PROFILES / name).write_text("<svg/>", encoding="utf-8")
    return f"{PROFILES}/{name}"


def waiver_of(budget: Budget, *, profile: str, version: str = "26.12.0") -> Waiver:
    return Waiver(budget.name, budget.statistic, version, profile, "Councillor Hamann", "a cold index")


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
    waiver = waiver_of(ONE_PATH_P99, profile=attached(tmp_path, "check-p99.svg"))
    waivers = tmp_path / "waivers.json"
    others = [
        replace(waiver, version="26.12.1"),
        replace(waiver, profile=f"{PROFILES}/missing.svg"),
        replace(waiver, budget=TEN_THOUSAND_PATHS.name, statistic=TEN_THOUSAND_PATHS.statistic),
    ]
    waivers.write_text(json.dumps({"waivers": [asdict(each) for each in others]}), encoding="utf-8")

    unwaived = judge(ONE_PATH_P99, P99_OF_260, version="26.12.0", waivers=load_waivers(waivers), root=tmp_path)
    waivers.write_text(json.dumps({"waivers": [asdict(each) for each in [*others, waiver]]}), encoding="utf-8")
    waived = judge(ONE_PATH_P99, P99_OF_260, version="26.12.0", waivers=load_waivers(waivers), root=tmp_path)

    assert (unwaived.passed, unwaived.waiver) == (False, None)
    assert (waived.passed, waived.waiver) == (True, waiver)
    assert waived.line().endswith("budget 200 ms: missed, waived")


def test_a_missed_check_burst_budget_is_reported_without_blocking_the_release(tmp_path: Path) -> None:
    """ADR 0057: the release check's free runner cannot hold one replica's share of the check burst, so its verdicts
    are kept and printed, and a miss does not block the release."""
    verdict = judge(BURST_ONE_PATH_P99, P99_OF_260, version="26.12.0", waivers=[], root=tmp_path)

    assert (verdict.within, verdict.passed, verdict.waiver) == (False, True, None)
    assert verdict.line() == (
        "Claim check, one path, in one replica's check burst (ADR 0057): p99 260 ms over 100 measurements, "
        "budget 200 ms: missed, reported"
    )


def test_a_waiver_of_the_one_path_p50_does_not_pass_a_p99_miss_of_the_same_check(tmp_path: Path) -> None:
    """The one-path check has two budgets of one name: a waiver names the statistic it covers too."""
    p50 = waiver_of(ONE_PATH_P50, profile=attached(tmp_path, "check-p50.svg"))

    verdict = judge(ONE_PATH_P99, P99_OF_260, version="26.12.0", waivers=[p50], root=tmp_path)

    assert (verdict.passed, verdict.waiver) == (False, None)


@pytest.mark.parametrize(
    "where",
    [
        "an absolute path, even into the profiles folder",
        "a path that climbs out of the repository",
        "a path with .. that comes back into the profiles folder",
        "a file outside the profiles folder",
        "a link in the folder that leads out of it",
    ],
)
def test_a_waiver_whose_profile_is_not_in_the_profiles_folder_passes_no_miss(tmp_path: Path, where: str) -> None:
    """Only a profile committed in e2e/perf/profiles, named by a relative path without .., shows a miss's cause: a
    path out of the repository, another file of it, or a link in the folder that leads out of it is no profile."""
    root, outside = tmp_path / "repository", tmp_path / "outside.svg"
    outside.write_text("<svg/>", encoding="utf-8")
    attached(root, "kept.svg")
    (root / "README.md").write_text("# a file of the repository\n", encoding="utf-8")
    (root / PROFILES / "link.svg").symlink_to(outside)
    profile = {
        "an absolute path, even into the profiles folder": str(root / PROFILES / "kept.svg"),
        "a path that climbs out of the repository": f"{PROFILES}/../../../../outside.svg",
        "a path with .. that comes back into the profiles folder": f"{PROFILES}/../profiles/kept.svg",
        "a file outside the profiles folder": "README.md",
        "a link in the folder that leads out of it": f"{PROFILES}/link.svg",
    }[where]

    verdict = judge(
        ONE_PATH_P99, P99_OF_260, version="26.12.0", waivers=[waiver_of(ONE_PATH_P99, profile=profile)], root=root
    )

    assert (verdict.passed, verdict.waiver) == (False, None)


def test_the_committed_waivers_file_loads() -> None:
    assert all(isinstance(waiver, Waiver) for waiver in load_waivers())
