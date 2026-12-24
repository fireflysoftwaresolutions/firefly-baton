"""A change against an old version of a work item is refused with the current item (R23.4): the 412
``stale-version`` answer's ``current`` is the item as ``getItem`` reads it, so the client can apply its change again."""

from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_work import Web, create, web  # noqa: F401


def test_bens_title_change_on_version_4_is_refused_with_anas_priority_at_version_5(web: Web) -> None:  # noqa: F811
    """AC-67: A change against an old version is refused: T-1 is at version 4 and Ana and Ben read it there; Ana
    changes its priority (version 5), then Ben's title change based on version 4 is refused with 412, carrying the
    item at version 5, and the item keeps Ana's change."""
    created = answer(create(web), "createItem", 201)
    path = f"/v1/items/{created['id']}"
    for version, priority in ((1, "high"), (2, "low"), (3, "normal")):
        changed = web.client.patch(
            path, headers=bearer("ben", **{"If-Match": f'"{version}"'}), json={"priority": priority}
        )
        answer(changed, "updateItem", 200)
    anas = web.client.patch(path, headers=bearer("ana", **{"If-Match": '"4"'}), json={"priority": "high"})
    assert answer(anas, "updateItem", 200)["version"] == 5
    retitle = {"title": "Export invoices as CSV", "reason": "finance asked for CSV"}
    bens = web.client.patch(path, headers=bearer("ben", **{"If-Match": '"4"'}), json=retitle)
    refused = answer(bens, "updateItem", 412)
    read = answer(web.client.get(path, headers=bearer("ben")), "getItem", 200)
    assert refused["slug"] == "stale-version"
    assert refused.get("current") == read
    assert (read["version"], read["title"], read["priority"]) == (5, "Export invoices", "high")
