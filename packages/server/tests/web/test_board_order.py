"""The order in a column is shared and journaled (AC-315, R57.8): a contributor who moves a card to the top of its
column changes the rank every reader's board shows, the change is journaled with that person and no reason, and the
item's version stays as it was."""

# ruff: noqa: F811  (each test takes the imported ``web`` fixture as its argument)

from baton_protocol.ids import encode
from packages.server.tests.unit.work.test_work_services import BEN
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_work import Web, create, web  # noqa: F401  (the work web fixture)


def ready_for(web: Web, who: str) -> list[str]:
    project = encode("prj", web.harness.project)
    board = answer(web.client.get(f"/v1/board?project={project}", headers=bearer(who)), "getBoard", 200)
    return [
        card["id"]
        for lane in board["lanes"]
        for cell in lane["cells"]
        if cell["state"] == "ready"
        for card in cell["cards"]
    ]


def test_a_card_moved_to_the_top_shows_there_for_every_reader_journaled_with_its_mover_and_no_reason(web: Web) -> None:
    """AC-315 (R57.8): Ready holds RS-12, DOC-3 and DAT-4 in that order; Ben moves DAT-4 to the top; every reader's
    board shows DAT-4, RS-12, DOC-3, the change is journaled with Ben and no reason, and DAT-4's version is
    unchanged."""
    rs12, doc3, dat4 = (
        answer(create(web, who="ana", title=title), "createItem", 201)
        for title in ("Survey the EU fee schedules", "Draft the pricing section", "Clean the distributor dataset")
    )
    assert ready_for(web, "ana") == [rs12["id"], doc3["id"], dat4["id"]]
    board = {"kind": "project", "id": encode("prj", web.harness.project)}

    moved = web.client.post(
        f"/v1/items/{dat4['id']}:move", headers=bearer("ben"), json={"before": rs12["id"], "board": board}
    )

    assert answer(moved, "moveItem", 200)["item"]["version"] == dat4["version"]
    shared = [dat4["id"], rs12["id"], doc3["id"]]
    assert [ready_for(web, reader) for reader in ("ana", "ben")] == [shared] * 2
    [entry] = [e for e in web.harness.entries("item.reranked") if e.payload.get("precedes")]
    assert (entry.attribution.member_id, entry.text_refs, "reason" in entry.payload) == (BEN, (), False)
