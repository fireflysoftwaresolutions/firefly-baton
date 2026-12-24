"""Every command names who holds work in the console's words (DESIGN.md, People, agents and teams): the person, the
person first for an agent ("Ben Ortiz · Claude") or a lane ("Ben Ortiz · Claude (lane review)"), "Payments team", or
"Nobody yet". In a sentence a team is "the Payments team" and nobody is "nobody yet", as the console writes them."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from baton_cli_testing.cli import MEMBER, PROJECT, Baton, git_folder, signed_in

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

PLAN = "P-ii8hy6i0cnzb"
ITEM = "DOC-4d2kq8m1x0ab"
RUN = "run_01jfb0q4z6x8n2m4k6h8g0f2d4"
STEP = "stp_01jfb0q4z6x8n2m4k6h8g0f2d4"
ANA = {"id": MEMBER, "display_name": "Ana Ruiz"}
BEN = {"id": "mbr_01jfb0q4z6x8n2m4k6h8g0fben", "display_name": "Ben Ortiz"}
BENS_CLAUDE = {"id": "agt_01jfb0q4z6x8n2m4k6h8g0f2d4", "host_kind": "claude-code", "label": "Claude", "member": BEN}
PAYMENTS = {"id": "team_01jfb0q4z6x8n2m4k6h8g0f2d4", "name": "Payments"}
PLATFORM = {"id": "team_01jfb0q4z6x8n2m4k6h8g0f2d5", "name": "Platform Team"}
REVIEW_LANE = {"id": "lan_01jfb0q4z6x8n2m4k6h8g0f2d4", "label": "review"}


def _agent(agent: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "agent", "member": agent["member"], "team": None, "agent": agent}


def _team(team: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "team", "member": None, "team": team, "agent": None}


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    api.answer("resolveProject", {"project": {"id": PROJECT, "key": "acme/market-study"}, "coordinated": True})
    return signed_in(sandbox, api.origin, git_folder(tmp_path / "market-study"))


@pytest.mark.parametrize(
    ("responsible", "held_by"),
    [
        (_agent(BENS_CLAUDE), "Ben Ortiz · Claude"),
        (_team(PAYMENTS), "the Payments team"),
        (None, "nobody yet"),
    ],
    ids=["agent", "team", "nobody"],
)
def test_a_moved_card_says_who_holds_it_in_the_consoles_words(
    baton: Baton, api: ApiServer, responsible: dict[str, Any] | None, held_by: str
) -> None:
    api.answer("getItem", {"id": ITEM, "version": 4})
    api.answer(
        "moveItem",
        {
            "item": {"id": ITEM, "state": "in_progress"},
            "card": {"id": ITEM, "title": "Collect 2026 subsidy tables", "responsible": responsible},
            "take_request": None,
            "warnings": [],
        },
    )

    code, out, _ = baton("board", "move", ITEM, "--event", "start")

    assert (code, out) == (0, f"{ITEM} is in_progress, held by {held_by}.\n")


def test_a_delegation_to_a_team_names_the_team_as_a_sentence_does(baton: Baton, api: ApiServer) -> None:
    api.answer("getItem", {"id": ITEM, "version": 4})
    api.answer("delegateItem", {"id": ITEM, "assignee": _team(PAYMENTS)})

    code, out, _ = baton(
        "task", "delegate", ITEM, "--to", PAYMENTS["id"], "--reason", "Payments owns the fee tables this quarter"
    )

    assert (code, out) == (0, f"Delegated {ITEM} to the Payments team; their inbox has it.\n")


def test_handing_work_back_says_nobody_is_responsible_yet(baton: Baton, api: ApiServer) -> None:
    api.answer("getItem", {"id": ITEM, "version": 4})
    api.answer("assignItem", {"item": {"id": ITEM, "assignee": None}, "step": None, "warnings": []})

    code, out, _ = baton("work", "assign", ITEM, "--unassign", "--reason", "I am away from Monday for two weeks")

    assert (code, out) == (0, f"{ITEM}: responsible Nobody yet.\n")


def test_a_step_given_to_a_team_says_the_team_holds_it_now(baton: Baton, api: ApiServer) -> None:
    step = {"id": STEP, "number": 2, "name": "draft", "state": "pending", "version": 3}
    api.answer("getRun", {"id": RUN, "steps": [step]})
    api.answer("reassignStep", {**step, "assignee": {**_team(PAYMENTS), "lane": None}})

    code, out, _ = baton(
        "step", "reassign", f"{RUN}/{STEP}", "--to", PAYMENTS["id"], "--reason", "Payments has the data"
    )

    assert (code, out) == (0, "Step 2 (draft) is now held by the Payments team.\n")


def test_who_does_a_plans_work_reads_as_on_the_console_for_lanes_teams_and_agents_without_a_label(
    baton: Baton, api: ApiServer
) -> None:
    """A lane names its person and agent first, then the lane; a team whose name ends in "team" is not "team team";
    an agent without a label is named by its host."""
    unlabeled = {key: value for key, value in BENS_CLAUDE.items() if key != "label"}
    holders = [
        {**_agent(BENS_CLAUDE), "kind": "lane", "lane": REVIEW_LANE},
        _team(PLATFORM),
        _agent(unlabeled),
    ]
    units = [
        {
            "unit": f"item:DOC-4d2kq8m1x0a{number}",
            "kind": "item",
            "id": f"DOC-4d2kq8m1x0a{number}",
            "title": f"Chapter {number}",
            "state": "ready",
            "responsible": holder,
            "accountable": ANA,
        }
        for number, holder in enumerate(holders, start=1)
    ]
    api.answer("getPlanWork", {"plan": {"id": PLAN, "title": "EU fee launch", "owner": ANA}, "units": units})

    code, out, _ = baton("plan", "work", PLAN)

    assert code == 0
    assert [re.split(r" {2,}", line)[2] for line in out.splitlines()[2:5]] == [
        "Ben Ortiz · Claude (lane review)",
        "Platform Team",
        "Ben Ortiz · claude-code",
    ]


def test_a_distribution_preview_says_nobody_yet_for_work_nobody_holds(baton: Baton, api: ApiServer) -> None:
    proposal = {
        "unit": {"unit": "item:DOC-4d2kq8m1x0a2", "kind": "item", "id": "DOC-4d2kq8m1x0a2", "title": "Survey"},
        "current": None,
        "proposed": _agent(BENS_CLAUDE),
        "why": "has research; free capacity 3",
        "offered": True,
        "candidates": [],
    }
    api.answer(
        "previewDistribution", {"plan": PLAN, "units": [proposal], "remaining": 0, "message": None, "can_apply": True}
    )

    code, out, _ = baton("plan", "distribute", PLAN, "--by", "capability,load")

    assert code == 0
    assert re.split(r" {2,}", out.splitlines()[0]) == [
        "DOC-4d2kq8m1x0a2",
        "Nobody yet",
        "->",
        "Ben Ortiz · Claude",
        "has research; free capacity 3",
    ]


def test_handoffs_name_their_sender_and_receiver_as_the_console_does(baton: Baton, api: ApiServer) -> None:
    """The sender is who sent it: the person first for an agent, or the integrating system's service account; the
    receiver a person, a team, an agent (named inside the agent, the person first), or the next session."""
    bens_claude = {"member": BEN, "agent": BENS_CLAUDE}
    importer = {
        "member": None,
        "agent": None,
        "service_account": {"id": "sva_01jfb0q4z6x8n2m4k6h8g0f2d4", "name": "Fees"},
    }
    pairs = [
        (bens_claude, {"kind": "team", "member": None, "team": PAYMENTS}),
        (bens_claude, {"kind": "member", "member": ANA}),
        (importer, {"kind": "next_session"}),
        (importer, {"kind": "agent", "member": None, "agent": BENS_CLAUDE}),
    ]
    handoffs = [
        {"id": f"hof_01jfb0q4z6x8n2m4k6h8g0f2d{number}", "state": "proposed", "sender": sender, "receiver": receiver}
        for number, (sender, receiver) in enumerate(pairs, start=4)
    ]
    api.answer("listHandoffs", {"items": handoffs, "next_cursor": None})

    code, out, _ = baton("handoff", "ls")

    assert code == 0
    assert [re.split(r" {2,}", line)[2:5] for line in out.splitlines()] == [
        ["Ben Ortiz · Claude", "->", "Payments team"],
        ["Ben Ortiz · Claude", "->", "Ana Ruiz"],
        ["Fees", "->", "next session"],
        ["Fees", "->", "Ben Ortiz · Claude"],
    ]


def test_a_project_names_its_team_as_the_console_does(baton: Baton, api: ApiServer) -> None:
    api.answer(
        "getProject",
        {
            "id": PROJECT,
            "key": "acme/market-study",
            "name": "EU market study",
            "team": PAYMENTS,
            "status": "active",
            "priority": "high",
            "your_role": "maintainer",
        },
    )

    code, out, _ = baton("project", "show", "acme/market-study")

    assert (code, out.splitlines()[1]) == (0, "status active · priority high · Payments team · your role maintainer")


def test_the_project_list_names_each_projects_team_as_the_console_does(baton: Baton, api: ApiServer) -> None:
    projects = [
        {
            "key": "acme/market-study",
            "name": "EU market study",
            "team": PAYMENTS,
            "status": "active",
            "priority": "high",
        },
        {"key": "acme/platform", "name": "Platform", "team": PLATFORM, "status": "paused", "priority": "low"},
    ]
    api.answer("listProjects", {"items": projects, "next_cursor": None})

    code, out, _ = baton("project", "ls")

    assert (code, [re.split(r" {2,}", line)[3] for line in out.splitlines()]) == (0, ["Payments team", "Platform Team"])


def test_a_service_account_acting_for_a_person_names_both_as_the_console_does(baton: Baton, api: ApiServer) -> None:
    """The console's attribution line reads "Fees, for Ben Ortiz": the integrating system and the person it acts for."""
    fees = {"id": "sva_01jfb0q4z6x8n2m4k6h8g0f2d4", "name": "Fees"}
    sender = {"member": None, "agent": None, "service_account": fees}
    handoffs = [
        {
            "id": "hof_01jfb0q4z6x8n2m4k6h8g0f2d4",
            "state": "proposed",
            "sender": {**sender, "on_behalf_of": BEN},
            "receiver": {"kind": "member", "member": ANA},
        }
    ]
    api.answer("listHandoffs", {"items": handoffs, "next_cursor": None})

    code, out, _ = baton("handoff", "ls")

    assert (code, re.split(r" {2,}", out.splitlines()[0])[2:5]) == (0, ["Fees, for Ben Ortiz", "->", "Ana Ruiz"])
    assert api.violations == []


def test_a_team_whose_name_only_ends_in_the_letters_team_still_reads_as_a_team(baton: Baton, api: ApiServer) -> None:
    """Only the word team at the end counts: "Steam" is the Steam team, "Platform Team" stays as it is."""
    projects = [
        {"key": "acme/steam", "name": "Steam", "team": {**PAYMENTS, "name": "Steam"}, "status": "active",
         "priority": "low"},
        {"key": "acme/platform", "name": "Platform", "team": PLATFORM, "status": "active", "priority": "low"},
    ]  # fmt: skip
    api.answer("listProjects", {"items": projects, "next_cursor": None})

    code, out, _ = baton("project", "ls")

    assert (code, [re.split(r" {2,}", line)[3] for line in out.splitlines()]) == (0, ["Steam team", "Platform Team"])
