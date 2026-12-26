"""A merge closes the branch's items (R24.7): each closed item's changelog line names the merge's pull request and
its commit, as item.transitioned records them with the event merged (contracts/events.md)."""

from baton_protocol.ids import encode
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_work import Web, create, web  # noqa: F401

PULL_51 = "https://github.com/acme/payments/pull/51"
MERGE = "c" * 40


def test_a_reported_merge_closes_the_branchs_items_and_their_changelogs_name_the_pull_request_and_commit(
    web: Web,  # noqa: F811
) -> None:
    """AC-96: A merge closes the branch's items: T-1 and T-2 are linked to fix/refund-rounding; the merge of pull
    request 51 into main is reported; both are done and their changelogs name pull request 51 and the merge commit."""
    ids = []
    for title in ("Round refunds half up", "Show rounded refunds"):
        created = answer(create(web, who="ben", title=title), "createItem", 201)
        started = web.client.post(
            f"/v1/items/{created['id']}/transitions",
            headers=bearer("ben"),
            json={"event": "start", "branch": "fix/refund-rounding"},
        )
        answer(started, "transitionItem", 200)
        ids.append(created["id"])
    merge = {
        "project": encode("prj", web.harness.project),
        "branch": "fix/refund-rounding",
        "into": "main",
        "merge_commit": MERGE,
        "pull_request": PULL_51,
    }
    assert sorted(
        answer(web.client.post("/v1/merges", headers=bearer("ana"), json=merge), "reportMerge", 200)["items_closed"]
    ) == sorted(ids)
    for item in ids:
        assert answer(web.client.get(f"/v1/items/{item}", headers=bearer("ana")), "getItem", 200)["state"] == "done"
        line = answer(web.client.get(f"/v1/items/{item}/changelog", headers=bearer("ana")), "listItemChangelog", 200)[
            "items"
        ][0]
        assert (line["change"]["event"], line["change"].get("pull_request"), line["change"].get("merge_commit")) == (
            "merged",
            PULL_51,
            MERGE,
        )
