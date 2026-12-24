"""Taking a run step (``takeStep``, R56) through the assignment rule as items are taken: at once in a run of no plan
or of a plan open to take, else a take request to the step's decider chain within the limits; work in progress;
an agent for itself or its person; and an accepted request that makes the requester responsible (R56.4)."""

import dataclasses
import datetime as dt
import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.execution.application.ports import PlanTakeFacts
from baton_server.execution.application.takes import step_unit
from baton_server.execution.domain.work import RunMode, Step
from baton_server.identity.application.api import Agent
from baton_server.inbox.domain.events import PassReason, TakeAccepted, TakeFor
from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import DomainError
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.work_units import RunItem
from packages.server.tests.unit.execution.world import (
    ANA,
    BEN,
    ORG,
    PROJECT,
    World,
    device_principal,
    session_principal,
)
from packages.server.tests.unit.shared.clock import START

CARLA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000ca1a")
PLAN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000091a0")


async def run_of(world: World, *steps: Step) -> tuple[Principal, uuid.UUID, uuid.UUID]:
    """A run of Ana's in the project, with one unassigned desk research step unless ``steps`` are given."""
    world.identity.names.update({ANA: "Ana", BEN: "Ben", CARLA: "Carla"})
    session = (await world.start()).session
    owner = session_principal(session.id)
    run = await world.runs.start_run(
        owner,
        goal="market brief",
        mode=RunMode.AUTO,
        kind_of_work=None,
        estimate_minutes=None,
        project_id=PROJECT.project_id,
        session_id=None,
        steps=steps or (Step(uuid.uuid4(), 0, "desk research"),),
    )
    return owner, run.id, run.steps[0].id


def in_plan(world: World, run_id: uuid.UUID, *, open_to_take: bool) -> None:
    world.state.runs[run_id].plan_id = PLAN
    world.takes.plans[PLAN] = PlanTakeFacts("P-ii8hy6i0cnzb", CARLA, open_to_take=open_to_take, superseded=False)


def agent_of(world: World, member: uuid.UUID) -> Principal:
    """An agent of ``member`` at /mcp: a device credential there is one an agent holds (D169)."""
    found = Agent(
        org_id=ORG, id=uuid.uuid4(), host_kind="claude-code", label="chat", created_at=START, member_id=member
    )
    world.identity.known_agents[(member, "claude-code", "chat")] = found
    world.identity.member_agents.setdefault(member, []).append(found.id)
    return dataclasses.replace(device_principal(member), agent_id=found.id, trust=TrustLevel.MCP_DEVICE)


def assigned(world: World) -> list[dict[str, object]]:
    return [
        dict(entry.payload)
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type == "step.assigned"
    ]


async def refused(slug: ProblemType, call: object) -> DomainError:
    with pytest.raises(DomainError) as caught:
        await call  # type: ignore[misc]
    assert caught.value.slug is slug, caught.value.detail
    return caught.value


async def test_an_unassigned_step_of_a_run_in_no_plan_is_taken_at_once_and_its_open_requests_withdrawn() -> None:
    world = World()
    _, run_id, step_id = await run_of(world)
    taken = await world.step_takes.take(
        device_principal(BEN), run_id, step_id, for_person=False, note=None, based_on=None
    )
    assert taken.taken
    assert world.state.runs[run_id].step(step_id).responsible == Holder.person(BEN)
    (entry,) = assigned(world)
    assert (entry["to_member"], entry["via"]) == (str(BEN), "take")
    assert world.takes.withdrawn == [(step_unit(step_id), "taken_by_other")]


async def test_a_step_of_a_plan_open_to_take_is_taken_at_once() -> None:
    world = World()
    _, run_id, step_id = await run_of(world)
    in_plan(world, run_id, open_to_take=True)
    taken = await world.step_takes.take(
        device_principal(BEN), run_id, step_id, for_person=False, note=None, based_on=None
    )
    assert taken.taken
    assert taken.plan is not None
    assert taken.plan.human_id == "P-ii8hy6i0cnzb"


async def test_an_agent_takes_for_itself_unless_it_takes_for_its_person() -> None:
    world = World()
    _, run_id, first = await run_of(world, Step(uuid.uuid4(), 0, "interviews"), Step(uuid.uuid4(), 0, "survey"))
    second = world.state.runs[run_id].steps[1].id
    bens_agent = agent_of(world, BEN)
    await world.step_takes.take(bens_agent, run_id, first, for_person=False, note=None, based_on=None)
    await world.step_takes.take(bens_agent, run_id, second, for_person=True, note=None, based_on=None)
    run = world.state.runs[run_id]
    assert run.step(first).responsible == Holder.agent(bens_agent.agent_id or uuid.uuid4(), person=BEN)
    assert run.step(second).responsible == Holder.person(BEN)


async def test_a_step_of_a_plan_closed_to_taking_asks_the_first_decider_who_is_not_away() -> None:
    """AC-328: Away people are offered no work, and their notes stay private (the take request)."""
    world = World()
    _, run_id, step_id = await run_of(world)
    in_plan(world, run_id, open_to_take=False)
    world.takes.away[ANA] = dt.date(2027, 1, 5)
    asked = await world.step_takes.take(
        device_principal(BEN), run_id, step_id, for_person=False, note="I know these sources", based_on=None
    )
    assert asked.request is not None
    assert asked.decider == CARLA, "the step's accountable (the run's owner) is away; the plan's owner decides"
    assert [(p.member_id, p.reason, p.until) for p in asked.passed_over] == [
        (ANA, PassReason.AWAY, dt.date(2027, 1, 5))
    ]
    (request,) = world.takes.requests
    assert (request.unit, request.take_for, request.note) == (
        step_unit(step_id),
        TakeFor.PERSON,
        "I know these sources",
    )
    assert world.state.runs[run_id].step(step_id).responsible is None
    assert asked.take_requests_open == 1


