"""A closed item keeps its state (R23.6): moving a canceled item to Now is refused, and the answer names reopen."""

from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_work import Web, create, web  # noqa: F401


def test_a_canceled_item_moved_to_now_is_refused_naming_reopen_and_stays_where_it_was(web: Web) -> None:  # noqa: F811
    """AC-91: A closed item keeps its state: T-3 is canceled; Ana's move of it to Now is refused with 409
    ``transition-not-allowed`` whose allowed transitions are reopen alone, and T-3 stays canceled in its bucket."""
    created = answer(create(web, who="ana"), "createItem", 201)
    path = f"/v1/items/{created['id']}"
    cancel = {"event": "cancel", "reason": "not needed now"}
    canceled = web.client.post(f"{path}/transitions", headers=bearer("ana"), json=cancel)
    assert answer(canceled, "transitionItem", 200)["state"] == "canceled"
    move = {"bucket": "now", "reason": "we need it after all"}
    moved = web.client.patch(path, headers=bearer("ana", **{"If-Match": '"2"'}), json=move)
    refused = answer(moved, "updateItem", 409)
    read = answer(web.client.get(path, headers=bearer("ana")), "getItem", 200)
    assert (refused["slug"], refused["allowed_transitions"]) == ("transition-not-allowed", ["reopen"])
    assert (read["state"], read["bucket"], read["version"]) == ("canceled", "next", 2)


def test_a_reopen_of_a_canceled_item_without_a_reason_says_a_reopen_needs_a_reason(web: Web) -> None:  # noqa: F811
    """AC-91: A closed item keeps its state: the reopen the refusal names takes a reason, and Ana's reopen of
    canceled T-3 without one is refused saying so, and T-3 stays canceled."""
    created = answer(create(web, who="ana"), "createItem", 201)
    path = f"/v1/items/{created['id']}"
    cancel = {"event": "cancel", "reason": "not needed now"}
    answer(web.client.post(f"{path}/transitions", headers=bearer("ana"), json=cancel), "transitionItem", 200)

    reopened = web.client.post(f"{path}/transitions", headers=bearer("ana"), json={"event": "reopen"})

    refused = answer(reopened, "transitionItem", 422)
    read = answer(web.client.get(path, headers=bearer("ana")), "getItem", 200)
    assert (refused["slug"], refused["detail"]) == (
        "reason-required",
        f"A reopen of {created['id']} needs a reason of at least 10 characters.",
    )
    assert read["state"] == "canceled"
