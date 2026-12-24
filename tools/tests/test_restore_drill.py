"""tools/restore_drill.py without Docker: the scaled data set, the WAL segments a restore replays, the recovery
settings, how the state verification narrows a family too large for one walk, the verdict against NFR-5's targets
and the state, the extrapolation to one year, and what ``main`` reports. A real run against PostgreSQL 17 is in the
tool's docstring."""

from __future__ import annotations

import json
import secrets
import sys
import uuid
from pathlib import Path

import pytest

from tools import restore_drill
from tools.restore_drill import (
    COMPOSE_FILE,
    DATA_SET,
    NO_PROJECT,
    STATE_FAMILIES,
    Auditor,
    DrillError,
    Measurements,
    RestoredProjects,
    StateCheck,
    TooLargeError,
    check_state,
    postgres_image,
    recovery_settings,
    run,
    scaled_data_set,
    segments,
    verdict,
    year_estimate,
)

SEGMENT_A, SEGMENT_B, SEGMENT_C = "000000010000000000000009", "00000001000000000000000A", "00000001000000000000000B"


def passing() -> Measurements:
    measured = Measurements(
        0.1,
        database_bytes=600_000_000,
        journal_bytes=360_000_000,
        journal_entries=250_000,
        acknowledged=600,
        acknowledged_at=1_000.0,
        restored_acknowledged=350,
        restored_rows=350,
        restored_at=950.0,
        replayed_wal_bytes=64 * 1024 * 1024,
    )
    measured.phases.update({"lose the host": 0.5, "copy the backup": 2.5, "replay": 0.8, "verify": 0.4})
    measured.journal.update(
        source_entries=250_000,
        source_digest=42,
        restored_entries=250_000,
        restored_digest=42,
        broken_links=0,
        seq_gaps=0,
        stale_heads=0,
    )
    measured.state = [StateCheck(ORG, family, None, True, 100, 9_000) for family in STATE_FAMILIES]
    return measured


ORG = "0193f000-0000-7000-8000-00000000000a"
PROJECTS = ("0193f000-0000-7000-8000-0000000000p1", "0193f000-0000-7000-8000-0000000000p2")


def agreeing(family: str, checked: int = 10) -> dict[str, object]:
    return {"agree": True, "position": 9_000, "checked": {family: checked}, "difference": None, "entry": "jre_1"}


def test_the_scaled_data_set_multiplies_the_row_counts_and_keeps_its_joins_consistent() -> None:
    original = DATA_SET.read_text(encoding="utf-8")
    scaled = scaled_data_set(original, 0.1)
    assert "generate_series(1, 250000) g) x" in scaled  # the journal entries: 2,500,000 at scale 1
    assert "generate_series(1, 12000) g) x" in scaled  # the ended sessions
    assert "(g % 12000)" in scaled  # the terminal claims rotate over the ended sessions there are
    assert "g <= 2000 THEN 1" in scaled  # the monorepo's share of the 5,000 live claims
    assert "generate_series(1, 300) g" in scaled  # counts under 1,000 stay: the 300 live sessions
    assert "2500000" not in scaled
    assert scaled_data_set(original, 1.0) == original


def test_scaling_refuses_a_data_set_that_no_longer_has_what_it_scales() -> None:
    with pytest.raises(DrillError, match="g <= "):
        scaled_data_set("SELECT g FROM generate_series(1, 5000) g WHERE (g % 120000) = 0", 0.5)


@pytest.mark.parametrize("scale", [0.0, -0.1, 1.5])
def test_scaling_refuses_a_scale_outside_zero_to_one(scale: float) -> None:
    with pytest.raises(ValueError, match="scale"):
        scaled_data_set(DATA_SET.read_text(encoding="utf-8"), scale)


def test_segments_keep_wal_files_only_and_cut_at_the_backup_start() -> None:
    names = [SEGMENT_C, "00000002.history", f"{SEGMENT_B}.partial", SEGMENT_A, SEGMENT_B, "archive_status"]
    assert segments(names) == [SEGMENT_A, SEGMENT_B, SEGMENT_C]
    assert segments(names, start=SEGMENT_B) == [SEGMENT_B, SEGMENT_C]  # the start segment is replayed
    assert segments(names, before=SEGMENT_B) == [SEGMENT_A]  # and is never dropped


