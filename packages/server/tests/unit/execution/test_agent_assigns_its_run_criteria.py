"""An agent assigns the steps of the run its own session started, and no one else's (R28.12, R46.7, D151): to the
lanes of its session or to a teammate, with no reason, and the teammate is told; a step of a run another member's
session owns needs its person, and nothing changes."""

import uuid

import pytest

from baton_protocol.ids import decode
from baton_protocol.problems import ProblemType
from baton_server.execution.application.assignments import AssigneeSpec, RoleChange
from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.execution.domain.work import RunMode, Step
from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.errors import DomainError
from packages.server.tests.unit.execution.world import ANA, BEN, World, device_principal, session_principal

CARLA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000ca1a")


def entries(world: World, kind: str) -> list[object]:
    return [entry for chain in world.journal_store.entries_by_chain.values() for entry in chain if entry.type == kind]


async def test_an_agent_assigns_the_steps_of_its_own_run_with_no_reason_and_no_step_of_anothers_run() -> None:
    """AC-297 (R28.12, R46.7): Ana's Claude Code agent started a run with 4 unassigned steps in its own session (Raj
    in the criteria). It assigns 3 to lanes of its session and 1 to Ben, with no reason: all 4 are accepted, Ben is
    told of his step, and each assignment is journaled as the agent's session's. It then assigns to itself a step of
    a run Carla's session started: refused with 403 person-required, and the step keeps its responsible."""
    world = World()
    world.identity.names.update({ANA: "Ana", BEN: "Ben", CARLA: "Carla"})
    session = (await world.start()).session
    agent = session_principal(session.id)
    names = ("collect", "screen", "extract", "review")
    run = await world.runs.start_run(
        agent,
        goal="pricing page change",
        mode=RunMode.AUTO,
        kind_of_work=None,
        estimate_minutes=None,
        project_id=None,
        session_id=None,
        steps=tuple(Step(uuid.uuid4(), 0, name) for name in names),
    )
    lanes = [
        await world.sessions.start_lane(
            agent, session.id, label=name, agent_type="general-purpose", host_agent_id=f"a-{name}", step_id=None
        )
        for name in names[:3]
    ]

    held = []
    for step, lane in zip(run.steps[:3], lanes, strict=True):
        change = RoleChange(responsible=AssigneeSpec(lane_id=lane.id))
        _, assigned, _ = await world.runs.assign_step(agent, run.id, step.id, change, base_version=None)
        held.append(assigned.responsible)
    _, bens, _ = await world.runs.assign_step(
        agent, run.id, run.steps[3].id, RoleChange(responsible=AssigneeSpec(member_id=BEN)), base_version=None
    )

    assert [holder.lane_id if holder else None for holder in held] == [lane.id for lane in lanes]
    assert bens.responsible == Holder.person(BEN)
    assert (BEN, run.steps[3].id) in [(member, decode(ref, "stp")) for member, _, ref, _ in world.inbox.told]
    journaled = entries(world, "step.assigned")
    assert len(journaled) == 4
    assert {(entry.attribution.member_id, entry.attribution.session_id) for entry in journaled} == {  # type: ignore[attr-defined]
        (ANA, session.id)
    }

    request = SessionStartRequest(
        host_kind="claude-code", host_session_id="host-carla", remote="github.com/acme/payments", branch="main"
    )
    carlas = (await world.sessions.start(device_principal(CARLA), request)).session
    assert carlas.member_id == CARLA
    others = await world.runs.start_run(
        session_principal(carlas.id, member=CARLA),
        goal="EU pricing study",
        mode=RunMode.AUTO,
        kind_of_work=None,
        estimate_minutes=None,
        project_id=None,
        session_id=None,
        steps=(Step(uuid.uuid4(), 0, "draft the DE section", assignee_member_id=CARLA),),
    )
    with pytest.raises(DomainError) as refused:
        await world.runs.assign_step(
            agent,
            others.id,
            others.steps[0].id,
            RoleChange(responsible=AssigneeSpec(member_id=ANA), reason="I can draft it today"),
            base_version=None,
        )
    assert refused.value.slug is ProblemType.PERSON_REQUIRED
    kept = (await world.runs.run(agent, others.id)).step(others.steps[0].id)
    assert kept.responsible == Holder.person(CARLA)
    assert len(entries(world, "step.assigned")) == 4
