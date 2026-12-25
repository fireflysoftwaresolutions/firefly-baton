"""Progress runs, steps and playbooks from the CLI (R28, R45, R49), against the contract-checked server."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from baton_cli_testing import golden
from baton_cli_testing.cli import MEMBER, PROJECT, SESSION, Baton, git_folder, signed_in

from baton_cli.context import CommandError

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

RUN = "run_01jfb0q4z6x8n2m4k6h8g0f2d4"
STEP = "stp_01jfb0q4z6x8n2m4k6h8g0f2d4"


def steps_of(plan: str) -> list[dict[str, object]]:
    from baton_cli.runs import steps_of as parse

    return parse(plan)


def minutes(text: str) -> int:
    from baton_cli.runs import minutes as parse

    return parse(text)


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    api.answer("resolveProject", {"project": {"id": PROJECT, "key": "acme/market-study"}, "coordinated": True})
    return signed_in(sandbox, api.origin, git_folder(tmp_path / "market-study")).in_agent_session()


def test_a_plan_of_steps_is_written_as_devkit_writes_it() -> None:
    steps = steps_of("sources=1h; draft=1h30m after sources; review=20m after draft, sources")

    assert steps == [
        {"name": "sources", "estimate_minutes": 60},
        {"name": "draft", "estimate_minutes": 90, "depends_on": [1]},
        {"name": "review", "estimate_minutes": 20, "depends_on": [2, 1]},
    ]


@pytest.mark.parametrize(
    ("plan", "says"),
    [("draft=1h after sources", "no earlier step named sources"), ("=30m", "needs a name"), ("a=soon", "duration")],
)
def test_a_plan_that_names_a_missing_step_or_a_bad_duration_is_refused(plan: str, says: str) -> None:
    with pytest.raises(CommandError, match=says):
        steps_of(plan)


def test_durations_are_minutes_hours_or_both() -> None:
    assert [minutes(text) for text in ("45m", "2h", "1h30m")] == [45, 120, 90]


def test_a_run_starts_in_the_current_session_with_its_plan(baton: Baton, api: ApiServer) -> None:
    api.answer(
        "startRun",
        {
            "id": RUN,
            "goal": {"text": "EU heat pump brief"},
            "steps": [{"id": STEP, "number": 1, "name": "sources", "state": "pending", "estimate_minutes": 60}],
        },
    )

    code, out, _ = baton(
        "run", "start", "EU heat pump brief", "--steps", "sources=1h; draft=2h after sources", "--estimate", "3h"
    )

    assert code == 0
    assert api.calls("startRun")[0].body == {
        "goal": "EU heat pump brief",
        "mode": "auto",
        "estimate_minutes": 180,
        "steps": [
            {"name": "sources", "estimate_minutes": 60},
            {"name": "draft", "estimate_minutes": 120, "depends_on": [1]},
        ],
        "project": PROJECT,
        "session": SESSION,
    }
    assert out.startswith(f"Started {RUN}: EU heat pump brief\n")


CALIBRATED = {"project": PROJECT, "kind_of_work": "desk-research", "runs_counted": 20}


@pytest.mark.parametrize(
    ("calibration", "line"),
    [
        (
            {**CALIBRATED, "median_ratio": 1.4, "suggested_minutes": 84},
            "Runs like this took 1.4 times their estimates (last full block of 20 runs); suggested estimate: 84 min.",
        ),
        (
            {**CALIBRATED, "median_ratio": None, "suggested_minutes": None, "suppressed": "fewer than 3 people"},
            "Calibration hidden: fewer than 3 people ran this kind of work.",
        ),
        ({**CALIBRATED, "runs_counted": 0, "median_ratio": None, "suggested_minutes": None}, None),
    ],
)
def test_a_started_run_prints_its_calibration_on_the_line_after_the_run(
    baton: Baton, api: ApiServer, calibration: dict[str, object], line: str | None
) -> None:
    """AC-109 (contracts/hooks.md): the ratio and the estimate it suggests, a figure hidden under 3 people said as
    such, and nothing before a first block of 20 runs finished."""
    api.answer(
        "startRun",
        {
            "id": RUN,
            "goal": {"text": "EU heat pump brief"},
            "estimate_minutes": 60,
            "calibration": calibration,
            "steps": [{"id": STEP, "number": 1, "name": "sources", "state": "pending", "estimate_minutes": 60}],
        },
    )

    code, out, _ = baton("run", "start", "EU heat pump brief", "--kind", "desk-research", "--estimate", "1h")

    assert code == 0
    lines = out.splitlines()
    assert lines[0] == f"Started {RUN}: EU heat pump brief"
    if line is None:
        assert not any("estimates" in found or "Calibration" in found for found in lines)
    else:
        assert lines[1] == line


def test_a_started_playbook_prints_its_calibration_without_a_suggestion(baton: Baton, api: ApiServer) -> None:
    """A playbook run has no estimate, so its calibration suggests none (contracts/hooks.md)."""
    api.answer(
        "listPlaybooks",
        {"items": [{"namespace": "baton", "name": "market-research", "version": 1, "title": "Market research"}]},
    )
    calibration = {**CALIBRATED, "kind_of_work": "market-research", "median_ratio": 1.25, "suggested_minutes": None}
    api.answer("startPlaybookRun", {"id": RUN, "calibration": calibration, "steps": []})

    code, out, _ = baton("playbook", "start", "market-research", "--project", "acme/market-study")

    assert code == 0
    assert out.splitlines()[:2] == [
        f"Started {RUN} from baton/market-research.",
        "Runs like this took 1.25 times their estimates (last full block of 20 runs).",
    ]


def test_the_run_shows_progress_and_every_step(baton: Baton, api: ApiServer) -> None:
    api.answer(
        "getRun",
        {
            "id": RUN,
            "state": "running",
            "mode": "auto",
            "goal": {"text": "EU heat pump brief"},
            "estimate_minutes": 180,
            "progress": {
                "done": 1,
                "counted": 3,
                "skipped": 0,
                "running": [2],
                "active_minutes": 75.4,
                "eta_low_minutes": 60,
                "eta_high_minutes": 95,
            },
            "steps": [
                {
                    "id": STEP,
                    "number": 1,
                    "name": "sources",
                    "state": "done",
                    "estimate_minutes": 60,
                    "assignee": {
                        "kind": "person",
                        "member": {"id": MEMBER, "display_name": "Ana Ruiz"},
                        "team": None,
                        "agent": None,
                    },
                },
                {
                    "id": "stp_01jfb0q4z6x8n2m4k6h8g0f2d5",
                    "number": 2,
                    "name": "draft",
                    "state": "running",
                    "estimate_minutes": 120,
                },
            ],
        },
    )

    code, out, _ = baton("run", "show", RUN)

    assert code == 0
    golden.check("run-show", out)


def test_a_run_ended_with_a_reason_before_its_steps_closed_is_listed_by_state_ended_and_reads_ended(
    baton: Baton, api: ApiServer
) -> None:
    api.answer(
        "listRuns",
        {
            "items": [
                {
                    "id": RUN,
                    "state": "ended",
                    "goal": {"text": "EU heat pump brief"},
                    "progress": {"done": 1, "counted": 3, "skipped": 0, "running": [], "active_minutes": 40},
                    "end_reason": {"text": "The client moved the brief to the second quarter."},
                }
            ],
            "next_cursor": None,
        },
    )

    code, out, _ = baton("run", "ls", "--state", "ended")

    assert code == 0
    assert api.calls("listRuns")[0].path == "/v1/runs?state=ended"
    assert out == f"{RUN}  ended  1 of 3 steps · now none · 40m active  EU heat pump brief\n"


def test_a_run_ended_with_a_reason_shows_who_ended_it_and_why(baton: Baton, api: ApiServer) -> None:
    ana = {"id": MEMBER, "display_name": "Ana Ruiz"}
    api.answer(
        "getRun",
        {
            "id": RUN,
            "state": "ended",
            "mode": "auto",
            "goal": {"text": "EU heat pump brief"},
            "progress": {"done": 1, "counted": 3, "skipped": 0, "running": [], "active_minutes": 40},
            "steps": [],
            "ended_by": ana,
            "end_reason": {"text": "The client moved the brief to the second quarter.", "author": ana},
        },
    )

    code, out, _ = baton("run", "show", RUN)

    assert code == 0
    assert out == (
        f"{RUN}  ended  auto  EU heat pump brief\n"
        "1 of 3 steps · now none · 40m active\n"
        "Ended by Ana Ruiz: The client moved the brief to the second quarter.\n"
    )


def test_a_run_a_close_took_to_done_shows_who_ended_it_without_a_reason(baton: Baton, api: ApiServer) -> None:
    api.answer(
        "getRun",
        {
            "id": RUN,
            "state": "done",
            "mode": "auto",
            "goal": {"text": "EU heat pump brief"},
            "progress": {"done": 3, "counted": 3, "skipped": 0, "running": [], "active_minutes": 95},
            "steps": [],
            "ended_by": {"id": MEMBER, "display_name": "Ana Ruiz"},
            "end_reason": None,
        },
    )

    code, out, _ = baton("run", "show", RUN)

    assert code == 0
    assert out.splitlines()[-1] == "Ended by Ana Ruiz"


def test_a_step_closes_only_with_evidence_and_nothing_is_sent_without_it(baton: Baton, api: ApiServer) -> None:
    code, _, err = baton("step", "close", STEP)

    assert code == 2
    assert "only with evidence" in err
    assert api.requests == []


def test_a_step_seen_in_a_run_is_closed_without_searching_for_its_run(baton: Baton, api: ApiServer) -> None:
    step = {"id": STEP, "number": 1, "name": "sources", "state": "running", "version": 4}
    api.answer("getRun", {"id": RUN, "steps": [step]})
    api.answer("transitionStep", {**step, "state": "done"})
    baton("run", "show", RUN)

    code, out, _ = baton("step", "close", STEP, "--glyph", "✓", "--text", "12 sources read, 4 cited")

    assert code == 0
    assert api.calls("listRuns") == []
    assert api.calls("transitionStep")[0].path == f"/v1/runs/{RUN}/steps/{STEP}/transitions"
    assert api.calls("transitionStep")[0].body == {
        "event": "close",
        "glyph": "✓",
        "text": "12 sources read, 4 cited",
        "base_version": 4,
    }
    assert out == "Step 1 (sources) is done.\n"


def test_a_step_is_reassigned_to_a_person_named_by_id_with_the_reason(baton: Baton, api: ApiServer) -> None:
    step = {"id": STEP, "number": 2, "name": "draft", "state": "pending", "version": 3}
    api.answer("getRun", {"id": RUN, "steps": [step]})
    api.answer(
        "reassignStep",
        {
            **step,
            "assignee": {
                "kind": "person",
                "member": {"id": MEMBER, "display_name": "Ana Ruiz"},
                "team": None,
                "agent": None,
            },
        },
    )

    code, out, _ = baton("step", "reassign", f"{RUN}/{STEP}", "--to", MEMBER, "--reason", "Ana wrote chapter 1")

    assert code == 0
    assert api.calls("reassignStep")[0].body == {
        "assignee_member": MEMBER,
        "reason": "Ana wrote chapter 1",
        "base_version": 3,
    }
    assert out == "Step 2 (draft) is now held by Ana Ruiz.\n"


def test_a_playbook_named_without_its_namespace_starts_from_the_organizations_version(
    baton: Baton, api: ApiServer
) -> None:
    api.answer(
        "listPlaybooks",
        {
            "items": [
                {"namespace": "baton", "name": "market-research", "version": 1, "title": "Market research", "steps": 4},
                {
                    "namespace": "org",
                    "name": "market-research",
                    "version": 3,
                    "title": "Market research (Acme)",
                    "steps": 5,
                },
            ]
        },
    )
    api.answer("startPlaybookRun", {"id": RUN, "steps": []})

    code, _, _ = baton(
        "playbook",
        "start",
        "market-research",
        "--project",
        "acme/market-study",
        "--title",
        "EU heat pumps",
        "--input",
        "region=EU",
        "--assign",
        f"sources={MEMBER}",
    )

    sent = api.calls("startPlaybookRun")[0]
    assert code == 0
    assert sent.path == "/v1/playbooks/org/market-research:start"
    assert sent.body == {
        "project": PROJECT,
        "session": SESSION,
        "mode": "auto",
        "title": "EU heat pumps",
        "inputs": {"region": "EU"},
        "assignments": {"sources": {"member": MEMBER}},
    }
