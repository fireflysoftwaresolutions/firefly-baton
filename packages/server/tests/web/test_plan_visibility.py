"""A plan the caller may not see answers exactly as an unknown plan does (R1.5, CWE-204): getPlan, its revisions, its
work, adding work to it and supersedePlan, on the plan superseded and on its successor, give a member outside a
team-only project the very problem an unknown id gets, so no answer tells that the plan exists.

The hidden plan is the treasury team's cash forecast, in a project only Ana's team sees. Carl leads the web team: he
sees the organization's projects and maintains the web team's own research project, never the treasury's."""

# ruff: noqa: F811  (each test takes the imported ``web`` fixture as its argument)

from typing import Any

from baton_protocol.ids import encode
from baton_server.portfolio.application.services import ProjectRegistration
from packages.server.tests.unit.work.test_work_services import ANA, CARL, OTHER_TEAM, TEAM, principal
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_work import Web, create, web  # noqa: F401  (the work web fixture)

UNKNOWN = "P-ihu5cyodam75"
BODY = "# Cash forecast\n\n## R1 Inflows\n\nThe first quarter's receipts by week.\n"
WHY = "the web team's research plan replaces it"


async def new_plan(web: Web, who: str, project_id: Any, *, kind: str = "plan", title: str = "Q1 cash forecast") -> str:
    """A plan of ``project_id``, created through createPlan as the console's plan form sends it."""
    sent = {"kind": kind, "title": title, "body": BODY, "project": encode("prj", project_id)}
    return str(answer(web.client.post("/v1/plans", headers=bearer(who), json=sent), "createPlan", 201)["id"])


async def hidden_plan(web: Web, *, kind: str = "plan") -> str:
    """A plan of a project only Ana's team sees, which Carl may not see."""
    treasury = await web.harness.portfolio.register_project(
        principal(ANA), ProjectRegistration(key="acme/treasury", name="Treasury", team_id=TEAM, visibility="team")
    )
    plan = await new_plan(web, "ana", treasury.project.id, kind=kind)
    assert answer(web.client.get(f"/v1/plans/{plan}", headers=bearer("ana")), "getPlan", 200)["id"] == plan
    return plan


async def carls_plan(web: Web) -> str:
    """A plan of the web team's own project, which Carl maintains as its lead."""
    research = await web.harness.portfolio.register_project(
        principal(CARL), ProjectRegistration(key="acme/research", name="Research", team_id=OTHER_TEAM)
    )
    return await new_plan(web, "carl", research.project.id, title="Checkout research")


def same_problem(hidden: dict[str, Any], unknown: dict[str, Any]) -> None:
    """The two answers are one problem: the same type, title, status and detail, every field but the instance."""
    assert hidden["detail"] == unknown["detail"] == "No such plan."
    assert {key: value for key, value in hidden.items() if key != "instance"} == {
        key: value for key, value in unknown.items() if key != "instance"
    }


async def test_get_plan_answers_a_hidden_plan_as_an_unknown_one(web: Web) -> None:
    plan = await hidden_plan(web)
    hidden = answer(web.client.get(f"/v1/plans/{plan}", headers=bearer("carl")), "getPlan", 404)
    unknown = answer(web.client.get(f"/v1/plans/{UNKNOWN}", headers=bearer("carl")), "getPlan", 404)
    same_problem(hidden, unknown)


async def test_a_hidden_plans_revisions_answer_as_an_unknown_plans(web: Web) -> None:
    plan = await hidden_plan(web)
    hidden = answer(web.client.get(f"/v1/plans/{plan}/revisions", headers=bearer("carl")), "listPlanRevisions", 404)
    unknown = answer(web.client.get(f"/v1/plans/{UNKNOWN}/revisions", headers=bearer("carl")), "listPlanRevisions", 404)
    same_problem(hidden, unknown)


async def test_a_hidden_plans_work_answers_as_an_unknown_plans(web: Web) -> None:
    plan = await hidden_plan(web)
    hidden = answer(web.client.get(f"/v1/plans/{plan}/work", headers=bearer("carl")), "getPlanWork", 404)
    unknown = answer(web.client.get(f"/v1/plans/{UNKNOWN}/work", headers=bearer("carl")), "getPlanWork", 404)
    same_problem(hidden, unknown)


async def test_adding_work_to_a_hidden_decision_record_answers_as_an_unknown_plan(web: Web) -> None:
    """An ADR holds no work, and that rule answers only someone who may see the plan."""
    plan = await hidden_plan(web, kind="adr")
    item = answer(create(web, who="ana", title="Checkout copy"), "createItem", 201)["id"]
    sent = {"items": [item], "reason": "the checkout copy belongs with this decision"}
    hidden = answer(web.client.post(f"/v1/plans/{plan}/work", headers=bearer("carl"), json=sent), "addPlanWork", 404)
    unknown = answer(
        web.client.post(f"/v1/plans/{UNKNOWN}/work", headers=bearer("carl"), json=sent), "addPlanWork", 404
    )
    same_problem(hidden, unknown)


async def test_superseding_a_hidden_plan_answers_as_superseding_an_unknown_one(web: Web) -> None:
    plan, successor = await hidden_plan(web), await carls_plan(web)
    sent = {"by": successor, "reason": WHY}
    hidden = answer(
        web.client.post(f"/v1/plans/{plan}:supersede", headers=bearer("carl"), json=sent), "supersedePlan", 404
    )
    unknown = answer(
        web.client.post(f"/v1/plans/{UNKNOWN}:supersede", headers=bearer("carl"), json=sent), "supersedePlan", 404
    )
    same_problem(hidden, unknown)


async def test_a_hidden_successor_answers_as_an_unknown_successor(web: Web) -> None:
    plan, successor = await carls_plan(web), await hidden_plan(web)
    path = f"/v1/plans/{plan}:supersede"
    hidden = answer(
        web.client.post(path, headers=bearer("carl"), json={"by": successor, "reason": WHY}), "supersedePlan", 404
    )
    unknown = answer(
        web.client.post(path, headers=bearer("carl"), json={"by": UNKNOWN, "reason": WHY}), "supersedePlan", 404
    )
    same_problem(hidden, unknown)
    assert answer(web.client.get(f"/v1/plans/{plan}", headers=bearer("carl")), "getPlan", 200)["state"] == "draft"


async def test_a_hidden_successor_answers_a_contributor_of_the_plan_as_an_unknown_successor(web: Web) -> None:
    """Whether the successor exists is decided before the rights on either plan: Carl contributes to the payments
    project without maintaining it, so his own rights would refuse the supersede, yet naming the treasury's plan
    answers him as naming no plan does."""
    await web.harness.portfolio.put_grant(principal(ANA), web.harness.project, CARL, role="contributor", reason=WHY)
    plan, successor = await new_plan(web, "ana", web.harness.project, title="Fee survey"), await hidden_plan(web)
    path = f"/v1/plans/{plan}:supersede"
    hidden = answer(
        web.client.post(path, headers=bearer("carl"), json={"by": successor, "reason": WHY}), "supersedePlan", 404
    )
    unknown = answer(
        web.client.post(path, headers=bearer("carl"), json={"by": UNKNOWN, "reason": WHY}), "supersedePlan", 404
    )
    same_problem(hidden, unknown)
    assert answer(web.client.get(f"/v1/plans/{plan}", headers=bearer("carl")), "getPlan", 200)["state"] == "draft"
