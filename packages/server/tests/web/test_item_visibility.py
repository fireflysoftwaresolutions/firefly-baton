"""getItem tells nothing about an item the caller may not see (R1.5, CWE-204): a member outside a team-only project
gets the very answer an unknown id gets, so the answer does not reveal that the item exists."""

# ruff: noqa: F811  (each test takes the imported ``web`` fixture as its argument)

from baton_protocol.ids import encode
from baton_server.portfolio.application.services import ProjectRegistration
from packages.server.tests.unit.work.test_work_services import ANA, TEAM, principal
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_work import Web, create, web  # noqa: F401  (the work web fixture)


async def test_an_item_of_a_project_the_caller_may_not_see_answers_as_an_unknown_id(web: Web) -> None:
    hidden = await web.harness.portfolio.register_project(
        principal(ANA), ProjectRegistration(key="acme/treasury", name="Treasury", team_id=TEAM, visibility="team")
    )
    item = answer(create(web, who="ana", project=encode("prj", hidden.project.id)), "createItem", 201)
    assert answer(web.client.get(f"/v1/items/{item['id']}", headers=bearer("ana")), "getItem", 200)["id"] == item["id"]
    outside = answer(web.client.get(f"/v1/items/{item['id']}", headers=bearer("carl")), "getItem", 404)
    unknown = answer(web.client.get("/v1/items/T-ihu5cyodam75", headers=bearer("carl")), "getItem", 404)
    assert outside["detail"] == unknown["detail"] == "No such work item."
    assert {key: value for key, value in outside.items() if key != "instance"} == {
        key: value for key, value in unknown.items() if key != "instance"
    }