def test_recovery_settings_fetch_every_segment_from_the_archive() -> None:
    assert recovery_settings("/wal-archive") == (
        "restore_command = 'cp /wal-archive/%f %p'\nrecovery_target_timeline = 'latest'\n"
    )


def test_the_image_is_the_stacks_pinned_postgresql() -> None:
    image = postgres_image(COMPOSE_FILE.read_text(encoding="utf-8"))
    assert image.startswith("postgres:17.")
    assert "@sha256:" in image
    with pytest.raises(DrillError, match="pinned by digest"):
        postgres_image("services:\n  postgres:\n    image: postgres:17\n")


def test_rpo_is_the_time_between_the_last_acknowledged_and_the_last_restored_commit() -> None:
    measured = passing()
    assert measured.rpo_seconds == 50.0
    assert measured.lost_commits == 250
    measured.restored_at = 1_000.2  # an unacknowledged commit in flight at the crash made it: nothing was lost
    assert measured.rpo_seconds == 0.0


def test_rto_runs_from_the_crash_to_the_verified_restore() -> None:
    measured = passing()
    assert measured.rto_seconds == pytest.approx(0.5 + 2.5 + 0.8 + 0.4)
    measured.phases["verify state"] = 3.0
    assert measured.rto_seconds == pytest.approx(0.5 + 2.5 + 0.8 + 0.4 + 3.0)


async def test_a_family_too_large_for_one_walk_is_verified_one_project_at_a_time() -> None:
    asked: list[tuple[str, str | None]] = []

    async def verify(auditor: Auditor, family: str, project_id: str | None) -> dict[str, object]:
        asked.append((family, project_id))
        if family == "claims" and project_id is None:
            raise TooLargeError("claims")
        return agreeing(family)

    checks, unfinished = await check_state([Auditor(ORG, "member", False, PROJECTS)], verify)
    assert (
        asked
        == [
            ("claims", None),
            ("claims", PROJECTS[0]),
            ("claims", PROJECTS[1]),
            ("claims", "00000000-0000-0000-0000-000000000000"),  # then the claims of no project, as the nightly job
            *((family, None) for family in STATE_FAMILIES[1:]),
        ]
    )
    assert [(check.family, check.project_id) for check in checks] == asked[1:]
    assert unfinished == []


async def test_the_subjects_of_no_project_still_too_large_are_reported_unfinished() -> None:
    async def verify(auditor: Auditor, family: str, project_id: str | None) -> dict[str, object]:
        if family == "runs" and project_id in (None, NO_PROJECT):
            raise TooLargeError("runs")
        return agreeing(family)

    measured = passing()
    measured.state, measured.state_unfinished = await check_state([Auditor(ORG, "member", True, PROJECTS)], verify)
    assert measured.state_unfinished == [f"runs of the subjects of no project of organization {ORG}"]
    assert [check.project_id for check in measured.state if check.family == "runs"] == list(PROJECTS)


def test_no_project_is_the_servers_walk_of_the_subjects_of_no_project() -> None:
    from baton_server.journal.domain.state import NO_PROJECT as SERVER_NO_PROJECT

    assert uuid.UUID(NO_PROJECT) == SERVER_NO_PROJECT


async def test_a_project_still_too_large_is_reported_unfinished_and_fails_the_drill() -> None:
    async def verify(auditor: Auditor, family: str, project_id: str | None) -> dict[str, object]:
        if family == "runs" and project_id in (None, PROJECTS[1]):
            raise TooLargeError("runs")
        return agreeing(family)

    measured = passing()
    measured.state, measured.state_unfinished = await check_state([Auditor(ORG, "member", True, PROJECTS)], verify)
    assert measured.state_unfinished == [f"runs of project {PROJECTS[1]}"]
    assert verdict(measured, {"rto_seconds": 10.0}) == [
        "the state could not be verified within the 20-second budget even one project at a time: "
        f"runs of project {PROJECTS[1]}"
    ]


