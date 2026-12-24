"""An item on a withdrawn template version keeps working under it (AC-282, R48.4, R48.2): Market brief version 2,
withdrawn and fixed by version 3, still governs MB-5, which was written under it; a change of MB-5's due date and its
close are accepted under version 2 and leave it there, while a new item naming version 2 is refused naming version 3."""

# ruff: noqa: F811  (each test takes the imported ``web`` fixture as its argument)

from typing import Any

from baton_server.registry.domain.refs import SchemaRef
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_work import MARKET_BRIEF, Web, create, market_brief, web  # noqa: F401

VERSION_2, VERSION_3 = "org:item-type/market-brief@2", "org:item-type/market-brief@3"


async def test_an_item_on_a_withdrawn_version_changes_and_closes_under_it_and_a_new_item_naming_it_is_refused(
    web: Web,
) -> None:
    """AC-282 (R48.4, R48.2): MB-5 was written under Market brief version 2, which names its field "regoin" by
    mistake and is withdrawn and fixed by version 3; Ana changes MB-5's due date, starts it and closes it done, and
    every change is accepted with MB-5 still on version 2 and its "regoin" kept; Ben's new item naming version 2 is
    refused with 422 naming version 3."""
    omar = await market_brief(web)
    registry = web.harness.registry.service
    typo: dict[str, Any] = {
        **MARKET_BRIEF,
        "fields": [{"name": "regoin", "label": "Region", "value_kind": "text", "required": True}],
    }
    await registry.update_item_type(omar, "market-brief", based_on=1, reason="briefs name their region", template=typo)
    mb5 = answer(
        create(web, who="ana", type="market-brief", title="EU outlook", fields={"regoin": "EU"}), "createItem", 201
    )
    await registry.update_item_type(
        omar, "market-brief", based_on=2, reason="fix the region's name", template=MARKET_BRIEF
    )
    await registry.withdraw(
        omar, SchemaRef.parse(VERSION_2), fixed_by=SchemaRef.parse(VERSION_3), reason="version 2 misspells region"
    )

    dated = web.client.patch(
        f"/v1/items/{mb5['id']}", headers=bearer("ana", **{"If-Match": '"1"'}), json={"due_date": "2027-01-29"}
    )
    moved = [
        web.client.post(f"/v1/items/{mb5['id']}/transitions", headers=bearer("ana"), json={"event": event})
        for event in ("start", "done")
    ]
    refused = create(
        web, who="ben", type="market-brief", title="DE outlook", template=VERSION_2, fields={"regoin": "DE"}
    )

    changed = answer(dated, "updateItem", 200)
    assert (changed["due_date"], changed["template"]) == ("2027-01-29", VERSION_2)
    states = [answer(response, "transitionItem", 200) for response in moved]
    assert [(body["state"], body["template"]) for body in states] == [("in_progress", VERSION_2), ("done", VERSION_2)]
    read = answer(web.client.get(f"/v1/items/{mb5['id']}", headers=bearer("ben")), "getItem", 200)
    assert (read["template"], read["fields"], read["due_date"]) == (VERSION_2, {"regoin": "EU"}, "2027-01-29")
    problem = answer(refused, "createItem", 422)
    assert (problem["slug"], problem["fixed_by"]) == ("schema-withdrawn", VERSION_3)
