"""A work item the reader may not see answers as an unknown one, whatever the operation names it: getItem,
listComments, listItemChangelog and takeItem give the same 404 and the same text for an item of a project hidden from
the reader as for an id that names nothing, so neither the board nor any of these reads tells that it exists.
"""

# ruff: noqa: F811  (each test takes the imported ``web`` fixture as its argument)

from typing import Any

from pyfly.testing.client import TestResponse

from baton_protocol.ids import encode
from baton_server.portfolio.application.services import ProjectRegistration
from packages.server.tests.unit.work.test_work_services import ANA, TEAM, principal
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_work import Web, create, web  # noqa: F401  (the work web fixture)

UNKNOWN = "T-ihu5cyodam75"


def reads_of(web: Web, ref: str) -> dict[str, TestResponse]:
    """Carl's reads and take of the item ``ref``, by the operation each answers."""
    headers = bearer("carl")
    return {
        "getItem": web.client.get(f"/v1/items/{ref}", headers=headers),
        "listComments": web.client.get(f"/v1/items/{ref}/comments", headers=headers),
        "listItemChangelog": web.client.get(f"/v1/items/{ref}/changelog", headers=headers),
        "takeItem": web.client.post(f"/v1/items/{ref}:take", headers=headers),
    }


async def hidden_item(web: Web) -> dict[str, Any]:
    """Ana's item in a project only her team sees; Carl is in another team."""
    treasury = await web.harness.portfolio.register_project(
        principal(ANA), ProjectRegistration(key="acme/treasury", name="Treasury", team_id=TEAM, visibility="team")
    )
    project = encode("prj", treasury.project.id)
    item = answer(create(web, who="ana", title="Quarterly salaries", project=project), "createItem", 201)
    comment = {"text": "The bonus column is final."}
    posted = web.client.post(f"/v1/items/{item['id']}/comments", headers=bearer("ana"), json=comment)
    answer(posted, "createComment", 201)
    return item


async def test_a_hidden_item_answers_every_read_and_take_as_an_unknown_one(web: Web) -> None:
    item = await hidden_item(web)
    hidden = reads_of(web, item["id"])
    unknown = reads_of(web, UNKNOWN)
    for operation, response in hidden.items():
        body = answer(response, operation, 404)
        assert (body["slug"], body["detail"]) == ("not-found", answer(unknown[operation], operation, 404)["detail"])
        assert "Quarterly salaries" not in str(body)
        assert "bonus" not in str(body)
    read = answer(web.client.get(f"/v1/items/{item['id']}", headers=bearer("ana")), "getItem", 200)
    assert read["title"] == "Quarterly salaries"  # its own team still reads it
