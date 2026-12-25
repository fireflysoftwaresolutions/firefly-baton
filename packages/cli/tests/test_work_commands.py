"""Plans, who does what, take requests, the board and the item lifecycle from the CLI (ADR 0044, ADR 0045, R26, R54
to R57), against the contract-checked server: what each command sends, what it prints, and its exit code."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from baton_cli_testing import golden
from baton_cli_testing.cli import MEMBER, PROJECT, Baton, git_folder, signed_in

from baton_cli.hook.buffer import OutageBuffer

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

PLAN = "P-ii8hy6i0cnzb"
ITEM = "DOC-4d2kq8m1x0ab"
STEP = "stp_01jfb0q4z6x8n2m4k6h8g0f2d4"
RUN = "run_01jfb0q4z6x8n2m4k6h8g0f2d4"
ANA = {"id": MEMBER, "display_name": "Ana Ruiz"}
BEN = {"id": "mbr_01jfb0q4z6x8n2m4k6h8g0fben", "display_name": "Ben Ortiz"}


def person(member: dict[str, str]) -> dict[str, Any]:
    return {"kind": "person", "member": member, "team": None, "agent": None}


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    api.answer("resolveProject", {"project": {"id": PROJECT, "key": "acme/market-study"}, "coordinated": True})
    return signed_in(sandbox, api.origin, git_folder(tmp_path / "market-study"))


def unit(number: int, title: str, state: str, responsible: dict[str, Any] | None, **extra: Any) -> dict[str, Any]:
    return {
        "unit": f"item:DOC-4d2kq8m1x0a{number}",
        "kind": "item",
        "id": f"DOC-4d2kq8m1x0a{number}",
        "title": title,
        "state": state,
        "responsible": responsible,
        "accountable": ANA,
        **extra,
    }


def test_plan_work_prints_who_does_what_and_the_totals(baton: Baton, api: ApiServer) -> None:
    api.answer(
        "getPlanWork",
        {
            "plan": {"id": PLAN, "title": "EU heat pump market brief", "owner": ANA},
            "units": [
                unit(1, "Collect 2026 subsidy tables", "in_progress", person(BEN), due_date="2027-01-08"),
                unit(2, "Survey installers", "ready", None),
            ],
            "totals": {
                "by_state": {"ready": 1, "in_progress": 1},
                "unassigned": 1,
                "overdue": 0,
                "blocked": 0,
                "take_requests_waiting": 1,
                "load": [],
            },
        },
    )

    code, out, err = baton("plan", "work", PLAN)

    assert (code, err) == (0, "")
    golden.check("plan-work", out)
    assert api.calls("getPlanWork")[0].path == f"/v1/plans/{PLAN}/work"


def test_plan_work_with_markdown_prints_batons_own_text_for_a_handoff_note(baton: Baton, api: ApiServer) -> None:
    api.answer("getPlanWork", "# Who does what: EU heat pump market brief\n", raw=True)

    code, out, _ = baton("plan", "work", PLAN, "--markdown", "--as-of", "2026-12-20T17:00:00Z")

    assert code == 0
    assert out == "# Who does what: EU heat pump market brief\n"
    assert "format=markdown" in api.calls("getPlanWork")[0].path
    assert "as_of=2026-12-20T17%3A00%3A00Z" in api.calls("getPlanWork")[0].path


def test_a_read_of_a_past_moment_says_on_stderr_which_journal_position_and_time_it_answered(
    baton: Baton, api: ApiServer
) -> None:
    moment = {"Baton-Journal-Position": "1198207", "Baton-As-Of": "2026-12-20T16:59:58Z"}
    api.answer("getPlanWork", "# Who does what: EU heat pump market brief\n", raw=True, headers=moment)

    code, out, err = baton("plan", "work", PLAN, "--markdown", "--as-of", "2026-12-20T17:00:00Z")

    assert code == 0
    assert out == "# Who does what: EU heat pump market brief\n"
    assert err == "baton: as of journal position 1198207, committed at 2026-12-20T16:59:58Z\n"


def test_a_current_read_says_nothing_of_its_journal_position(baton: Baton, api: ApiServer) -> None:
    api.answer("getPlanWork", "# Who does what\n", raw=True, headers={"Baton-Journal-Position": "1204330"})

    code, out, err = baton("plan", "work", PLAN, "--markdown")

    assert (code, out, err) == (0, "# Who does what\n", "")


def test_plan_approve_names_the_version_the_person_read(baton: Baton, api: ApiServer) -> None:
    api.answer("approvePlan", {"id": PLAN, "title": "EU heat pump market brief", "state": "approved", "version": 4})

    code, out, _ = baton("plan", "approve", PLAN, "--version", "3")

    assert code == 0
    assert api.calls("approvePlan")[0].body == {"version": 3}
    assert out == f"Approved version 3 of {PLAN} (EU heat pump market brief).\n"


def test_plan_revise_sends_the_file_against_the_current_version(baton: Baton, api: ApiServer, tmp_path: Path) -> None:
    body = tmp_path / "brief v2.md"
    body.write_text("# Brief\n\nR1 Cover Germany and Spain.\n", encoding="utf-8")
    api.answer("getPlan", {"id": PLAN, "version": 4, "state": "approved"})
    api.answer("revisePlan", {"id": PLAN, "version": 5, "state": "draft"})

    code, out, _ = baton("plan", "revise", PLAN, "--file", str(body), "--reason", "adds Spain to the scope")

    sent = api.calls("revisePlan")[0]
    assert code == 0
    assert sent.headers["if-match"] == '"4"'
    assert sent.body == {"body": "# Brief\n\nR1 Cover Germany and Spain.\n", "reason": "adds Spain to the scope"}
    assert "goes back to draft" in out


def test_plan_distribute_previews_without_a_change_and_applies_the_previews_basis(baton: Baton, api: ApiServer) -> None:
    proposal = {
        "unit": unit(2, "Survey installers", "ready", None),
        "current": None,
        "proposed": person(BEN),
        "why": "has research; free capacity 3",
        "offered": True,
        "candidates": [],
    }
    preview = api.answer(
        "previewDistribution",
        {"plan": PLAN, "units": [proposal], "remaining": 0, "message": None, "can_apply": True},
    )
    api.answer(
        "applyDistribution",
        {"applied": 1, "units": [], "warnings": [{"code": "over_capacity", "text": "Ana Ruiz has 6 of 5."}]},
    )

    code, out, _ = baton("plan", "distribute", PLAN, "--by", "capability,load")

    assert code == 0
    assert "Ben Ortiz" in out
    assert "Nothing changed" in out
    assert api.calls("applyDistribution") == []

    code, out, _ = baton(
        "plan",
        "distribute",
        PLAN,
        "--by",
        "capability,load",
        "--set",
        f"DOC-4d2kq8m1x0a2={MEMBER}",
        "--apply",
        "--reason",
        "first split of the brief",
    )

    applied = api.calls("applyDistribution")[0].body
    assert code == 0
    assert applied["basis"] == preview["basis"]
    assert applied["changes"] == [{"unit": "item:DOC-4d2kq8m1x0a2", "responsible": {"member": MEMBER}}]
    assert out == f"Applied 1 assignments in {PLAN}.\nAna Ruiz has 6 of 5.\n"


def test_plan_distribute_refuses_as_of_since_a_preview_of_a_write_has_no_past_moment(
    baton: Baton, api: ApiServer, capsys: pytest.CaptureFixture[str]
) -> None:
    api.answer("previewDistribution", {"plan": PLAN, "units": [], "remaining": 0, "message": None, "can_apply": True})

    code, out, _ = baton("plan", "distribute", PLAN, "--by", "load", "--as-of", "1204330")

    assert code == 2
    assert out == ""
    assert "unrecognized arguments: --as-of 1204330" in capsys.readouterr().err  # argparse writes to sys.stderr
    assert api.calls("previewDistribution") == []


def test_work_assign_on_a_step_finds_its_run_once_and_sends_the_steps_version(baton: Baton, api: ApiServer) -> None:
    step = {"id": STEP, "number": 2, "name": "Draft chapter 2", "state": "pending", "version": 7}
    api.answer("listRuns", {"items": [{"id": RUN, "steps": [step]}], "next_cursor": None})
    api.answer("getRun", {"id": RUN, "steps": [step]})
    api.answer("assignStep", {"item": None, "step": {**step, "assignee": person(BEN)}, "warnings": []})

    first = baton("work", "assign", STEP, "--to", BEN["id"])
    second = baton("work", "assign", STEP, "--to", BEN["id"])

    assert first[0] == second[0] == 0
    assert [call.path for call in api.calls("listRuns")] == [f"/v1/runs?step={STEP}"]
    sent = api.calls("assignStep")[0]
    assert sent.path == f"/v1/runs/{RUN}/steps/{STEP}:assign"
    assert sent.headers["if-match"] == '"7"'
    assert sent.body == {"responsible": {"member": BEN["id"]}}
    assert first[1] == f"{STEP}: responsible Ben Ortiz.\n"


def test_work_take_says_who_has_the_request_and_who_was_passed_over(baton: Baton, api: ApiServer) -> None:
    """AC-305 (in part: Ben's words when he asks with baton work take): "Cara Diaz has your request. Lea Park is
    away until Jan 5.", the request id beside the unit."""
    api.answer(
        "takeItem",
        {
            "outcome": "requested",
            "unit": unit(2, "Survey installers", "ready", None),
            "request": {"id": "req_01jfb0q4z6x8n2m4k6h8g0f2d4", "kind": "take", "state": "open"},
            "decider": {"id": "mbr_01jfb0q4z6x8n2m4k6h8g0fcar", "display_name": "Cara Diaz"},
            "passed_over": [
                {
                    "member": {"id": "mbr_01jfb0q4z6x8n2m4k6h8g0fpar", "display_name": "Lea Park"},
                    "reason": "away",
                    "until": "2027-01-05",
                }
            ],
            "warnings": [],
        },
    )

    code, out, _ = baton("work", "take", "DOC-4d2kq8m1x0a2", "--note", "I have the survey data")

    assert code == 0
    assert api.calls("takeItem")[0].body == {"note": "I have the survey data"}
    golden.check("work-take-requested", out)


def test_a_change_to_someone_elses_work_from_an_agent_session_names_what_the_person_runs(
    baton: Baton, api: ApiServer
) -> None:
    baton.in_agent_session()
    api.answer("getItem", {"id": ITEM, "version": 2})
    api.problem(
        "assignItem",
        403,
        "person-required",
        detail="An agent may not change another person's work.",
        how={"console_path": f"/items/{ITEM}", "command": f"baton work assign {ITEM} --to ben@acme.example"},
    )

    code, out, err = baton("work", "assign", ITEM, "--to", BEN["id"])

    assert code == 2
    assert out == ""
    assert api.calls("assignItem")[0].headers["authorization"] == "Bearer btn_ses_secret"
    assert f"open {baton.origin}/items/{ITEM}" in err
    assert f"`baton work assign {ITEM} --to ben@acme.example` in your own terminal" in err


@pytest.mark.parametrize(
    "arguments",
    [
        ("work", "assign", ITEM, "--to", MEMBER),
        ("work", "take", ITEM),
        ("board", "move", ITEM, "--event", "start"),
        ("task", "renew", ITEM),
        ("plan", "distribute", PLAN, "--by", "load", "--apply", "--reason", "first split of the brief"),
    ],
)
def test_assignments_and_moves_change_nothing_and_exit_5_while_baton_is_unreachable(
    sandbox: dict[str, str], tmp_path: Path, arguments: tuple[str, ...]
) -> None:
    """AC-334: Nothing about who does what is buffered while baton is unreachable."""
    baton = signed_in(sandbox, "http://127.0.0.1:9", git_folder(tmp_path / "study"))

    code, out, err = baton(*arguments)

    assert (code, out) == (5, "")
    assert err.startswith("baton is unreachable; nothing changed.")
    assert OutageBuffer(baton.data, "org_01jfb0q4z6x8n2m4k6h8g0f2d4").pending(now=0) == []


def test_the_board_prints_its_columns_with_limits_and_each_card(baton: Baton, api: ApiServer) -> None:
    card = {"id": ITEM, "title": "Collect 2026 subsidy tables", "state": "in_progress", "responsible": person(BEN)}
    api.answer(
        "getBoard",
        {
            "scope": {"kind": "project", "id": PROJECT, "label": "acme/market-study"},
            "by": "person",
            "columns": [
                {"state": "ready", "label": "Ready", "count": 1, "limit": None, "over_limit": False},
                {"state": "in_progress", "label": "In progress", "count": 4, "limit": 3, "over_limit": True},
            ],
            "lanes": [
                {
                    "key": "ben",
                    "kind": "person",
                    "label": "Ben Ortiz",
                    "holder": None,
                    "load": None,
                    "cells": [{"state": "in_progress", "cards": [card]}],
                }
            ],
        },
    )

    code, out, _ = baton("board", "--by", "person")

    assert code == 0
    golden.check("board", out)
    query = api.calls("getBoard")[0].path
    assert f"project={PROJECT}" in query
    assert "by=person" in query


def test_take_requests_waiting_for_you_are_the_default_and_an_empty_list_points_to_the_ones_you_sent(
    baton: Baton, api: ApiServer
) -> None:
    take = {"for": "person", "decider_basis": "accountable", "passed_over": []}
    waiting = [
        {
            "id": "req_01maesvsdve8s8wcwccqtmhvgn",
            "kind": "take",
            "state": "open",
            "from": {"member": BEN},
            "subject": f"item:{ITEM}",
            "take": {**take, "unit": f"item:{ITEM}"},
        },
        {
            "id": "req_01maesvsdve8s8wcwccqtmhvgp",
            "kind": "take",
            "state": "open",
            "from": {"member": BEN, "agent": {"id": "agt_01jfb0q4z6x8n2m4k6h8g0f2d4", "label": "survey bot"}},
            "subject": f"step:{STEP}",
            "take": {**take, "for": "agent", "unit": f"step:{STEP}"},
        },
        {"id": "req_01maesvsdve8s8wcwccqtmhvgq", "kind": "question", "state": "open", "from": {"member": BEN}},
    ]
    api.answer("listRequests", {"items": waiting, "next_cursor": None})
    api.answer("listRequests", {"items": [], "next_cursor": None})

    plain = baton("work", "requests")
    to_me = baton("work", "requests", "--to-me")

    assert plain[0] == 0
    golden.check("work-requests", plain[1])
    assert to_me == (
        0,
        "No take requests wait for your answer. The ones you sent: baton work requests --mine\n",
        "",
    )
    assert [call.path for call in api.calls("listRequests")] == ["/v1/requests?direction=received"] * 2


def test_a_step_no_visible_run_holds_exits_4_and_names_the_option_to_pass(baton: Baton, api: ApiServer) -> None:
    api.answer("listRuns", {"items": [], "next_cursor": None})

    code, _, err = baton("work", "assign", STEP, "--to", BEN["id"])

    assert code == 4
    assert err == f"baton: no run you can see holds {STEP}: pass --run <run_ id>\n"
    assert api.calls("assignStep") == []


def test_board_limits_keep_every_lane_limit_and_send_the_version_they_read(baton: Baton, api: ApiServer) -> None:
    api.answer(
        "getBoard",
        {
            "columns": [
                {"state": "ready", "label": "Ready", "count": 0, "limit": 5, "lane_limit": 2, "over_limit": False},
                {"state": "in_progress", "label": "In progress", "count": 1, "limit": 3, "lane_limit": 1},
                {"state": "in_review", "label": "In review", "count": 0, "limit": None, "over_limit": False},
            ],
            "limits_version": 4,
        },
    )
    api.answer(
        "putBoardLimits",
        {
            "scope": {"kind": "project", "id": PROJECT},
            "columns": [
                {"state": "ready", "limit": 6, "lane_limit": 2},
                {"state": "in_progress", "limit": 3},
                {"state": "in_review", "limit": 2},
            ],
            "version": 5,
        },
    )

    code, out, _ = baton(
        "board",
        "limits",
        "--set",
        "ready=6",
        "--clear",
        "in_progress",
        "--set",
        "in_progress=3",
        "--set",
        "in_review=2",
    )

    assert code == 0
    assert api.calls("putBoardLimits")[0].body == {
        "columns": [
            {"state": "ready", "limit": 6, "lane_limit": 2},
            {"state": "in_progress", "limit": 3},
            {"state": "in_review", "limit": 2},
        ],
        "base_version": 4,
    }
    assert out == "WIP limits: ready 6/2 · in progress 3 · in review 2.\n"


def test_board_limits_keep_the_columns_not_named_and_clear_the_one_named(baton: Baton, api: ApiServer) -> None:
    api.answer(
        "getBoard",
        {
            "columns": [
                {"state": "ready", "label": "Ready", "count": 0, "limit": 5, "over_limit": False},
                {"state": "in_progress", "label": "In progress", "count": 1, "limit": 3, "over_limit": False},
            ]
        },
    )
    api.answer(
        "putBoardLimits",
        {
            "scope": {"kind": "project", "id": PROJECT},
            "columns": [{"state": "in_progress", "limit": 3}, {"state": "in_review", "limit": 2, "lane_limit": 1}],
            "version": 2,
        },
    )

    code, out, _ = baton("board", "limits", "--set", "in_review=2/1", "--clear", "ready")

    assert code == 0
    assert api.calls("putBoardLimits")[0].body == {
        "columns": [{"state": "in_progress", "limit": 3}, {"state": "in_review", "limit": 2, "lane_limit": 1}]
    }
    assert out == "WIP limits: in progress 3 · in review 2/1.\n"


def test_a_delegation_needs_a_reason_that_says_why_before_anything_is_sent(baton: Baton, api: ApiServer) -> None:
    code, _, err = baton("task", "delegate", ITEM, "--to", BEN["id"], "--reason", "busy")

    assert code == 2
    assert "at least 10 characters" in err
    assert api.calls("delegateItem") == []


def test_moving_an_item_to_a_new_template_version_names_the_organizations_template(
    baton: Baton, api: ApiServer
) -> None:
    api.answer("getItem", {"id": ITEM, "version": 6, "template": "baton:item-type/research@1"})
    api.answer("moveItemTemplate", {"id": ITEM, "template": "org:item-type/research@3"})

    code, out, _ = baton("task", "move-template", ITEM, "--version", "3", "--reason", "adds the sources section")

    sent = api.calls("moveItemTemplate")[0]
    assert code == 0
    assert sent.body == {"template": "org:item-type/research@3", "reason": "adds the sources section"}
    assert sent.headers["if-match"] == '"6"'
    assert out == f"{ITEM} now follows org:item-type/research@3.\n"


def test_every_read_prints_the_apis_fields_with_json(baton: Baton, api: ApiServer) -> None:
    answer = api.answer("listAssignments", {"items": [unit(1, "Collect 2026 subsidy tables", "ready", person(ANA))]})

    code, out, _ = baton("work", "mine", "--json", "--role", "accountable")

    assert code == 0
    assert json.loads(out) == {"items": answer["items"]}
    assert "holder=me" in api.calls("listAssignments")[0].path
    assert "role=accountable" in api.calls("listAssignments")[0].path
