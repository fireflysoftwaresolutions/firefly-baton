"""The team view (R31.6) and the project overview a lead reads (R31.7, R58.9): rows in name order, never by load;
load and work in progress over the projects the reader may see; work nobody holds, work whose responsible is away,
the requests waiting with their age, as the contract writes them."""

import dataclasses
import datetime as dt
import uuid

import pytest

from baton_protocol.ids import encode
from baton_server.identity.application.api import RosterRow, TeamRoster
from baton_server.identity.domain.availability import Availability
from baton_server.identity.domain.devices import Agent
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus
from baton_server.identity.domain.teams import TeamRole
from baton_server.knowledge.application.ports import OpenStep, PersonNow, WaitingRequest
from baton_server.knowledge.application.report_bodies import ReportBodies
from baton_server.knowledge.application.reports import project_overview_markdown, team_markdown
from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.principal import OrgRole
from baton_server.work.application.services import NewItem
from baton_server.work.domain.items import ItemState
from packages.server.tests.unit.knowledge.test_knowledge_services import ANA, BEN, CARL, ORG, TEAM, Harness, principal
from packages.server.tests.web.support import schema_named, validate

ANAS_AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e17000a0a0")
ANAS_CODEX = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e17000c0de")
ANAS_STUDIO = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e170005700")
ELSEWHERE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000e15e0")
"""A project of another team, where Ana's Claude Code on ana-studio ran its only session."""
STEP, RUN, REQUEST = (uuid.UUID(int=n) for n in (21, 22, 23))
CREATED = dt.datetime(2026, 12, 1, 9, tzinfo=dt.UTC)


def _member(member_id: uuid.UUID, name: str, capacity: int = 5) -> Member:
    return Member(
        org_id=ORG,
        id=member_id,
        kind=MemberKind.PERSON,
        status=MemberStatus.ACTIVE,
        org_role=OrgRole.MEMBER,
        display_name=name,
        created_at=CREATED,
        capacity=capacity,
    )


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup(visibility="team")
    agent = Agent(org_id=ORG, id=ANAS_AGENT, host_kind="claude-cowork", label="", created_at=CREATED, member_id=ANA)
    built.directory.rosters[TEAM] = TeamRoster(
        TEAM,
        "payments",
        (
            RosterRow(_member(ANA, "Ana", 4), TeamRole.LEAD, ("research",), (agent,), None),
            RosterRow(_member(BEN, "Ben"), TeamRole.MEMBER, (), (), Availability(True, dt.date(2027, 1, 5), None)),
        ),
    )
    built.work_now.at_work[built.project] = {ANAS_AGENT}  # it ran a session in the team's project
    return built


async def _item(harness: Harness, title: str, **kwargs: object) -> str:
    view = await harness.work.create_item(
        principal(ANA),
        NewItem(type="research", title=title, project_id=harness.project, **kwargs),  # type: ignore[arg-type]
    )
    return view.item.human_id


async def test_the_team_view_lists_each_person_in_name_order_with_load_work_now_and_what_they_hold(
    harness: Harness,
) -> None:
    bens = await _item(harness, "Interview five distributors", assignee_member_id=BEN)
    started = await _item(harness, "Size the market", assignee_member_id=ANA)
    harness.items.stored(started).state = ItemState.IN_PROGRESS
    session = {
        "id": "ses_01jfb0q4z6x8n2m4k6h8g0f2d4",
        "host_kind": "claude-cowork",
        "started_at": "2026-12-21T09:00:00Z",
    }
    harness.work_now.now[ANA] = PersonNow((STEP,), {ANAS_AGENT: (session,)})
    harness.work_now.claims[BEN] = 2
    report = await harness.reports.team(principal(CARL), TEAM)
    assert [(r.roster.member.display_name, r.load, r.items_in_progress, r.claims_held) for r in report.rows] == [
        ("Ana", 0, [], 0),
        ("Ben", 0, [], 2),
    ]  # Carl sees neither project: no load, no work in progress
    mine = await harness.reports.team(principal(BEN), TEAM)
    assert [(r.load, r.items_in_progress) for r in mine.rows] == [(1, [started]), (1, [])]
    assert bens not in mine.rows[1].items_in_progress
    body = await ReportBodies(harness.references, harness.portfolio_api).team(principal(BEN), mine)
    validate(body, schema_named("TeamView"))
    ana = body["rows"][0]
    assert (ana["load"], ana["now"]["steps_running"], ana["agents"][0]["live_sessions"]) == (
        {"open": 1, "capacity": 4},
        [encode("stp", STEP)],
        [session],
    )
    assert body["rows"][1]["availability"] == {"away": True, "until": "2027-01-05", "next": None}
    assert "| Ben (away) | member | 1 of 5 |" in team_markdown(mine)
    with pytest.raises(NotFound):
        await harness.reports.team(principal(BEN), uuid.UUID(int=77))