async def test_a_difference_fails_the_drill_with_its_place_but_not_its_values() -> None:
    async def verify(auditor: Auditor, family: str, project_id: str | None) -> dict[str, object]:
        if family != "work_items":
            return agreeing(family)
        found = {
            "family": "work_items",
            "subject": "itm_01",
            "field": "state",
            "journal_value": "done",
            "state_value": "open",
            "missing_in": None,
            "journal_position": 812,
        }
        return {"agree": False, "position": 9_000, "checked": {family: 4}, "difference": found, "entry": "jre_2"}

    measured = passing()
    measured.state, _ = await check_state([Auditor(ORG, "member", False)], verify)
    (disagreeing,) = [check for check in measured.state if not check.agree]
    assert disagreeing.difference == {
        "family": "work_items",
        "subject": "itm_01",
        "field": "state",
        "missing_in": None,
        "journal_position": 812,
    }
    assert verdict(measured, {"rto_seconds": 10.0}) == [
        "the restored state disagrees with its journal in 1 of 4 verifications; the first: work_items itm_01 field "
        "state (missing in None, journal position 812)"
    ]


def test_the_drill_verifies_as_an_auditor_or_admin_and_refuses_an_organization_with_neither(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other = "0193f000-0000-7000-8000-00000000000b"
    answers = {
        restore_drill.PROJECTS: f"{ORG}|{PROJECTS[0]}\n{ORG}|{PROJECTS[1]}",
        restore_drill.AUDITORS: f"{ORG}|member-1|auditor\n{other}|member-2|admin",
    }

    def restored_sql(sql: str, **_: object) -> str:
        return answers[sql]

    monkeypatch.setattr(restore_drill, "restored_sql", restored_sql)
    assert restore_drill.auditors() == [Auditor(ORG, "member-1", False, PROJECTS), Auditor(other, "member-2", True)]

    answers[restore_drill.AUDITORS] = f"{ORG}|member-1|auditor\n{other}|"
    with pytest.raises(DrillError, match=f"organization {other} of the restored database has no active auditor"):
        restore_drill.auditors()


def test_a_restore_whose_state_was_not_verified_fails() -> None:
    measured = passing()
    measured.state = []
    assert verdict(measured, {"rto_seconds": 10.0}) == ["the restored state was not verified"]


def test_a_drill_that_meets_both_targets_passes() -> None:
    measured = passing()
    assert verdict(measured, year_estimate(measured)) == []


def test_a_recovery_point_over_five_minutes_fails() -> None:
    measured = passing()
    measured.restored_at = measured.acknowledged_at - 301
    assert verdict(measured, year_estimate(measured)) == ["RPO 301 s is above 300 s"]


def test_a_recovery_time_over_an_hour_fails() -> None:
    measured = passing()
    measured.phases["replay"] = 3_600.0
    failures = verdict(measured, {"rto_seconds": 10.0})
    assert failures == ["RTO 3603 s is above 3600 s"]  # 0.5 + 2.5 + 3,600 + 0.4


def test_an_extrapolated_recovery_time_over_an_hour_fails() -> None:
    measured = passing()
    assert verdict(measured, {"rto_seconds": 3_601.0}) == [
        "RTO for one year at the NFR-6 rate, 3601 s, is above the target"
    ]


def test_a_restored_journal_that_differs_from_the_source_fails() -> None:
    measured = passing()
    measured.journal["restored_digest"] = 43
    assert verdict(measured, {"rto_seconds": 10.0}) == ["the restored journal differs from the source's"]


def test_a_restored_journal_that_does_not_link_fails() -> None:
    measured = passing()
    measured.journal["broken_links"] = 1
    (failure,) = verdict(measured, {"rto_seconds": 10.0})
    assert failure.startswith("the restored journal does not link: 1 broken links")


def test_a_missing_commit_before_the_last_restored_one_fails() -> None:
    measured = passing()
    measured.restored_rows = 349
    assert verdict(measured, {"rto_seconds": 10.0}) == [
        "the restored acknowledgements have holes: a commit before the last one restored is missing"
    ]


def test_the_year_estimate_scales_the_journal_to_thirty_million_entries() -> None:
    measured = Measurements(
        0.5, database_bytes=1_000, journal_bytes=400, journal_entries=1_000, replayed_wal_bytes=1_000
    )
    measured.phases.update(
        {"lose the host": 0.5, "copy the backup": 1.0, "replay": 2.0, "verify": 1.0, "verify state": 0.1}
    )
    estimate = year_estimate(measured)
    # Worked by hand: 600 bytes outside the journal at half scale, 400 journal bytes for 1,250,000 entries times 12.
    assert estimate["database_bytes"] == pytest.approx(1_200 + 9_600)
    assert estimate["copy_seconds"] == pytest.approx(10.8)  # at 1,000 bytes a second
    assert estimate["replay_seconds"] == pytest.approx(82_191 * 16_384 / 500)  # one day of WAL at 500 bytes a second
    assert estimate["verify_seconds"] == pytest.approx(30_000)  # 30 million entries at 1,000 a second
    assert estimate["state_seconds"] == pytest.approx(3_000)  # 30 million entries at 10,000 a second
    assert estimate["rto_seconds"] == pytest.approx(0.5 + 10.8 + 82_191 * 16_384 / 500 + 30_000 + 3_000)


def test_main_reports_a_drill_that_could_not_run_and_still_cleans_up(monkeypatch: pytest.MonkeyPatch) -> None:
    removed: list[bool] = []

    def cannot_run(scale: float, write_seconds: float, say: object) -> Measurements:
        raise DrillError("Docker has 1.0 GB free")

    monkeypatch.setattr(restore_drill, "drill", cannot_run)
    monkeypatch.setattr(restore_drill, "remove_everything", lambda: removed.append(True))
    assert restore_drill.main([]) == 2
    assert removed == [True]


def test_main_writes_the_evidence_and_exits_by_the_verdict(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    measured = passing()

    def drilled(scale: float, write_seconds: float, say: object) -> Measurements:
        return measured

    monkeypatch.setattr(restore_drill, "drill", drilled)
    monkeypatch.setattr(restore_drill, "remove_everything", lambda: None)
    evidence = tmp_path / "drill.json"
    assert restore_drill.main(["--evidence", str(evidence)]) == 0
    written = json.loads(evidence.read_text(encoding="utf-8"))
    assert (written["rpo_seconds"], written["lost_commits"], written["failures"]) == (50.0, 250, [])
    assert [check["family"] for check in written["state"]] == list(STATE_FAMILIES)

    measured.restored_at = measured.acknowledged_at - 400
    assert restore_drill.main([]) == 1


@pytest.mark.parametrize("seconds", ["59.9", "30", "0"])
def test_main_refuses_a_write_window_shorter_than_the_archive_timeout_before_it_starts_anything(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], seconds: str
) -> None:
    """Under 60 s (``archive_timeout``) the crash comes before the first archive switch, so no acknowledged commit
    reaches the archive and the recovery point would read as the epoch."""
    started: list[str] = []

    def drilled(scale: float, write_seconds: float, say: object) -> Measurements:
        started.append("drill")
        return passing()

    monkeypatch.setattr(restore_drill, "drill", drilled)
    monkeypatch.setattr(restore_drill, "remove_everything", lambda: started.append("cleanup"))

    with pytest.raises(SystemExit) as refused:
        restore_drill.main(["--write-seconds", seconds])

    assert refused.value.code == 2
    assert started == []
    assert "--write-seconds must be at least 60" in capsys.readouterr().err


def test_main_takes_a_write_window_of_the_archive_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    windows: list[float] = []

    def drilled(scale: float, write_seconds: float, say: object) -> Measurements:
        windows.append(write_seconds)
        return passing()

    monkeypatch.setattr(restore_drill, "drill", drilled)
    monkeypatch.setattr(restore_drill, "remove_everything", lambda: None)
    assert restore_drill.main(["--write-seconds", "60"]) == 0
    assert windows == [60.0]


def test_a_failing_command_never_shows_the_password_it_was_given() -> None:
    secret = secrets.token_hex(8)
    echo = "import os, sys; sys.exit('could not connect: baton_owner:' + os.environ['DRILL_PASSWORD'] + '@127.0.0.1')"
    with pytest.raises(DrillError) as raised:
        run([sys.executable, "-c", echo], env={"DRILL_PASSWORD": secret}, hidden=(secret,))
    assert secret not in str(raised.value)
    assert "could not connect: baton_owner:…@127.0.0.1" in str(raised.value)


async def test_the_verifiers_project_directory_answers_each_auditor_the_projects_of_their_own_organization() -> None:
    first, second = str(uuid.uuid4()), str(uuid.uuid4())
    research, sales = str(uuid.uuid4()), str(uuid.uuid4())
    directory = RestoredProjects([Auditor(first, "ida", False, (research,)), Auditor(second, "ben", True, (sales,))])

    class Caller:
        org_id = uuid.UUID(first)

    assert await directory.visible_projects(Caller()) == frozenset({uuid.UUID(research), uuid.UUID(NO_PROJECT)})
