"""Taking a run step (R56.1, R56.2, R56.6, R56.7, R46.7): a step of a plan open to take is the taker's at once, and
an agent asks on its own only within its limit, and only for work nobody holds.

Ana started the run (its steps answer to her); Ben's agent takes and asks (Ana's Claude Cowork agent in the
criteria)."""

import dataclasses
import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.execution.domain.work import Step
from baton_server.shared.kernel.assignment import Holder, WorkLimits
from baton_server.shared.kernel.errors import DomainError
from packages.server.tests.unit.execution.test_step_takes import agent_of, in_plan, run_of
from packages.server.tests.unit.execution.world import ANA, BEN, World


async def test_a_step_of_a_plan_open_to_take_is_the_agents_at_once_journaled_as_its_and_the_accountable_hears() -> None:
    """AC-304 (R56.1, R56.2): the run's plan is open to take and its step "screen sources" is unassigned, answering
    to Ana. Ben's agent takes it for itself: the agent is responsible at once and no request opens, the journal entry
    names Ben with his agent, and Ana is told."""
    world = World()
    _, run_id, step_id = await run_of(world, Step(uuid.uuid4(), 0, "screen sources"))
    in_plan(world, run_id, open_to_take=True)
    agent = agent_of(world, BEN)
    taken = await world.step_takes.take(agent, run_id, step_id, for_person=False, note=None, based_on=None)

    assert (taken.taken, taken.request) == (True, None)
    assert world.state.runs[run_id].step(step_id).responsible == Holder.agent(
        agent.agent_id or uuid.uuid4(), person=BEN
    )
    assert world.takes.requests == []
    (entry,) = [
        e for chain in world.journal_store.entries_by_chain.values() for e in chain if e.type == "step.assigned"
    ]
    assert (entry.attribution.member_id, entry.attribution.agent_id, entry.payload["via"]) == (
        BEN,
        agent.agent_id,
        "take",
    )
    assert ANA in [member for member, _, _, _ in world.inbox.told]


async def test_an_agent_asks_for_three_units_on_its_own_and_never_for_work_someone_holds() -> None:
    """AC-308 (R46.7, R56.6, R56.7): the plan is closed to taking. Ben's agent has 3 open take requests in the
    project; a fourth is refused with 429 naming the 3. Once one is answered, it asks to take a step assigned to Ana
    for itself: refused with 403 person-required, naming how Ben asks for it, and no request opens."""
    world = World()
    names = ("collect", "screen", "extract", "synthesize", "review")
    _, run_id, _ = await run_of(world, *(Step(uuid.uuid4(), 0, name) for name in names))
    world.takes.limits = WorkLimits(take_requests_per_person=5, take_requests_per_agent=3, distribution_units=200)
    held = world.state.runs[run_id].steps[4]
    held.hold(Holder.person(ANA))
    in_plan(world, run_id, open_to_take=False)
    agent = agent_of(world, BEN)
    steps = world.state.runs[run_id].steps
    for step in steps[:3]:
        asked = await world.step_takes.take(agent, run_id, step.id, for_person=False, note=None, based_on=None)
        assert asked.request is not None

    with pytest.raises(DomainError) as limited:
        await world.step_takes.take(agent, run_id, steps[3].id, for_person=False, note=None, based_on=None)
    assert limited.value.slug is ProblemType.RATE_LIMITED
    assert limited.value.extensions["open_requests"] == sorted(r.id for r in world.takes.requests)
    assert len(world.takes.requests) == 3

    world.takes.requests[0] = dataclasses.replace(world.takes.requests[0], state="answered")
    with pytest.raises(DomainError) as person:
        await world.step_takes.take(agent, run_id, held.id, for_person=False, note=None, based_on=None)
    assert person.value.slug is ProblemType.PERSON_REQUIRED
    assert person.value.extensions["how"]["command"]
    assert len(world.takes.requests) == 3
