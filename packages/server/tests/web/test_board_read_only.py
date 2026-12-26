"""A board of the past, or of an archived project, offers no move (R57.13, R51.7): getBoard as of a past journal
position answers its cards read only, with no column move on any card, and so does the board of an archived project,
whose cards also refuse a move made anyway."""

# ruff: noqa: F811  (each test takes the imported ``web`` fixture as its argument)

from typing import Any

from baton_protocol.ids import encode
from packages.server.tests.unit.work.test_work_services import ANA, principal
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_work import Web, create, web  # noqa: F401  (the work web fixture)


def cards_of(board: dict[str, Any]) -> list[dict[str, Any]]:
    return [card for lane in board["lanes"] for cell in lane["cells"] for card in cell["cards"]]


async def test_a_board_as_of_a_past_moment_and_the_board_of_an_archived_project_offer_no_move(web: Web) -> None:
    """AC-335 (R57.13, R51.7), and AC-320's read-only board of an archived project: Ana's project board holds two cards
    in Ready; read as of the journal position before the second, it answers the first card read only, with no move,
    while the board of now offers moves; once the project is archived its board, and a page of its Ready column, show
    both cards with no move, and a reorder of its cards is refused with 409 archived-project, the order unchanged."""
    project = encode("prj", web.harness.project)
    first = answer(create(web, who="ana", title="Interview five distributors"), "createItem", 201)
    web.harness.history.take(3)
    second = answer(create(web, who="ana", title="Draft the pricing section"), "createItem", 201)
    path = f"/v1/board?project={project}"

    past = answer(web.client.get(f"{path}&as_of=3", headers=bearer("ana")), "getBoard", 200)
    now = answer(web.client.get(path, headers=bearer("ana")), "getBoard", 200)
    await web.harness.portfolio.archive_project(
        principal(ANA), web.harness.project, reason="the fee notes of 2025 are published"
    )
    archived = answer(web.client.get(path, headers=bearer("ana")), "getBoard", 200)
    (lane,) = archived["lanes"]
    column = f"/v1/board/cards?project={project}&lane={lane['key']}&state=ready"
    paged = answer(web.client.get(column, headers=bearer("ana")), "listBoardCards", 200)
    board = {"kind": "project", "id": project}
    moved = web.client.post(
        f"/v1/items/{second['id']}:move", headers=bearer("ana"), json={"before": first["id"], "board": board}
    )

    assert (past["read_only"], past["read_only_reason"]) == (True, "as_of")
    assert [(card["id"], card["moves"]) for card in cards_of(past)] == [(first["id"], [])]
    assert (now["read_only"], all(card["moves"] for card in cards_of(now))) == (False, True)
    assert (archived["read_only"], archived["read_only_reason"]) == (True, "archived_project")
    assert [(card["id"], card["moves"]) for card in cards_of(archived)] == [(first["id"], []), (second["id"], [])]
    assert [(card["id"], card["moves"]) for card in paged["items"]] == [(first["id"], []), (second["id"], [])]
    assert answer(moved, "moveItem", 409)["slug"] == "archived-project"
    after = answer(web.client.get(path, headers=bearer("ana")), "getBoard", 200)
    assert [card["id"] for card in cards_of(after)] == [first["id"], second["id"]]
