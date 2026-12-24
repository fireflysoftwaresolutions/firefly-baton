"""A stale move is refused (R57.10): a move based on a version another person's move has replaced is refused
with the card as it stands now, and the board every reader reads shows that person's move."""

# ruff: noqa: F811  (each test takes the imported ``web`` fixture as its argument)

from typing import Any

from baton_protocol.ids import encode
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_work import Web, create, web  # noqa: F401  (the work web fixture)


def column_of(web: Web, who: str, item: str) -> str:
    project = encode("prj", web.harness.project)
    board = answer(web.client.get(f"/v1/board?project={project}", headers=bearer(who)), "getBoard", 200)
    [state] = [
        cell["state"]
        for lane in board["lanes"]
        for cell in lane["cells"]
        for card in cell["cards"]
        if card["id"] == item
    ]
    return str(state)


def test_a_move_based_on_the_card_before_another_persons_move_is_refused_as_stale(web: Web) -> None:
    """AC-314 (in part: the board's live update within a second is not proved here): Ana's and Ben's boards both show
    DOC-3 in Ready; Ana moves it to Blocked with a reason; Ben's move to In progress, based on the version his board
    showed, is refused as stale naming the version now and carrying the item and its card as they are now, and every
    reader's board shows DOC-3 blocked."""
    doc3 = answer(create(web, who="ana", title="Draft the pricing section"), "createItem", 201)
    board = {"kind": "project", "id": encode("prj", web.harness.project)}
    seen = doc3["version"]

    blocked = web.client.post(
        f"/v1/items/{doc3['id']}:move",
        headers=bearer("ana"),
        json={"event": "block", "reason": "Waiting for the fee table", "base_version": seen, "board": board},
    )
    stale = web.client.post(
        f"/v1/items/{doc3['id']}:move",
        headers=bearer("ben"),
        json={"event": "start", "base_version": seen, "board": board},
    )

    now: dict[str, Any] = answer(blocked, "moveItem", 200)["item"]
    problem = stale.json()
    assert (stale.status_code, problem["type"].rsplit("/", 1)[-1]) == (412, "stale-version")
    assert problem["detail"] == f"The record is at version {now['version']}; reload it and apply the change again."
    current = problem.get("current") or {}
    assert (current.get("item", {}).get("version"), current.get("item", {}).get("state")) == (now["version"], "blocked")
    assert (current.get("card", {}).get("id"), current.get("card", {}).get("state")) == (doc3["id"], "blocked")
    assert [column_of(web, reader, doc3["id"]) for reader in ("ana", "ben")] == ["blocked", "blocked"]
