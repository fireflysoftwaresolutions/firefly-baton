"""Who does what from the CLI (R26.10, R31.8): ``baton plan work`` lists every unit of the plan, in the plan's
order, with its responsible in the console's words, its accountable, state and due date, and the totals; ``--json``
holds the same units in the same order. Against the contract-checked server."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from baton_cli_testing.cli import MEMBER, PROJECT, Baton, git_folder, signed_in

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

PLAN = "P-ii8hy6i0cnzb"
LEA = {"id": MEMBER, "display_name": "Lea Park"}
ANA = {"id": "mbr_01jfb0q4z6x8n2m4k6h8g0f2a0", "display_name": "Ana Ruiz"}
CARA = {"id": "mbr_01jfb0q4z6x8n2m4k6h8g0fca0", "display_name": "Cara Lind"}
ANAS_AGENT = {"id": "agt_01jfb0q4z6x8n2m4k6h8g0fa9a", "host_kind": "claude-cowork", "label": "Claude Cowork agent"}
BEN = {"id": "mbr_01jfb0q4z6x8n2m4k6h8g0fbe0", "display_name": "Ben Okafor"}
RESEARCH = {"id": "team_01jfb0q4z6x8n2m4k6h8g0f7e0", "name": "Research"}


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    api.answer("resolveProject", {"project": {"id": PROJECT, "key": "acme/market-study-eu"}, "coordinated": True})
    return signed_in(sandbox, api.origin, git_folder(tmp_path / "market-study-eu"))


def unit(key: str, title: str, state: str, responsible: dict[str, Any] | None, **extra: Any) -> dict[str, Any]:
    return {"unit": f"item:{key}", "kind": "item", "id": key, "title": title, "state": state,
            "responsible": responsible, "accountable": LEA, **extra}  # fmt: skip


WORK = {
    "plan": {"id": PLAN, "title": "EU pricing study", "owner": LEA},
    "units": [
        unit(
            "RS-ii8bs0kpygy1",
            "Screen the fee sources",
            "in_progress",
            {"kind": "agent", "member": ANA, "team": None, "agent": {**ANAS_AGENT, "member": ANA}},
            due_date="2027-01-08",
            consulted=[{"kind": "person", "member": BEN, "team": None, "agent": None}],
            informed=[
                {"kind": "team", "member": None, "team": RESEARCH, "agent": None},
                {"kind": "person", "member": CARA, "team": None, "agent": None},
            ],
            capability="research",
        ),
        unit(
            "DAT-ii8bs0kpygy2",
            "Validate the fee data",
            "ready",
            {"kind": "person", "member": CARA, "team": None, "agent": None},
        ),
        unit("DOC-ii8bs0kpygy3", "Write the DE section", "ready", None),
    ],
    "totals": {
        "by_state": {"ready": 2, "in_progress": 1},
        "unassigned": 3,
        "overdue": 0,
        "blocked": 0,
        "take_requests_waiting": 0,
        "load": [],
    },
}


def test_who_does_what_lists_every_unit_with_its_roles_and_the_totals_and_the_json_holds_the_same_units(
    baton: Baton, api: ApiServer
) -> None:
    """AC-291: Lea runs ``baton plan work P-7``: each unit is listed in the plan's order with its responsible as "Ana
    Ruiz · Claude Cowork agent", "Cara Lind" or "Nobody yet", its accountable, consulted and informed, state, due
    date and capability, and the totals say 3 unassigned. ``--json`` holds the same units in the same order."""
    api.answer("getPlanWork", WORK)
    api.answer("getPlanWork", WORK)

    code, out, err = baton("plan", "work", PLAN)
    as_json, data, _ = baton("plan", "work", PLAN, "--json")

    assert (code, err, as_json) == (0, "", 0)
    head, rows = out.splitlines()[1], out.splitlines()[2:5]
    columns = ["UNIT", "STATE", "RESPONSIBLE", "ACCOUNTABLE", "CONSULTED", "INFORMED", "DUE", "CAPABILITY", "TITLE"]
    assert head.split() == columns
    assert "Ben Okafor" in rows[0]
    assert "Research team, Cara Lind" in rows[0]
    assert " research " in rows[0]
    assert [row.split()[0] for row in rows] == [found["id"] for found in WORK["units"]]
    assert "Ana Ruiz · Claude Cowork agent" in rows[0]
    assert "Cara Lind" in rows[1]
    assert "Nobody yet" in rows[2]
    assert all("Lea Park" in row for row in rows)
    assert "2027-01-08" in rows[0]
    assert "unassigned 3" in out.splitlines()[-1]
    assert [found["id"] for found in json.loads(data)["units"]] == [found["id"] for found in WORK["units"]]