async def test_a_teams_page_lists_only_the_agents_at_work_in_its_projects_over_what_the_reader_may_see(
    harness: Harness,
) -> None:
    """D530, AC-435: Ana's Claude Cowork ran a session in Payments, the team's project, and her Codex holds an open
    item there; her Claude Code on ana-studio ran only in another team's project, so the team's page lists two of
    her three agents. Carl sees no project of the team, so he reads no agent in it (M3228)."""
    roster = harness.directory.rosters[TEAM]
    cowork = roster.rows[0].agents[0]
    codex = Agent(org_id=ORG, id=ANAS_CODEX, host_kind="codex", label="", created_at=CREATED, member_id=ANA)
    studio = Agent(org_id=ORG, id=ANAS_STUDIO, host_kind="claude-code", label="", created_at=CREATED, member_id=ANA)
    ana = dataclasses.replace(roster.rows[0], agents=(studio, cowork, codex))
    harness.directory.rosters[TEAM] = dataclasses.replace(roster, rows=(ana, roster.rows[1]))
    harness.work_now.at_work[ELSEWHERE] = {ANAS_STUDIO}
    harness.directory.agent(ANAS_CODEX, ANA)
    await _item(harness, "Size the market", assignee_agent_id=ANAS_CODEX)

    report = await harness.reports.team(principal(BEN), TEAM)
    body = await ReportBodies(harness.references, harness.portfolio_api).team(principal(BEN), report)

    validate(body, schema_named("TeamView"))
    assert [row["agent"]["id"] for row in body["rows"][0]["agents"]] == [
        encode("agt", ANAS_AGENT),
        encode("agt", ANAS_CODEX),
    ]
    assert body["rows"][1]["agents"] == []
    outside = await harness.reports.team(principal(CARL), TEAM)
    assert [row.roster.agents for row in outside.rows] == [(), ()]


async def test_a_step_that_needs_a_new_responsible_names_its_runs_item_goal_and_the_step_it_waits_for(
    harness: Harness,
) -> None:
    """Ben, away, holds step 7 of a run for the EU pricing study: the overview's row reads the study, its due date,
    the run's goal and "Waits for 6 Fact check", as My work's row does (D580)."""
    study = await harness.work.create_item(
        principal(ANA),
        NewItem(type="research", title="EU pricing study", project_id=harness.project, due_date=dt.date(2027, 1, 15)),
    )
    harness.directory.away(BEN, dt.date(2027, 1, 5))
    goal = TextField("goal", "Size the EU card market", ANA)
    report = OpenStep(
        STEP, RUN, 7, "Write the report", "pending", Holder.person(BEN), ANA, frozenset(), frozenset(),
        harness.project, None, "writing", 90, 1, item_id=study.item.id, goal=goal, waits_for=(6, "Fact check"),
    )  # fmt: skip
    harness.work_now.steps = [report]

    overview = await harness.reports.project_overview(principal(ANA), harness.project)
    body = await ReportBodies(harness.references, harness.portfolio_api).project_overview(principal(ANA), overview)

    validate(body, schema_named("ProjectOverview"))
    (step,) = [unit for unit in body["needs_new_responsible"] if unit["kind"] == "step"]
    assert (step["item"], step["due_date"]) == ({"id": study.item.human_id, "title": "EU pricing study"}, "2027-01-15")
    assert (step["run_goal"]["text"], step["run_goal"]["author"]["id"]) == (goal.text, encode("mbr", ANA))
    assert step["waits_for"] == {"number": 6, "name": "Fact check"}


async def test_the_project_overview_counts_open_work_who_holds_it_what_waits_and_who_needs_a_new_responsible(
    harness: Harness,
) -> None:
    """AC-333 (in part: the server's counts of unassigned work, waiting take requests with their age, and away
    responsibles): the overview a lead reads."""
    bens = await _item(harness, "Interview five distributors", assignee_member_id=BEN)
    await _item(harness, "Size the market", assignee_member_id=ANA)
    await _item(harness, "Clean the survey data")
    harness.directory.away(BEN, dt.date(2027, 1, 5))
    away_step = OpenStep(
        STEP, RUN, 2, "Review the deck", "pending", Holder.person(BEN), ANA, frozenset(), frozenset(),
        harness.project, None, "review", 30, 1,
    )  # fmt: skip
    free_step = OpenStep(
        uuid.UUID(int=24), RUN, 3, "Publish", "pending", None, ANA, frozenset(), frozenset(),
        harness.project, None, None, None, 1,
    )  # fmt: skip
    harness.work_now.steps = [away_step, free_step]
    harness.work_now.runs = [RUN]
    harness.work_now.sessions = 2
    harness.work_now.takes = [WaitingRequest(REQUEST, harness.clock.current - dt.timedelta(hours=5, minutes=30))]
    overview = await harness.reports.project_overview(principal(ANA), harness.project)
    assert (overview.open_by_state, overview.unassigned_items, overview.unassigned_steps) == ({"ready": 3}, 1, 1)
    assert [(p.member_id, p.items) for p in overview.open_by_person] == [(ANA, 1), (BEN, 1)]
    assert [unit["id"] for unit in overview.needs_new_responsible] == [bens]
    assert [step.step_id for step in overview.steps_needing] == [STEP]
    assert (overview.take_requests_waiting, overview.runs_active, overview.live_sessions) == ([(REQUEST, 5)], [RUN], 2)
    body = await ReportBodies(harness.references, harness.portfolio_api).project_overview(principal(ANA), overview)
    validate(body, schema_named("ProjectOverview"))
    assert [(unit["kind"], unit["number"]) for unit in body["needs_new_responsible"]] == [("item", None), ("step", 2)]
    assert body["take_requests_waiting"] == [{"request": encode("req", REQUEST), "age_hours": 5}]
    assert "- Nobody holds: 1 items, 1 steps" in project_overview_markdown(overview)
    with pytest.raises(NotFound):
        await harness.reports.project_overview(principal(CARL), harness.project)
