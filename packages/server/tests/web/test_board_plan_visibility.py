"""A plan the caller may not see answers as an unknown plan wherever the board and distribution name it (R1.5,
CWE-204): getBoard's plan filter, listBoardCards' plan lane, putBoardLimits on a plan's board, for a person and for an
agent, and applyDistribution from an agent give the very problem an unknown id gets. Whether the plan exists is
decided first; the rights (the plan's owner, a person's own hand) and the body's checks come only after it.

An initiative's plan holds the items linked to the initiative, of any project, so a board Carl sees, grouped by plan,
can have a lane and cards of a plan he may not see: the lane shows as an unknown plan's and the cards name no plan, so
neither the plan's id nor its title shows.

The hidden plan is the treasury team's cash forecast, in a project only Ana's team sees. Carl leads the web team and
never sees the treasury's project; his agent acts with a session token."""

# ruff: noqa: F811  (each test takes the imported ``web`` fixture as its argument)

import dataclasses
import uuid
from typing import Any

import pytest
from pyfly.testing.client import TestResponse

from baton_protocol.ids import encode
from baton_server.portfolio.application.services import ProjectRegistration
from packages.server.tests.unit.work.test_work_services import ANA, BEN, CARL, SESSION_TOKEN, TEAM, principal
from packages.server.tests.web import test_work as work_web
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_plan_visibility import BODY, UNKNOWN, WHY, hidden_plan, new_plan, same_problem
from packages.server.tests.web.test_work import Web, create, web  # noqa: F401  (the work web fixture)

CARLS_AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e17000c0c0")
NO_PLAN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000d1e0")  # a plan id that names nothing
TITLE = "Q1 cash forecast"
AUDIT = "Bank charges audit"
LIMITS = {"columns": [{"state": "in_progress", "limit": 2}]}


@pytest.fixture(autouse=True)
def carls_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    """Carl's agent among the work web fixture's callers, added before the fixture starts its client."""
    agent = dataclasses.replace(principal(CARL), agent_id=CARLS_AGENT, token_kind=SESSION_TOKEN)
    monkeypatch.setitem(work_web.CALLERS, "carls-agent", agent)


