"""Who asks to take a board card over HTTP (``BoardCard.take_requested_by``, D403, and ``take_requested``, D429):
the requester's member id and display name on the cards of getBoard, listBoardCards and moveItem, the reader's own
request too, null without one and as of a moment before it, one read of the requesters for a page, never a request
the reader may not see, and "you asked to take it" only for the reader who asked."""

# ruff: noqa: F811  (each test takes the imported ``web`` fixture as its argument)

import uuid
from typing import Any

from baton_protocol.ids import encode
from baton_server.integration.mcp.tools.work_board import card_line
from baton_server.portfolio.application.services import ProjectRegistration
from packages.server.tests.unit.work.test_work_services import ANA, BEN, TEAM, principal
from packages.server.tests.unit.work.test_work_services import CARL_IN_PROJECT as DANA
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_work import Web, create, web  # noqa: F401  (the work web fixture)


def cards_of(board: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {card["id"]: card for lane in board["lanes"] for cell in lane["cells"] for card in cell["cards"]}


def board_for(web: Web, who: str, query: str = "") -> dict[str, dict[str, Any]]:
    project = encode("prj", web.harness.project)
    return cards_of(answer(web.client.get(f"/v1/board?project={project}{query}", headers=bearer(who)), "getBoard", 200))


def asked_by_ben(web: Web, title: str) -> dict[str, Any]:
    """Dana's item, which Ben asks to take: the rule does not let him take another person's work at once."""
    item = answer(create(web, who="ana", title=title, assignee_member=encode("mbr", DANA)), "createItem", 201)
    taken = web.client.post(f"/v1/items/{item['id']}:take", headers=bearer("ben"))  # the fake inbox's request body
    assert (taken.status_code, taken.json()["outcome"]) == (200, "requested")  # is not the contract's: not checked
    return item


BEN_REF = {"id": encode("mbr", BEN), "display_name": "Ben", "former": False}


def test_a_card_names_who_asks_to_take_it_for_another_reader_and_for_the_requester(web: Web) -> None:
    asked = asked_by_ben(web, "Source review for FR fees")
    quiet = answer(create(web, who="ana", title="Glossary"), "createItem", 201)
    for reader in ("ana", "ben"):  # Ana decides; Ben reads his own request
        cards = board_for(web, reader)
        assert (cards[asked["id"]]["take_requested_by"], cards[quiet["id"]]["take_requested_by"]) == (BEN_REF, None)


def test_a_card_says_take_requested_only_to_the_reader_who_asked_to_take_it(web: Web) -> None:
    asked = asked_by_ben(web, "Source review for FR fees")
    quiet = answer(create(web, who="ana", title="Glossary"), "createItem", 201)
    bens, anas = board_for(web, "ben"), board_for(web, "ana")
    assert (bens[asked["id"]]["take_requested"], bens[quiet["id"]]["take_requested"]) == (True, False)
    assert anas[asked["id"]]["take_requested"] is False  # Ana decides on Ben's request; she asked for nothing


def test_the_agents_board_text_says_you_asked_to_take_it_only_to_the_reader_who_asked(web: Web) -> None:
    asked = asked_by_ben(web, "Source review for FR fees")
    assert "you asked to take it" in card_line(board_for(web, "ben")[asked["id"]])
    assert "you asked to take it" not in card_line(board_for(web, "ana")[asked["id"]])


def test_the_requesters_of_a_page_are_read_once_whatever_its_size(web: Web) -> None:
    asked = [asked_by_ben(web, f"Review {n}") for n in range(3)]
    reads = len(web.harness.inbox.requester_reads)
    cards = board_for(web, "ana")
    assert [cards[item["id"]]["take_requested_by"] for item in asked] == [BEN_REF] * 3
    assert len(web.harness.inbox.requester_reads) == reads + 1


def test_a_board_page_counts_its_open_take_requests_in_one_read_whatever_its_size(web: Web) -> None:
    """A large board opens in under 1 second (AC-512): its cards' open take requests are counted in one read for the
    page, never one read per card."""
    for n in range(3):
        asked_by_ben(web, f"Review {n}")
    inbox = web.harness.inbox
    unit_reads, count_reads = len(inbox.take_reads), len(inbox.take_count_reads)
    board_for(web, "ana")
    assert (len(inbox.take_reads), len(inbox.take_count_reads)) == (unit_reads, count_reads + 1)


def test_a_page_of_items_says_how_many_take_requests_each_has_from_one_read(web: Web) -> None:
    asked = [asked_by_ben(web, f"Review {n}")["id"] for n in range(2)]
    quiet = answer(create(web, who="ana", title="Glossary"), "createItem", 201)["id"]
    count_reads = len(web.harness.inbox.take_count_reads)
    listed = answer(web.client.get("/v1/items?open=true", headers=bearer("ana")), "listItems", 200)
    counts = {item["id"]: item["take_requests_open"] for item in listed["items"]}
    assert [counts[item] for item in (*asked, quiet)] == [1, 1, 0]
    assert len(web.harness.inbox.take_count_reads) == count_reads + 1


def test_a_cells_next_cards_and_a_moved_card_name_the_requester_too(web: Web) -> None:
    asked = asked_by_ben(web, "Source review for FR fees")
    project = encode("prj", web.harness.project)
    lane = next(
        iter(answer(web.client.get(f"/v1/board?project={project}", headers=bearer("ana")), "getBoard", 200)["lanes"])
    )
    page = web.client.get(f"/v1/board/cards?project={project}&lane={lane['key']}&state=ready", headers=bearer("ana"))
    assert [card["take_requested_by"] for card in answer(page, "listBoardCards", 200)["items"]] == [BEN_REF]
    move = {"after": asked["id"], "board": {"kind": "project", "id": project}}
    other = answer(create(web, who="ana", title="Glossary"), "createItem", 201)
    answer(web.client.post(f"/v1/items/{other['id']}:move", headers=bearer("ana"), json=move), "moveItem", 200)
    back = {"before": other["id"], "board": {"kind": "project", "id": project}}
    moved = answer(web.client.post(f"/v1/items/{asked['id']}:move", headers=bearer("ana"), json=back), "moveItem", 200)
    assert moved["card"]["take_requested_by"] == BEN_REF


def test_a_past_board_names_nobody_before_the_request_was_opened(web: Web) -> None:
    item = answer(create(web, who="ana", title="Source review", assignee_member=encode("mbr", DANA)), "createItem", 201)
    web.harness.history.take(3)
    web.harness.inbox.keep(3)
    assert web.client.post(f"/v1/items/{item['id']}:take", headers=bearer("ben")).status_code == 200
    assert board_for(web, "ana", "&as_of=3")[item["id"]]["take_requested_by"] is None
    assert board_for(web, "ana")[item["id"]]["take_requested_by"] == BEN_REF


async def test_a_request_filed_under_a_project_the_reader_may_not_see_stays_hidden(web: Web) -> None:
    """AC-365 (in part: queue length of the visible wait): Waits of a project you may not see stay hidden."""
    asked = asked_by_ben(web, "Source review for FR fees")
    hidden = await web.harness.portfolio.register_project(
        principal(ANA),
        ProjectRegistration(key="acme/treasury", name="Treasury", team_id=TEAM, visibility="team"),
    )
    [request] = web.harness.inbox.takes.values()
    request.project_id = hidden.project.id  # a request carries its own project: the card's must not unhide it
    assert board_for(web, "carl")[asked["id"]]["take_requested_by"] is None  # Carl is outside the team
    assert board_for(web, "ana")[asked["id"]]["take_requested_by"] == BEN_REF
    request.project_id = uuid.uuid4()  # a project nobody may see answers the same
    assert board_for(web, "ana")[asked["id"]]["take_requested_by"] is None


async def test_the_readers_own_request_filed_under_a_project_they_no_longer_see_still_says_they_asked(web: Web) -> None:
    asked = asked_by_ben(web, "Source review for FR fees")
    [request] = web.harness.inbox.takes.values()
    request.project_id = uuid.uuid4()  # the project it was filed under is one Ben may no longer see
    card = board_for(web, "ben")[asked["id"]]
    # His own request is his to know; whom it names stays hidden as for any reader of that project.
    assert (card["take_requested"], card["take_requested_by"]) == (True, None)


async def moved_out_after_ben_asked(web: Web, *, visibility: str) -> tuple[str, dict[str, Any]]:
    """Dana's item, which Ben asks to take, then moved out of its project to an initiative's own work (no project):
    the request keeps the project it was filed under, here one nobody may see, and the initiative's only member
    project has ``visibility``, which decides who may read the item now."""
    item = asked_by_ben(web, "Compare card fees")
    member = web.harness.project
    if visibility == "team":
        registered = await web.harness.portfolio.register_project(
            principal(ANA),
            ProjectRegistration(key="acme/treasury", name="Treasury", team_id=TEAM, visibility="team"),
        )
        member = registered.project.id
    created = await web.harness.portfolio.create_initiative(
        principal(ANA), slug=f"fees-{visibility}", name="Card fees", project_ids=[member]
    )
    stored = web.harness.items.stored(item["id"])
    stored.project_id, stored.initiative_id = None, created.initiative.id
    [request] = web.harness.inbox.takes.values()
    request.project_id = uuid.uuid4()
    return encode("ini", created.initiative.id), item


async def test_a_take_request_on_an_item_without_a_project_names_its_requester_to_a_reader_of_the_item(
    web: Web,
) -> None:
    initiative, item = await moved_out_after_ben_asked(web, visibility="organization")
    board = web.client.get(f"/v1/board?initiative={initiative}", headers=bearer("carl"))
    assert cards_of(answer(board, "getBoard", 200))[item["id"]]["take_requested_by"] == BEN_REF


async def test_a_take_request_on_an_item_without_a_project_stays_hidden_from_a_reader_who_may_not_see_it(
    web: Web,
) -> None:
    initiative, item = await moved_out_after_ben_asked(web, visibility="team")
    hidden = web.client.get(f"/v1/board?initiative={initiative}", headers=bearer("carl"))  # Carl is outside the team
    seen = web.client.get(f"/v1/board?initiative={initiative}", headers=bearer("ana"))
    assert answer(hidden, "getBoard", 404)["slug"] == "not-found"
    assert item["id"] not in str(hidden.json())
    assert "Ben" not in str(hidden.json())
    assert cards_of(answer(seen, "getBoard", 200))[item["id"]]["take_requested_by"] == BEN_REF
