"""My work's steps (R57.14 to R57.17, AC-414 to AC-421, D470, D472, D473) against the running server on PostgreSQL 17.

AC-414: Lea Park, with capacity 5, is responsible for 3 open items of the market study. Ana Ruiz owns a run of the
market research playbook for the item "EU pricing study", due Jan 15, in the study's plan: its step 6 "Fact check" is
running and its step 7 "Write the report", which waits for it, is pending with nobody on it. Ana gives step 7 to Lea
(``assignStep``, as its handler runs it), and Lea reads My work (``listAssignments``) and the plan's people
(``getPlanWork``). The console's row reads "EU pricing study", "7 Write the report", Pending, "Waits for 6 Fact
check" and Jan 15, from what the unit holds: its item, number, name, state, waits_for and due date.

The other criteria follow the same study: an approval step listed once (AC-415), an agent's step under its person
(AC-416), team work left in the Inbox and counted apart (AC-417), a step taken back (AC-418), a member who leaves the
team (AC-419), a contributor lowered to viewer (AC-420) and a run with no item (AC-421). Each reads the context line's
counts, which equal the units listed.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Callable, Mapping
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from baton_server.execution.application.assignments import AssigneeSpec, RoleChange
from baton_server.execution.application.runs import RunService
from baton_server.execution.application.takes import StepTakes
from baton_server.identity.application.teams import TeamService
from baton_server.identity.domain.tokens import TokenKind
from baton_server.portfolio.application.services import PortfolioService
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Surface
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_assignments import Study, human, listed, step_unit
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Member, Running, add_member
from packages.server.tests.mcp.support import http
from packages.server.tests.web.support import schema_named, validate

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization = served.port, served.application, served.organization
issue, start_session = served.issue, served.start_session

JAN_15 = dt.date(2027, 1, 15)


async def given_step_seven_to_lea(
    study: Study, organization: Organization, issue: Callable[..., Any], baton: Any
) -> dict[str, Any]:
    """The world of AC-414, up to Ana's Give to… on step 7; answers what the test reads back."""
    ana = organization.member_id
    lea: Member = await add_member(baton, organization, "Lea Park")
    await study.sql(
        "UPDATE baton.members SET capacity = 5 WHERE org_id = :o AND id = :m", o=organization.id, m=lea.member_id
    )
    ana_token = await issue(organization)
    plan_human, plan = await study.plan(ana_token, "EU pricing: the interim readout")
    for tag, title in (("lea1", "Pricing page copy"), ("lea2", "Interview notes, France"), ("lea3", "Sources list")):
        await study.item(human(tag), title, member=lea.member_id, accountable=ana)
    pricing = await study.item(human("ana8"), "EU pricing study", due=JAN_15, member=ana, accountable=ana, plan=plan)
    run = await study.run(ana, organization.agent_id, plan=plan)
    await study.sql(
        "UPDATE baton.progress_runs SET item_id = :i WHERE org_id = :o AND id = :r", i=pricing, o=organization.id, r=run
    )
    # The market research steps of the run, as its playbook numbers them: five done, the fact check running.
    for number, name in enumerate(
        ("Frame the question", "Plan the sources", "Collect sources", "Screen sources", "Extract findings"), start=1
    ):
        await study.step(run, number, name, state="done", member=ana, accountable=ana)
    fact_check = await study.step(run, 6, "Fact check", state="running", member=ana, accountable=ana)
    report = await study.step(run, 7, "Write the report", accountable=ana)
    await study.step(run, 8, "Review and approve", member=ana, accountable=ana)
    await study.sql(
        "INSERT INTO baton.step_dependencies (org_id, step_id, depends_on) VALUES (:o, :s, :d)",
        o=organization.id,
        s=report,
        d=fact_check,
    )
    # Give to… in the console: Ana herself, never one of her agents (ADR 0047), as assignStep's handler runs it.
    give = RoleChange(responsible=AssigneeSpec(member_id=lea.member_id))

    async def work() -> None:
        await study.application.bean(RunService).assign_step(
            console_person(organization, ana), run, report, give, base_version=None
        )

    await study.application.in_unit(organization.id, ana, work)
    run_id, step_id = encode("run", run), encode("stp", report)
    return {
        "lea": lea,
        "lea_token": await issue(organization, member=lea),
        "ana_token": ana_token,
        "plan": plan_human,
        "run": run_id,
        "step": f"step:{step_id}",
        "fact_check": encode("stp", fact_check),
    }


