"""Versions the files do not hold any more come from the repository's git history: each earlier version of a plan
and a delivery policy becomes its own record, oldest first, and a second read of the same repository gives the
same records (R32.5)."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path

from baton_import import plan_import
from baton_import.repository import HandoffRepository

Git = Callable[..., str]

PLAN = "plans/globex/billing/2026-11-19-refunds.md"
APPROVAL = "- v2 · 2026-11-19T12:00:00Z · ana@m-a1b2c3d4 (claude:1a2b3c4d-5e6) · approved—why: reviewed with the team\n"


def commit(git: Git, root: Path, message: str, when: int) -> None:
    env = {**os.environ, "GIT_AUTHOR_DATE": f"@{when} +0000", "GIT_COMMITTER_DATE": f"@{when} +0000"}
    git(root, "add", "-A")
    subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-q",
            "-m",
            message,
        ],
        check=True,
        env=env,
        capture_output=True,
    )


def first_version(text: str) -> str:
    """The plan as it was at version 1: draft, before its approval line."""
    return text.replace("status: approved", "status: draft").replace("version: 2", "version: 1").replace(APPROVAL, "")


def test_each_committed_version_of_a_plan_is_a_record_oldest_first(handoff: Path, run_git: Git) -> None:
    git = run_git
    current = (handoff / PLAN).read_text()
    (handoff / PLAN).write_text(first_version(current))
    git(handoff, "init", "-q", "-b", "main")
    commit(git, handoff, "plan v1", 1_794_000_000)
    (handoff / PLAN).write_text(current)
    commit(git, handoff, "plan v2", 1_794_100_000)

    plan = plan_import(handoff)
    versions = [r for r in plan.records if r.source_id == "plan:P-iabc00eeeeee"]
    head = git(handoff, "rev-parse", "HEAD").strip()
    assert [(r.source_version, r.payload["status"]) for r in versions] == [(1, "draft"), (2, "approved")]
    assert versions[1].source_commit == head
    assert versions[0].source_commit not in (None, head)
    assert plan.source_commit == head


def test_an_unversioned_file_takes_the_time_of_its_last_commit_as_its_version(committed: Path, run_git: Git) -> None:
    git = run_git
    repo = HandoffRepository(committed)
    when = int(git(committed, "log", "-1", "--format=%ct").strip())
    note = next(r for r in plan_import(committed).records if r.source_id == "note:globex/billing")
    assert note.source_version == when == repo.changed_at("projects/globex/billing.md")


def test_reading_the_same_repository_twice_gives_the_same_records(committed: Path) -> None:
    """AC-116 (in part: no 0 new, 0 changed report): A second import changes nothing."""
    first = [r.wire() for r in plan_import(committed).records]
    second = [r.wire() for r in plan_import(committed).records]
    assert first == second


def test_the_repository_is_named_by_its_first_commit_not_its_path(committed: Path, tmp_path: Path) -> None:
    moved = tmp_path / "elsewhere"
    committed.rename(moved)
    assert HandoffRepository(moved).fingerprint() == plan_import(moved).source_ref
    assert str(tmp_path) not in plan_import(moved).source_ref


def test_without_git_no_record_names_a_commit(handoff: Path) -> None:
    plan = plan_import(handoff)
    assert plan.source_commit is None
    assert {r.source_commit for r in plan.records} == {None}
