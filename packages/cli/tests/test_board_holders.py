"""Each line of ``baton board`` names who the card is assigned to in the console's words for a card (DESIGN.md, People,
agents and teams): the person, the person first for an agent ("Ben Ortiz · Claude"), "Payments team", or "Nobody yet".
The board's lanes group the cards; a card in the Unassigned lane of a board by person can still be a team's (ADR 0045:
the CLI and the console give the same cards)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from baton_cli_testing import golden
from baton_cli_testing.cli import PROJECT, Baton, git_folder, signed_in

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

BEN = {"id": "mbr_01jfb0q4z6x8n2m4k6h8g0fben", "display_name": "Ben Ortiz"}
BENS_CLAUDE = {"id": "agt_01jfb0q4z6x8n2m4k6h8g0f2d4", "host_kind": "claude-code", "label": "Claude", "member": BEN}
PAYMENTS = {"id": "team_01jfb0q4z6x8n2m4k6h8g0f2d4", "name": "Payments"}
PLAN = {"id": "P-ii8hy6i0cnzb", "title": "EU fee launch"}
MILESTONE = {"id": "mst_01jfb0q4z6x8n2m4k6h8g0f2d5", "name": "Draft for review"}
READY = {"state": "ready", "label": "Ready", "count": 2, "limit": None, "over_limit": False}
IN_PROGRESS = {"state": "in_progress", "label": "In progress", "count": 2, "limit": None, "over_limit": False}


def _card(card_id: str, title: str, state: str, responsible: dict[str, Any] | None) -> dict[str, Any]:
    return {"id": card_id, "title": title, "state": state, "responsible": responsible}


BENS = _card("DOC-4d2kq8m1x0ab", "Collect 2026 subsidy tables", "in_progress",
             {"kind": "person", "member": BEN, "team": None, "agent": None})  # fmt: skip
TEAMS = _card("RS-4d2kq8m1x0ac", "Recommendation", "ready",
              {"kind": "team", "member": None, "team": PAYMENTS, "agent": None})  # fmt: skip
NOBODYS = _card("T-4d2kq8m1x0ad", "Bank refunds", "ready", None)
AGENTS = _card("AN-4d2kq8m1x0ae", "Fee volumes by country", "in_progress",
               {"kind": "agent", "member": BEN, "team": None, "agent": BENS_CLAUDE})  # fmt: skip


def _lane(key: str, kind: str, label: str, cells: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    return {
        "key": key,
        "kind": kind,
        "label": label,
        "holder": None,
        "load": None,
        "cells": [{"state": state, "cards": cards} for state, cards in cells.items()],
    }


def _board(by: str, lanes: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "scope": {"kind": "project", "id": PROJECT, "label": "acme/market-study"},
        "by": by,
        "columns": [READY, IN_PROGRESS],
        "lanes": lanes,
    }


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    api.answer("resolveProject", {"project": {"id": PROJECT, "key": "acme/market-study"}, "coordinated": True})
    return signed_in(sandbox, api.origin, git_folder(tmp_path / "market-study"))


def test_a_card_assigned_to_a_team_names_the_team_in_the_unassigned_lane_of_a_board_by_person(
    baton: Baton, api: ApiServer
) -> None:
    """The server puts a team's card in the Unassigned lane of a board by person: the line still names the team."""
    api.answer(
        "getBoard",
        _board(
            "person",
            [
                _lane("unassigned", "unassigned", "Unassigned", {"ready": [TEAMS, NOBODYS]}),
                _lane(BEN["id"], "person", "Ben Ortiz", {"in_progress": [BENS, AGENTS]}),
            ],
        ),
    )

    code, out, _ = baton("board", "--by", "person")

    assert code == 0
    golden.check("board-holders", out)


