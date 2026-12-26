"""Work in progress changes hands by handing it over (R54.7, R54.8, R24.5): a maintainer delegates an item whose lock
another member holds, with a reason; the holder's lock is released, the item goes back to ready with the new
responsible, and both people are told in their inbox, the new one with the reason."""

# ruff: noqa: F811  (each test takes the imported ``web`` fixture as its argument)

from baton_protocol.ids import encode
from packages.server.tests.unit.work.test_work_services import ANA, BEN
from packages.server.tests.unit.work.test_work_services import CARL_IN_PROJECT as DANA
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_work import Web, create, web  # noqa: F401  (the work web fixture)

FR_SECTION = "Ben moves to the FR section"


def test_a_maintainer_delegating_an_item_under_another_members_lock_releases_it_and_makes_the_new_person_responsible(
    web: Web,
) -> None:
    """AC-296 (R54.7, R54.8): Ben starts DOC-3 and holds its lock; Ana, a maintainer, delegates DOC-3 to Dana with
    the reason "Ben moves to the FR section"; Ben's lock is released, Dana is responsible for DOC-3, back in ready,
    Dana's inbox gets it with the reason and Ben's says it is no longer his."""
    doc3 = answer(create(web, who="ben", title="Draft the DE section"), "createItem", 201)
    started = web.client.post(f"/v1/items/{doc3['id']}/transitions", headers=bearer("ben"), json={"event": "start"})
    assert answer(started, "transitionItem", 200)["lock"]["holder"]["id"] == encode("mbr", BEN)
    locks = web.harness.locks
    (item_id,) = locks.locks

    delegated = web.client.post(
        f"/v1/items/{doc3['id']}:delegate",
        headers=bearer("ana"),
        json={"to": encode("mbr", DANA), "reason": FR_SECTION},
    )

    item = answer(delegated, "delegateItem", 200)
    assert (item["assignee"]["member"]["id"], item["state"], item["lock"]) == (encode("mbr", DANA), "ready", None)
    assert (locks.locks, locks.released) == ({}, [(item_id, "released")])
    inbox, doc = web.harness.inbox, doc3["id"]
    assert inbox.summaries == [
        ((DANA,), "delegated_item", f"{doc} delegated to you"),
        ((BEN,), "assignment", f"{doc} is no longer yours, changed by Ana"),
    ]
    assert inbox.reasons == [((DANA,), FR_SECTION, ANA), ((BEN,), FR_SECTION, ANA)]