def both(web: Web, plan: str, call: Any, operation: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The answers ``call`` gets for the hidden plan and for an unknown one, each checked as ``operation``'s 404."""
    hidden: TestResponse = call(plan)
    unknown: TestResponse = call(UNKNOWN)
    return answer(hidden, operation, 404), answer(unknown, operation, 404)


async def test_the_boards_plan_filter_answers_a_hidden_plan_as_an_unknown_one(web: Web) -> None:
    plan = await hidden_plan(web)
    hidden, unknown = both(
        web,
        plan,
        lambda ref: web.client.get(f"/v1/board?mine=true&plan={ref}", headers=bearer("carl")),
        "getBoard",
    )
    same_problem(hidden, unknown)


async def test_a_hidden_plans_lane_of_the_board_answers_as_an_unknown_plans(web: Web) -> None:
    plan = await hidden_plan(web)
    hidden, unknown = both(
        web,
        plan,
        lambda ref: web.client.get(f"/v1/board/cards?mine=true&by=plan&lane={ref}&state=ready", headers=bearer("carl")),
        "listBoardCards",
    )
    same_problem(hidden, unknown)


async def test_setting_a_hidden_plans_board_limits_answers_a_person_as_an_unknown_plan(web: Web) -> None:
    """Only the plan's owner sets its limits, and that rule answers only someone who may see the plan."""
    plan = await hidden_plan(web)
    hidden, unknown = both(
        web,
        plan,
        lambda ref: web.client.put(f"/v1/board/limits?plan_board={ref}", headers=bearer("carl"), json=LIMITS),
        "putBoardLimits",
    )
    same_problem(hidden, unknown)


async def test_setting_a_hidden_plans_board_limits_answers_an_agent_as_an_unknown_plan(web: Web) -> None:
    """An agent is sent to its person's console page only for a board it may see, so no link names the plan."""
    plan = await hidden_plan(web)
    hidden, unknown = both(
        web,
        plan,
        lambda ref: web.client.put(f"/v1/board/limits?plan_board={ref}", headers=bearer("carls-agent"), json=LIMITS),
        "putBoardLimits",
    )
    same_problem(hidden, unknown)
    assert plan not in str(hidden)


async def test_applying_a_distribution_of_a_hidden_plan_answers_an_agent_as_an_unknown_plan(web: Web) -> None:
    """An agent is told to ask its person only about a plan it may see, so the command it is given names none."""
    plan = await hidden_plan(web)
    sent = {
        "basis": {"position": 1, "by": ["load"], "reassign_not_started": False, "inputs_sha256": "0" * 64},
        "changes": [{"unit": "T-ihu5cyodam75", "responsible": {"member": encode("mbr", BEN)}}],
        "reason": WHY,
    }
    hidden, unknown = both(
        web,
        plan,
        lambda ref: web.client.post(f"/v1/plans/{ref}/distribution", headers=bearer("carls-agent"), json=sent),
        "applyDistribution",
    )
    same_problem(hidden, unknown)
    assert plan not in str(hidden)


async def treasury(web: Web) -> uuid.UUID:
    """The treasury's project, which only Ana's team sees."""
    registered = await web.harness.portfolio.register_project(
        principal(ANA), ProjectRegistration(key="acme/treasury", name="Treasury", team_id=TEAM, visibility="team")
    )
    return registered.project.id


async def initiative_plan(web: Web, project_id: uuid.UUID, slug: str, title: str) -> tuple[str, str]:
    """Ana's initiative ``slug``, whose only member project is ``project_id``, and its plan ``title``, which Carl
    may not see: the initiative's id and the plan's."""
    created = await web.harness.portfolio.create_initiative(
        principal(ANA), slug=slug, name=slug.replace("-", " ").capitalize(), project_ids=[project_id]
    )
    initiative = encode("ini", created.initiative.id)
    sent = {"kind": "plan", "title": title, "body": BODY, "initiative": initiative}
    plan = str(answer(web.client.post("/v1/plans", headers=bearer("ana"), json=sent), "createPlan", 201)["id"])
    assert answer(web.client.get(f"/v1/plans/{plan}", headers=bearer("carl")), "getPlan", 404)
    return initiative, plan


async def treasury_initiative_plan(web: Web) -> tuple[str, str]:
    """Ana's cash close initiative, whose only member project is the treasury's, and its plan, which Carl may not
    see: the initiative's id and the plan's."""
    return await initiative_plan(web, await treasury(web), "cash-close", TITLE)


def planned_item(web: Web, plan: str, title: str, **body: Any) -> dict[str, Any]:
    """Ana's item ``title`` of the payments project, added to ``plan`` as its plan's work."""
    item = answer(create(web, who="ana", title=title, **body), "createItem", 201)
    sent = {"items": [item["id"]], "reason": "the fees feed the plan"}
    answer(web.client.post(f"/v1/plans/{plan}/work", headers=bearer("ana"), json=sent), "addPlanWork", 200)
    return item


async def payments_board_by_plan(web: Web) -> tuple[str, dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Carl's board of the payments project, grouped by plan, with Ana's card fees item, linked to her initiative,
    in its plan, and the wire fees item in a plan that does not exist; the hidden plan's id, the board and the two
    items."""
    initiative, plan = await treasury_initiative_plan(web)
    hidden = answer(create(web, who="ana", title="Card fees by country", initiative=initiative), "createItem", 201)
    sent = {"items": [hidden["id"]], "reason": "the card fees feed the forecast"}
    answer(web.client.post(f"/v1/plans/{plan}/work", headers=bearer("ana"), json=sent), "addPlanWork", 200)
    unknown = answer(create(web, who="ana", title="Wire fees by bank"), "createItem", 201)
    web.harness.items.stored(unknown["id"]).plan_id = NO_PLAN
    project = encode("prj", web.harness.project)
    board = answer(web.client.get(f"/v1/board?project={project}&by=plan", headers=bearer("carl")), "getBoard", 200)
    return plan, board, hidden, unknown


def lane_and_card(board: dict[str, Any], item: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return next(
        (lane, card)
        for lane in board["lanes"]
        for cell in lane["cells"]
        for card in cell["cards"]
        if card["id"] == item["id"]
    )


async def test_a_hidden_plans_lane_of_a_board_by_plan_shows_as_an_unknown_plans(web: Web) -> None:
    plan, board, hidden, unknown = await payments_board_by_plan(web)
    (hidden_lane, _), (unknown_lane, _) = lane_and_card(board, hidden), lane_and_card(board, unknown)

    assert {key: value for key, value in hidden_lane.items() if key not in ("key", "cells")} == {
        key: value for key, value in unknown_lane.items() if key not in ("key", "cells")
    }
    assert (hidden_lane["kind"], hidden_lane["label"]) == ("plan", "Unknown plan")
    assert plan not in str(board["lanes"])
    assert TITLE not in str(board["lanes"])


async def test_a_card_of_a_hidden_plan_names_no_plan_as_a_card_of_an_unknown_one(web: Web) -> None:
    plan, board, hidden, unknown = await payments_board_by_plan(web)
    (_, hidden_card), (_, unknown_card) = lane_and_card(board, hidden), lane_and_card(board, unknown)

    assert hidden_card["plan"] is unknown_card["plan"] is None
    assert plan not in str(answer(web.client.get(f"/v1/items/{hidden['id']}", headers=bearer("carl")), "getItem", 200))
    assert answer(web.client.get(f"/v1/items/{hidden['id']}", headers=bearer("ana")), "getItem", 200)["plan"] == {
        "id": plan,
        "title": TITLE,
    }


def ready(lane: dict[str, Any]) -> dict[str, Any]:
    """The lane's cell of the ready column, where a new item starts."""
    return next(cell for cell in lane["cells"] if cell["state"] == "ready")


def plan_ids(web: Web, plan: str) -> set[str]:
    """Every form of a plan's id an answer could carry: its P- id, its internal id and that id as a pln_ TypeID."""
    internal = next(row.id for row in web.harness.plans.rows.values() if row.human_id == plan)
    return {plan, str(internal), internal.hex, encode("pln", internal)}


async def test_every_plan_the_reader_may_not_see_shares_one_unknown_lane_that_names_no_plan(web: Web) -> None:
    """Two hidden plans and one that no longer exists share the one unknown lane (D666): no lane or card names any
    of them, by any form of its id, so neither how many there are nor when they were made shows. A plan Carl sees
    keeps its own lane, and the unknown lane's cards page by cursor like any other lane's."""
    treasury_id = await treasury(web)
    cash_close, forecast = await initiative_plan(web, treasury_id, "cash-close", TITLE)
    audit, review = await initiative_plan(web, treasury_id, "bank-audit", AUDIT)
    hidden = [
        planned_item(web, forecast, "Card fees by country", initiative=cash_close),
        planned_item(web, review, "Bank fees by quarter", initiative=audit),
    ]
    gone = answer(create(web, who="ana", title="Wire fees by bank"), "createItem", 201)
    web.harness.items.stored(gone["id"]).plan_id = NO_PLAN
    survey = await new_plan(web, "ana", web.harness.project, title="Fee survey")
    seen = planned_item(web, survey, "Survey the merchants")
    project = encode("prj", web.harness.project)
    address = f"project={project}&by=plan"

    board = answer(web.client.get(f"/v1/board?{address}&per_cell=1", headers=bearer("carl")), "getBoard", 200)

    assert sorted(lane["key"] for lane in board["lanes"]) == sorted([survey, "unknown"])
    lanes = {lane["key"]: lane for lane in board["lanes"]}
    assert (lanes["unknown"]["kind"], lanes["unknown"]["label"]) == ("plan", "Unknown plan")
    assert lanes[survey]["label"] == f"{survey} Fee survey"
    assert [card["id"] for card in ready(lanes[survey])["cards"]] == [seen["id"]]
    cell = ready(lanes["unknown"])
    assert (cell["count"], len(cell["cards"])) == (3, 1)
    paged, cursor, pages = [card["id"] for card in cell["cards"]], cell["next_cursor"], []
    for _ in range(2):
        url = f"/v1/board/cards?{address}&lane=unknown&state=ready&limit=1&cursor={cursor}"
        page = answer(web.client.get(url, headers=bearer("carl")), "listBoardCards", 200)
        paged, cursor = paged + [card["id"] for card in page["items"]], page["next_cursor"]
        pages.append(page)
    assert cursor is None
    assert sorted(paged) == sorted(item["id"] for item in [*hidden, gone])
    answers = str([board, *pages])
    names = plan_ids(web, forecast) | plan_ids(web, review) | {str(NO_PLAN), NO_PLAN.hex, encode("pln", NO_PLAN)}
    assert [name for name in names if name in answers] == []
    assert [title for title in (TITLE, AUDIT) if title in answers] == []