async def test_a_requester_asks_for_one_step_once() -> None:
    world = World()
    _, run_id, step_id = await run_of(world)
    in_plan(world, run_id, open_to_take=False)
    ben = device_principal(BEN)
    await world.step_takes.take(ben, run_id, step_id, for_person=False, note=None, based_on=None)
    await refused(
        ProblemType.RATE_LIMITED,
        world.step_takes.take(ben, run_id, step_id, for_person=False, note=None, based_on=None),
    )


async def test_a_step_a_live_session_runs_is_work_in_progress_and_opens_no_request() -> None:
    world = World()
    owner, run_id, step_id = await run_of(world)
    in_plan(world, run_id, open_to_take=False)
    await world.runs.transition_step(owner, run_id, step_id, "start")
    error = await refused(
        ProblemType.WORK_IN_PROGRESS,
        world.step_takes.take(device_principal(BEN), run_id, step_id, for_person=False, note=None, based_on=None),
    )
    assert error.extensions["session"] is not None
    assert world.takes.requests == []


async def test_an_agent_asks_its_person_to_take_work_assigned_to_someone_else() -> None:
    world = World()
    _, run_id, step_id = await run_of(world, Step(uuid.uuid4(), 0, "interviews", assignee_member_id=ANA))
    await refused(
        ProblemType.PERSON_REQUIRED,
        world.step_takes.take(agent_of(world, BEN), run_id, step_id, for_person=False, note=None, based_on=None),
    )
    assert world.takes.requests == []


async def test_an_accepted_take_request_makes_the_requester_responsible_naming_the_request() -> None:
    world = World()
    _, run_id, step_id = await run_of(world)
    in_plan(world, run_id, open_to_take=False)
    ben = device_principal(BEN)
    asked = await world.step_takes.take(ben, run_id, step_id, for_person=False, note=None, based_on=None)
    assert asked.request is not None
    carla = device_principal(CARLA)
    await world.step_takes.on_take_accepted(
        TakeAccepted(
            org_id=ORG,
            request_id=asked.request.id,
            unit=step_unit(step_id),
            project_id=PROJECT.project_id,
            take_for=TakeFor.PERSON.value,
            requester=ben.attribution(),
            decider=carla.attribution(),
            decider_principal=carla,
        )
    )
    assert world.state.runs[run_id].step(step_id).responsible == Holder.person(BEN)
    (entry,) = assigned(world)
    assert (entry["to_member"], entry["via"], entry["request"]) == (str(BEN), "take", str(asked.request.id))


async def test_an_accepted_take_request_of_an_item_leaves_the_runs_alone() -> None:
    world = World()
    await run_of(world)
    carla = device_principal(CARLA)
    fact = TakeAccepted(
        org_id=ORG,
        request_id=uuid.uuid4(),
        unit="item:T-ii8hy6i0cnzb",
        project_id=PROJECT.project_id,
        take_for=TakeFor.PERSON.value,
        requester=device_principal(BEN).attribution(),
        decider=carla.attribution(),
        decider_principal=carla,
    )
    await world.step_takes.on_take_accepted(fact)
    assert assigned(world) == []


async def test_a_member_who_only_views_the_team_cannot_take_its_step_at_once() -> None:
    world = World()
    team = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-000000007ea0")
    world.identity.teams[team] = {BEN, CARLA}
    world.identity.team_viewers[team] = {BEN}
    _, run_id, step_id = await run_of(world, Step(uuid.uuid4(), 0, "interviews", assignee_team_id=team))
    asked = await world.step_takes.take(
        device_principal(BEN), run_id, step_id, for_person=False, note=None, based_on=None
    )
    assert asked.request is not None, "a viewer of the team asks; only its leads and members take its work"
    taken = await world.step_takes.take(
        device_principal(CARLA), run_id, step_id, for_person=False, note=None, based_on=None
    )
    assert taken.taken
    assert world.state.runs[run_id].step(step_id).responsible == Holder.person(CARLA)


async def test_a_taken_steps_unit_names_its_runs_item_its_goal_and_the_step_it_waits_for() -> None:
    world = World()
    _, run_id, _ = await run_of(
        world, Step(uuid.uuid4(), 0, "Fact check"), Step(uuid.uuid4(), 0, "Write the report", depends_on=(1,))
    )
    study, hidden = uuid.uuid4(), uuid.uuid4()
    world.items.served[study] = RunItem("RS-ihu5cyodam75", "EU pricing study", dt.date(2027, 1, 15), False)
    run = world.state.runs[run_id]
    run.item_id = study
    taken = await world.step_takes.take(
        device_principal(BEN), run_id, run.steps[1].id, for_person=False, note=None, based_on=None
    )
    item = await world.views.run_item(device_principal(BEN), taken.run)

    unit = await world.views.step_unit(ORG, taken.run, taken.step, plan=None, take_requests_open=0, item=item)
    run.item_id = hidden

    assert (unit["item"], unit["due_date"]) == ({"id": "RS-ihu5cyodam75", "title": "EU pricing study"}, "2027-01-15")
    assert unit["run_goal"]["text"] == "market brief"
    assert unit["waits_for"] == {"number": 1, "name": "Fact check"}
    assert await world.views.run_item(device_principal(BEN), run) is None