def test_a_board_without_lanes_names_each_cards_holder_and_never_the_lane_all(baton: Baton, api: ApiServer) -> None:
    api.answer("getBoard", _board("none", [_lane("all", "all", "All", {"ready": [TEAMS], "in_progress": [BENS]})]))

    code, out, _ = baton("board")

    assert (code, out.splitlines()[1:]) == (
        0,
        [
            "Ready        Payments team  RS-4d2kq8m1x0ac   Recommendation",
            "In progress  Ben Ortiz      DOC-4d2kq8m1x0ab  Collect 2026 subsidy tables",
        ],
    )


def test_the_unassigned_board_asks_the_server_for_work_nobody_holds_and_names_it_nobody_yet(
    baton: Baton, api: ApiServer
) -> None:
    """``--unassigned`` is the server's filter, which leaves a team's work out: the CLI asks for it and names each card
    it gets back Nobody yet, never by its lane."""
    api.answer("getBoard", _board("person", [_lane("unassigned", "unassigned", "Unassigned", {"ready": [NOBODYS]})]))

    code, out, _ = baton("board", "--by", "person", "--unassigned")

    assert (code, out.splitlines()[1:]) == (0, ["Ready  Nobody yet  T-4d2kq8m1x0ad  Bank refunds"])
    assert "responsible=unassigned" in api.calls("getBoard")[0].path.split("?", 1)[1].split("&")


@pytest.mark.parametrize(
    ("by", "first", "second"),
    [
        ("plan", ("unassigned", "No plan"), (PLAN["id"], PLAN["title"])),
        ("milestone", ("unassigned", "No milestone"), (MILESTONE["id"], MILESTONE["name"])),
        ("priority", ("low", "Low"), ("high", "High")),
    ],
    ids=["plan", "milestone", "priority"],
)
def test_a_board_by_plan_milestone_or_priority_names_the_lane_and_the_cards_holder(
    baton: Baton, api: ApiServer, by: str, first: tuple[str, str], second: tuple[str, str]
) -> None:
    """Lanes by plan, milestone or priority only group the cards: each line names its lane, then who holds the card."""
    lanes = [
        _lane(first[0], "unassigned" if first[0] == "unassigned" else by, first[1], {"ready": [NOBODYS]}),
        _lane(second[0], by, second[1], {"ready": [TEAMS], "in_progress": [BENS, AGENTS]}),
    ]
    api.answer("getBoard", _board(by, lanes))

    code, out, _ = baton("board", "--by", by)

    assert (code, [re.split(r" {2,}", line) for line in out.splitlines()[1:]]) == (
        0,
        [
            ["Ready", first[1], "Nobody yet", "T-4d2kq8m1x0ad", "Bank refunds"],
            ["Ready", second[1], "Payments team", "RS-4d2kq8m1x0ac", "Recommendation"],
            ["In progress", second[1], "Ben Ortiz", "DOC-4d2kq8m1x0ab", "Collect 2026 subsidy tables"],
            ["In progress", second[1], "Ben Ortiz · Claude", "AN-4d2kq8m1x0ae", "Fee volumes by country"],
        ],
    )


@pytest.mark.parametrize("by", ["none", "plan"])
def test_every_card_of_the_board_names_its_holder_and_nobody_yet_when_it_has_none(
    baton: Baton, api: ApiServer, by: str
) -> None:
    """``--all`` lists every card of each column, without its lane, so even a board by plan has no lane column; a
    card nobody holds reads Nobody yet, as on the board."""
    lane = _lane("all", "all", "All", {}) if by == "none" else _lane("unassigned", "unassigned", "No plan", {})
    api.answer("getBoard", _board(by, [lane]))
    api.answer("listBoardCards", {"items": [TEAMS, NOBODYS], "next_cursor": None})
    api.answer("listBoardCards", {"items": [BENS, AGENTS], "next_cursor": None})

    code, out, _ = baton("board", "--all", "--by", by)

    assert code == 0
    golden.check("board-holders", out)
    assert [call.path.split("state=")[1].split("&")[0] for call in api.calls("listBoardCards")] == [
        "ready",
        "in_progress",
    ]