def console_person(org: Organization, member_id: uuid.UUID) -> Principal:
    """A person signed in to the console: the member themselves."""
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=ALL_SCOPES,
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member_id,
        org_role=OrgRole.MEMBER,
        console_session_id=uuid.uuid4(),
    )


def step_row(page: Mapping[str, Any], unit: str) -> dict[str, Any]:
    rows = [row for row in page["items"] if row["unit"] == unit]
    assert len(rows) == 1, f"My work lists {unit} {len(rows)} times: {page['items']}"
    return dict(rows[0])


async def test_a_step_given_to_lea_is_listed_once_in_her_my_work_beside_her_three_items(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    study = Study(application, organization, baton)
    world = await given_step_seven_to_lea(study, organization, issue, baton)

    units, page = await listed(application, world["lea_token"])

    # Jan 15 is the step's due date, its item's; Lea's items have none, so they follow it.
    assert units == [world["step"], *(f"item:{human(tag)}" for tag in ("lea1", "lea2", "lea3"))]
    row = step_row(page, world["step"])
    assert (row["kind"], row["number"], row["title"], row["state"]) == ("step", 7, "Write the report", "pending")
    assert (row["run"], row["project"], row["plan"]) == (
        world["run"],
        encode("prj", organization.project_id),
        world["plan"],
    )
    assert row["responsible"]["member"]["id"] == encode("mbr", world["lea"].member_id)
    assert row["item"] == {"id": human("ana8"), "title": "EU pricing study"}
    assert row["waits_for"] == {"number": 6, "name": "Fact check"}
    assert row["run_goal"]["text"] == "Size the EU card market"
    assert row["item_type"] is None
    assert page["counts"] == {"items": 3, "steps": 1, "team_items": 0, "team_steps": 0}
    first_item = page["items"][1]
    assert first_item["item_type"]["key"] == "research"
    assert (first_item["item"], first_item["run_goal"], first_item["waits_for"]) == (None, None, None)


async def test_the_run_says_what_step_seven_waits_for_and_whose_item_it_serves(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """What the row's caption ("EU pricing study") and its "Waits for 6 Fact check" are read from."""
    study = Study(application, organization, baton)
    world = await given_step_seven_to_lea(study, organization, issue, baton)

    async with http(world["lea_token"]) as client:
        response = await client.get(f"{application.url}/v1/runs/{world['run']}")
    assert response.status_code == 200, response.text
    run = response.json()
    validate(run, schema_named("Run"))
    steps = {step["number"]: step for step in run["steps"]}
    assert (steps[6]["name"], steps[6]["state"]) == ("Fact check", "running")
    assert (steps[7]["state"], steps[7]["depends_on"]) == ("pending", [6])
    assert run["item"] == human("ana8")
    async with http(world["lea_token"]) as client:
        item = await client.get(f"{application.url}/v1/items/{run['item']}")
    assert (item.status_code, item.json()["title"]) == (200, "EU pricing study"), item.text


async def test_the_plans_work_and_a_distribution_preview_name_step_sevens_item_goal_and_what_it_waits_for(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """Who does what and a preview of a distribution read step 7 as My work does (D580): "EU pricing study" due Jan
    15, the run's goal and "Waits for 6 Fact check"; the fact check itself, which runs, waits for nothing."""
    study = Study(application, organization, baton)
    world = await given_step_seven_to_lea(study, organization, issue, baton)

    async with http(world["ana_token"]) as client:
        work = await client.get(f"{application.url}/v1/plans/{world['plan']}/work")
        preview = await client.get(
            f"{application.url}/v1/plans/{world['plan']}/distribution",
            params={"by": "load", "reassign_not_started": "true"},
        )
    assert work.status_code == 200, work.text
    assert preview.status_code == 200, preview.text
    validate(work.json(), schema_named("PlanWork"))
    validate(preview.json(), schema_named("DistributionPreview"))
    previewed = {unit["unit"]["unit"]: unit["unit"] for unit in preview.json()["units"]}
    for units in ({unit["unit"]: unit for unit in work.json()["units"]}, previewed):
        report, fact_check = units[world["step"]], units[f"step:{world['fact_check']}"]
        assert report["item"] == {"id": human("ana8"), "title": "EU pricing study"}
        assert report["due_date"] == JAN_15.isoformat()
        assert report["run_goal"]["text"] == "Size the EU card market"
        assert report["waits_for"] == {"number": 6, "name": "Fact check"}
        assert (fact_check["item"], fact_check["waits_for"]) == (report["item"], None)


async def test_leas_load_on_the_plan_counts_the_step_she_was_given(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """People on this plan reads "4 of 5": her 3 items and step 7, against her capacity of 5."""
    study = Study(application, organization, baton)
    world = await given_step_seven_to_lea(study, organization, issue, baton)

    async with http(world["ana_token"]) as client:
        response = await client.get(f"{application.url}/v1/plans/{world['plan']}/work")
    assert response.status_code == 200, response.text
    loads = {row["person"]["id"]: row["load"] for row in response.json()["totals"]["load"]}
    lea = loads[encode("mbr", world["lea"].member_id)]
    assert (lea["open"], lea["capacity"]) == (4, 5)


async def test_a_step_in_my_work_shows_the_due_date_of_the_item_its_run_serves(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """D473: step 7 shows Jan 15, the due date of "EU pricing study"."""
    study = Study(application, organization, baton)
    world = await given_step_seven_to_lea(study, organization, issue, baton)

    _, page = await listed(application, world["lea_token"])

    assert step_row(page, world["step"])["due_date"] == JAN_15.isoformat()


def counts(page: Mapping[str, Any]) -> tuple[int, int, int, int]:
    """The context line's counts: items, steps, team items, team steps."""
    found = page["counts"]
    assert found is not None, "the first page of the default read carries counts"
    return found["items"], found["steps"], found["team_items"], found["team_steps"]


async def stepped_up_person(application: Running, org: Organization, member_id: uuid.UUID) -> Principal:
    """A person signed in to the console under 15 minutes ago (a lead's team change, a maintainer's grant)."""
    now = await application.bean(DatabaseClock).now()
    return dataclasses.replace(console_person(org, member_id), step_up_until=now + dt.timedelta(minutes=10))


async def team(study: Study, name: str, **roles: uuid.UUID) -> uuid.UUID:
    """A team with each named member in its role (``lead``, ``member`` or ``viewer``, by keyword prefix)."""
    team_id = uuid.uuid4()
    await study.sql("INSERT INTO baton.teams (org_id, id, name) VALUES (:o, :t, :n)", o=study.org.id, t=team_id, n=name)
    for key, member_id in roles.items():
        await study.sql(
            "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES (:o, :t, :m, :r)",
            o=study.org.id,
            t=team_id,
            m=member_id,
            r=key.split("_")[0],
        )
    return team_id


async def owned_project(study: Study, team_id: uuid.UUID, name: str) -> uuid.UUID:
    """A project ``team_id`` owns, visible to that team only (and the admins)."""
    project = uuid.uuid4()
    await study.sql(
        "INSERT INTO baton.projects (org_id, id, key, name, team_id, visibility) VALUES (:o, :p, :k, :n, :t, 'team')",
        o=study.org.id,
        p=project,
        k=f"{study.org.slug}/{name.lower().replace(' ', '-')}",
        n=name,
        t=team_id,
    )
    return project


async def request(study: Study, kind: str, unit: str, *, sender: uuid.UUID, to: uuid.UUID) -> None:
    """An open request in ``to``'s Inbox about ``unit`` (a step approval, a take)."""
    note = uuid7()
    await study.sql(
        "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
        "VALUES (:o, :t, 'note', :m, 'Every exit criterion is met but the approval', :salt, :c)",
        o=study.org.id,
        t=note,
        m=sender,
        salt=b"s" * 16,
        c=b"c" * 32,
    )
    await study.sql(
        "INSERT INTO baton.requests (org_id, id, kind, project_id, subject_ref, from_member_id, to_member_id, "
        "text_id, due_at, from_trust) VALUES (:o, :r, :k, :p, :s, :f, :a, :t, now() + interval '2 days', 'console')",
        o=study.org.id,
        r=uuid7(),
        k=kind,
        p=study.org.project_id,
        s=unit,
        f=sender,
        a=to,
        t=note,
    )


async def test_an_approval_step_is_listed_once_and_an_approval_request_alone_is_not_listed(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-415: step 8 "Review and approve" is Lea's and running, its approval request in her Inbox; Cara's step 6
    "Evaluate against the success criterion" is Cara's, and its approval request is in Lea's Inbox too."""
    study = Study(application, organization, baton)
    ana, lea = organization.member_id, await add_member(baton, organization, "Lea Park")
    cara = await add_member(baton, organization, "Cara Diaz")
    market = await study.run(ana, organization.agent_id)
    review = await study.step(market, 8, "Review and approve", state="running", member=lea.member_id)
    analysis = await study.run(cara.member_id, cara.agent_id, goal_text="Explain the Q4 churn rise")
    evaluate = await study.step(
        analysis, 6, "Evaluate against the success criterion", state="running", member=cara.member_id
    )
    await request(study, "approval", step_unit(review), sender=ana, to=lea.member_id)
    await request(study, "approval", step_unit(evaluate), sender=cara.member_id, to=lea.member_id)

    units, page = await listed(application, await issue(organization, member=lea))

    assert units == [step_unit(review)]
    assert page["items"][0]["state"] == "running"
    assert counts(page) == (0, 1, 0, 0)


async def test_a_step_an_agent_of_the_reader_holds_shows_the_person_first(
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    """AC-416: step 5 "Extract findings with citations" runs with Ana's agent responsible; Ana's My work and her
    agent's (``baton_assignments`` reads the same operation) list it, and Ana's counts it."""
    study = Study(application, organization, baton)
    ana = organization.member_id
    study_team = await team(study, "Market study 416", lead=ana)
    project = await owned_project(study, study_team, "Market study 416")
    run = await study.run(ana, organization.agent_id, project=project)
    extract = await study.step(
        run, 5, "Extract findings with citations", state="running", member=ana, agent=organization.agent_id
    )
    as_her_agent = await issue(
        organization, kind=TokenKind.SESSION, session_id=await start_session(await issue(organization), organization)
    )

    units, page = await listed(application, await issue(organization), project=encode("prj", project))
    agents, _ = await listed(application, as_her_agent, project=encode("prj", project))

    assert units == agents == [step_unit(extract)]
    responsible = page["items"][0]["responsible"]
    assert (responsible["kind"], responsible["member"]["id"]) == ("agent", encode("mbr", ana))
    assert responsible["agent"]["id"] == encode("agt", organization.agent_id)
    assert counts(page) == (0, 1, 0, 0)


async def test_work_given_to_a_team_waits_in_the_inbox_and_is_counted_apart_until_someone_takes_it(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-417: step 6 "Fact check" is given to the Research team, which Lea leads and Ana belongs to; Raj only views
    the team, so its work is never his to count."""
    study = Study(application, organization, baton)
    owner = organization.member_id
    lea, ana = await add_member(baton, organization, "Lea Park"), await add_member(baton, organization, "Ana Ruiz")
    raj = await add_member(baton, organization, "Raj Mehta")
    research = await team(study, "Research", lead=lea.member_id, member=ana.member_id, viewer=raj.member_id)
    run = await study.run(owner, organization.agent_id)
    fact_check = await study.step(run, 6, "Fact check", team=research)
    leas, rajs = await issue(organization, member=lea), await issue(organization, member=raj)

    before, waiting = await listed(application, leas)
    _, viewing = await listed(application, rajs)

    async def take() -> None:
        await application.bean(StepTakes).take(
            console_person(organization, ana.member_id), run, fact_check, for_person=True, note=None, based_on=None
        )

    await application.in_unit(organization.id, ana.member_id, take)
    taken, anas = await listed(application, await issue(organization, member=ana))
    _, after = await listed(application, leas)

    assert before == []
    assert counts(waiting) == (0, 0, 0, 1)
    assert counts(viewing) == (0, 0, 0, 0)
    assert taken == [step_unit(fact_check)]
    assert counts(anas) == (0, 1, 0, 0)
    assert counts(after) == (0, 0, 0, 0)


async def test_a_step_given_and_then_taken_back_leaves_the_receivers_my_work(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-418: Ana, the run's owner, gives step 7 back to herself; Lea's My work and her load drop by one together."""
    study = Study(application, organization, baton)
    world = await given_step_seven_to_lea(study, organization, issue, baton)
    ana, run = organization.member_id, decode(world["run"], "run")
    await study.sql(  # Ana works in the study herself, so the step may come back to her
        "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES (:o, :t, :m, 'member') "
        "ON CONFLICT DO NOTHING",
        o=organization.id,
        t=organization.team_id,
        m=ana,
    )
    back = RoleChange(responsible=AssigneeSpec(member_id=ana), reason="Lea is out this week; I will write it")

    async def take_back() -> None:
        await application.bean(RunService).assign_step(
            console_person(organization, ana),
            run,
            decode(world["step"].removeprefix("step:"), "stp"),
            back,
            base_version=None,
        )

    await application.in_unit(organization.id, ana, take_back)
    await study.sql(  # one of Lea's items is in the plan, so the plan's people keep her row
        "UPDATE baton.work_items SET plan_id = (SELECT id FROM baton.plans WHERE org_id = :o AND human_id = :p) "
        "WHERE org_id = :o AND human_id = :h",
        o=organization.id,
        p=world["plan"],
        h=human("lea1"),
    )
    leas, page = await listed(application, world["lea_token"])
    anas = await every_unit(application, world["ana_token"])
    async with http(world["ana_token"]) as client:
        work = await client.get(f"{application.url}/v1/plans/{world['plan']}/work")
    loads = {row["person"]["id"]: row["load"] for row in work.json()["totals"]["load"]}

    assert world["step"] not in leas
    assert counts(page) == (3, 0, 0, 0)
    assert loads[encode("mbr", world["lea"].member_id)]["open"] == 3
    assert world["step"] in anas


async def test_a_member_who_leaves_the_team_hands_their_steps_to_the_person_named(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-419: Ben holds step 5 of Ana's run in the Research team's project and no grant there; Lea removes him from
    the team and names herself to take his work."""
    study = Study(application, organization, baton)
    ana = organization.member_id
    lea, ben = await add_member(baton, organization, "Lea Park"), await add_member(baton, organization, "Ben Okafor")
    research = await team(study, "Research 419", lead=lea.member_id, member=ben.member_id)
    project = await owned_project(study, research, "Market study 419")
    run = await study.run(ana, organization.agent_id, project=project)
    extract = await study.step(run, 5, "Extract findings with citations", member=ben.member_id)

    async def remove() -> None:
        lead = await stepped_up_person(application, organization, lea.member_id)
        await application.bean(TeamService).remove_member(
            lead, research, ben.member_id, reason="Ben moves to the Ledger team in January", work_to=lea.member_id
        )

    await application.in_unit(organization.id, lea.member_id, remove)
    leas, page = await listed(application, await issue(organization, member=lea), project=encode("prj", project))
    bens = await every_unit(application, await issue(organization, member=ben))

    assert leas == [step_unit(extract)]
    assert counts(page) == (0, 1, 0, 0)
    assert step_unit(extract) not in bens


async def test_a_viewers_my_work_lists_nothing_of_the_project_they_view(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-420: Raj's contributor grant on the study is lowered to viewer; Lea, who leads its team, takes his item
    "Pricing page copy" and his step 2."""
    study = Study(application, organization, baton)
    ana = organization.member_id
    lea, raj = await add_member(baton, organization, "Lea Park"), await add_member(baton, organization, "Raj Mehta")
    owners = await team(study, "Market study team 420", lead=lea.member_id)
    project = await owned_project(study, owners, "Market study 420")
    await study.sql(
        "INSERT INTO baton.project_grants (org_id, project_id, member_id, role, granted_by) "
        "VALUES (:o, :p, :m, 'contributor', :g)",
        o=organization.id,
        p=project,
        m=raj.member_id,
        g=lea.member_id,
    )
    await study.item(human("raj1"), "Pricing page copy", project=project, member=raj.member_id)
    run = await study.run(ana, organization.agent_id, project=project)
    sources = await study.step(run, 2, "Plan the sources", member=raj.member_id)

    async def lower() -> None:
        maintainer = await stepped_up_person(application, organization, lea.member_id)
        await application.bean(PortfolioService).put_grant(
            maintainer,
            project,
            raj.member_id,
            role="viewer",
            reason="Raj moves to the pricing review; he reads the study from now on",
            work_to=lea.member_id,
        )

    await application.in_unit(organization.id, lea.member_id, lower)
    in_project = {"project": encode("prj", project)}
    rajs, raj_page = await listed(application, await issue(organization, member=raj), **in_project)
    leas, lea_page = await listed(application, await issue(organization, member=lea), **in_project)

    assert rajs == []
    assert counts(raj_page) == (0, 0, 0, 0)
    assert sorted(leas) == sorted([f"item:{human('raj1')}", step_unit(sources)])
    assert counts(lea_page) == (1, 1, 0, 0)


async def test_a_step_of_a_run_with_no_item_shows_the_runs_goal(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-421: Cara's run "Refresh the Q4 churn data", of no item and no plan, gives step 2 to Ana."""
    study = Study(application, organization, baton)
    cara, ana = await add_member(baton, organization, "Cara Diaz"), await add_member(baton, organization, "Ana Ruiz")
    run = await study.run(cara.member_id, cara.agent_id, goal_text="Refresh the Q4 churn data")
    validate_step = await study.step(run, 2, "Validate the extract", member=ana.member_id)

    units, page = await listed(application, await issue(organization, member=ana))

    assert units == [step_unit(validate_step)]
    row = page["items"][0]
    assert (row["number"], row["title"], row["state"]) == (2, "Validate the extract", "pending")
    assert row["run_goal"]["text"] == "Refresh the Q4 churn data"
    assert row["run_goal"]["framed"].startswith("[baton: text by Cara Diaz")
    assert (row["item"], row["due_date"], row["plan"]) == (None, None, None)
    assert counts(page) == (0, 1, 0, 0)


async def every_unit(application: Running, token: str) -> list[str]:
    """Every unit of the holder's open work, following the cursor 500 at a time."""
    units, page = await listed(application, token, limit=500)
    while page["next_cursor"] is not None:
        more, page = await listed(application, token, limit=500, cursor=page["next_cursor"])
        units += more
    return units
