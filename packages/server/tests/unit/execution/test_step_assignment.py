"""Who does a run step, through every path (assignStep, updateStep's deprecated assignee fields, addSteps): the one
assignment rule's rights, reasons, work in progress and eligibility, the journal and who is told (R54, R28.12)."""

import uuid

import pytest

from baton_protocol.ids import decode
from baton_protocol.problems import ProblemType
from baton_server.execution.application.assignments import AssigneeSpec, RoleChange
from baton_server.execution.application.runs import StepChanges
from baton_server.execution.domain.work import RunMode, Step
from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.errors import DomainError
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.execution.world import (
    ANA,
    BEN,
    World,
    device_principal,
    session_principal,
)

CARLA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000ca1a")
REASON = "Ben moved to the pricing study this week."


async def run_of(world: World, *steps: Step) -> tuple[Principal, uuid.UUID, uuid.UUID]:
    world.identity.names.update({ANA: "Ana", BEN: "Ben", CARLA: "Carla"})
    session = (await world.start()).session
    owner = session_principal(session.id)
    run = await world.runs.start_run(
        owner,
        goal="market brief",
        mode=RunMode.AUTO,
        kind_of_work=None,
        estimate_minutes=None,
        project_id=None,
        session_id=None,
        steps=steps or (Step(uuid.uuid4(), 0, "desk research"),),
    )
    return owner, run.id, run.steps[0].id


def kinds(world: World, kind: str) -> list[dict[str, object]]:
    return [
        dict(entry.payload)
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type == kind
    ]


async def refused(slug: ProblemType, call: object) -> DomainError:
    with pytest.raises(DomainError) as caught:
        await call  # type: ignore[misc]
    assert caught.value.slug is slug, caught.value.detail
    return caught.value


async def test_the_runs_own_session_assigns_an_unassigned_step_without_a_reason_and_the_person_is_told() -> None:
    world = World()
    owner, run_id, step_id = await run_of(world)
    _, step, _ = await world.runs.assign_step(
        owner, run_id, step_id, RoleChange(responsible=AssigneeSpec(member_id=BEN)), base_version=None
    )
    assert step.responsible == Holder.person(BEN)
    (assigned,) = kinds(world, "step.assigned")
    assert (assigned["to_member"], assigned["from_member"], assigned["via"]) == (str(BEN), None, "assign")
    assert (BEN, "assignment", step_id) in [
        (member, kind, decode(ref, "stp")) for member, kind, ref, _ in world.inbox.told
    ]


async def test_replacing_the_responsible_needs_a_reason_and_tells_the_previous_one() -> None:
    world = World()
    owner, run_id, step_id = await run_of(world, Step(uuid.uuid4(), 0, "interviews", assignee_member_id=BEN))
    change = RoleChange(responsible=AssigneeSpec(member_id=CARLA))
    await refused(
        ProblemType.REASON_REQUIRED, world.runs.assign_step(owner, run_id, step_id, change, base_version=None)
    )
    with_reason = RoleChange(responsible=AssigneeSpec(member_id=CARLA), reason=REASON)
    await world.runs.assign_step(owner, run_id, step_id, with_reason, base_version=None)
    told = {(member, summary) for member, _, _, summary in world.inbox.told}
    assert (CARLA, "baton: a run step was assigned to you") in told
    assert (BEN, "baton: a run step you held is now someone else's") in told


async def test_an_agent_of_another_session_needs_its_person_for_someone_elses_step() -> None:
    world = World()
    _, run_id, step_id = await run_of(world, Step(uuid.uuid4(), 0, "interviews", assignee_member_id=BEN))
    other = session_principal(uuid.uuid4(), member=CARLA)
    change = RoleChange(responsible=AssigneeSpec(member_id=CARLA), reason=REASON)
    error = await refused(
        ProblemType.PERSON_REQUIRED, world.runs.assign_step(other, run_id, step_id, change, base_version=None)
    )
    assert error.extensions["how"]["console_path"].startswith("/runs/run_")


async def test_a_member_with_no_role_on_the_run_is_refused() -> None:
    world = World()
    _, run_id, step_id = await run_of(world, Step(uuid.uuid4(), 0, "interviews", assignee_member_id=BEN))
    change = RoleChange(responsible=AssigneeSpec(member_id=CARLA), reason=REASON)
    await refused(
        ProblemType.FORBIDDEN,
        world.runs.assign_step(device_principal(CARLA), run_id, step_id, change, base_version=None),
    )


async def test_a_maintainer_reassigns_any_step_with_a_reason() -> None:
    world = World()
    _, run_id, step_id = await run_of(world, Step(uuid.uuid4(), 0, "interviews", assignee_member_id=BEN))
    world.projects.maintainers.add(CARLA)
    change = RoleChange(responsible=AssigneeSpec(member_id=CARLA), reason=REASON)
    _, step, _ = await world.runs.assign_step(device_principal(CARLA), run_id, step_id, change, base_version=None)
    assert step.responsible == Holder.person(CARLA)


async def test_a_step_its_live_session_runs_changes_hands_only_by_a_handoff() -> None:
    world = World()
    owner, run_id, step_id = await run_of(world, Step(uuid.uuid4(), 0, "interviews", assignee_member_id=ANA))
    await world.runs.transition_step(owner, run_id, step_id, "start")
    change = RoleChange(responsible=AssigneeSpec(member_id=BEN), reason=REASON)
    error = await refused(
        ProblemType.WORK_IN_PROGRESS, world.runs.assign_step(owner, run_id, step_id, change, base_version=None)
    )
    assert error.extensions["session"]["host_kind"] == "claude-code"


async def test_someone_who_may_not_work_in_the_project_cannot_be_responsible() -> None:
    world = World()
    owner, run_id, step_id = await run_of(world)
    world.projects.outsiders.add(CARLA)
    change = RoleChange(responsible=AssigneeSpec(member_id=CARLA))
    await refused(ProblemType.VALIDATION, world.runs.assign_step(owner, run_id, step_id, change, base_version=None))


async def test_a_viewer_of_the_project_is_never_named_accountable_or_responsible() -> None:
    world = World()
    owner, run_id, step_id = await run_of(world)
    world.projects.viewers.add(CARLA)
    for change in (
        RoleChange(accountable=CARLA, reason=REASON),
        RoleChange(responsible=AssigneeSpec(member_id=CARLA)),
    ):
        error = await refused(
            ProblemType.VALIDATION, world.runs.assign_step(owner, run_id, step_id, change, base_version=None)
        )
        assert error.extensions["errors"][0]["message"] == "may not work here"


async def test_a_persons_direct_record_is_never_a_steps_responsible_nor_consulted() -> None:
    """Ben's console sign-in record is Ben himself, not an agent (D726): the run's own session names Ben instead."""
    world = World()
    owner, run_id, step_id = await run_of(world)
    signed_in = await world.console(BEN)
    assert signed_in.session_id is not None
    direct = world.state.sessions[signed_in.session_id].agent_id
    for change, pointer in (
        (RoleChange(responsible=AssigneeSpec(agent_id=direct)), "/responsible/agent"),
        (RoleChange(consulted_add=(AssigneeSpec(agent_id=direct),)), "/consulted_add/0/agent"),
    ):
        error = await refused(
            ProblemType.VALIDATION, world.runs.assign_step(owner, run_id, step_id, change, base_version=None)
        )
        assert error.detail == "That is the person, not an agent: name the member."
        assert error.extensions["errors"] == [{"pointer": pointer, "message": "the person, not an agent"}]
    assert kinds(world, "step.assigned") == []
    assert kinds(world, "step.roles_changed") == []


async def test_a_step_keeps_one_accountable_person() -> None:
    world = World()
    owner, run_id, step_id = await run_of(world)
    change = RoleChange(accountable=None, reason=REASON)
    await refused(ProblemType.VALIDATION, world.runs.assign_step(owner, run_id, step_id, change, base_version=None))
    _, step, _ = await world.runs.assign_step(
        owner, run_id, step_id, RoleChange(accountable=BEN, reason=REASON), base_version=None
    )
    assert step.accountable_member_id == BEN
    (roles,) = kinds(world, "step.roles_changed")
    assert roles["accountable"] == {"from": str(ANA), "to": str(BEN)}


async def test_a_stale_version_is_refused() -> None:
    world = World()
    owner, run_id, step_id = await run_of(world)
    change = RoleChange(responsible=AssigneeSpec(member_id=BEN))
    await refused(ProblemType.STALE_VERSION, world.runs.assign_step(owner, run_id, step_id, change, base_version=5))


async def test_the_deprecated_assignee_field_of_update_step_follows_the_same_rule() -> None:
    world = World()
    _, run_id, step_id = await run_of(world, Step(uuid.uuid4(), 0, "interviews", assignee_member_id=BEN))
    stranger = device_principal(CARLA)
    changes = StepChanges(assignee_member_id=CARLA)
    await refused(
        ProblemType.FORBIDDEN,
        world.runs.update_step(stranger, run_id, step_id, changes, base_version=1, why=REASON),
    )
    owner = device_principal(ANA)
    await refused(
        ProblemType.REASON_REQUIRED, world.runs.update_step(owner, run_id, step_id, changes, base_version=1, why=None)
    )
    _, step = await world.runs.update_step(owner, run_id, step_id, changes, base_version=1, why=REASON)
    assert step.responsible == Holder.person(CARLA)
    (assigned,) = kinds(world, "step.assigned")
    assert assigned["via"] == "update"


async def test_a_new_step_cannot_go_to_someone_who_may_not_work_in_the_project() -> None:
    world = World()
    owner, run_id, _ = await run_of(world)
    world.projects.outsiders.add(CARLA)
    await refused(
        ProblemType.VALIDATION,
        world.runs.add_steps(owner, run_id, [Step(uuid.uuid4(), 0, "survey", assignee_member_id=CARLA)]),
    )


async def test_an_agent_moves_only_its_own_set_of_steps_unless_its_session_owns_the_run() -> None:
    world = World()
    owner, run_id, step_id = await run_of(world, Step(uuid.uuid4(), 0, "interviews", assignee_member_id=BEN))
    other_session_of_owner = session_principal(uuid.uuid4(), member=ANA)
    await refused(
        ProblemType.PERSON_REQUIRED, world.runs.transition_step(other_session_of_owner, run_id, step_id, "start")
    )
    _, step = await world.runs.transition_step(owner, run_id, step_id, "start")
    assert step.state.value == "running"


async def test_the_owner_in_person_moves_any_step_of_their_run() -> None:
    world = World()
    _, run_id, step_id = await run_of(world, Step(uuid.uuid4(), 0, "interviews", assignee_member_id=BEN))
    _, step = await world.runs.transition_step(device_principal(ANA), run_id, step_id, "start")
    assert step.state.value == "running"


async def test_teammates_are_read_once_for_every_person_a_change_names() -> None:
    world = World()
    team = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-000000007ea0")
    world.identity.teams[team] = {ANA, BEN, CARLA}
    owner, run_id, step_id = await run_of(world)
    change = RoleChange(
        responsible=AssigneeSpec(member_id=BEN),
        consulted_add=(AssigneeSpec(member_id=CARLA),),
        informed_add=(AssigneeSpec(member_id=ANA),),
    )
    await world.runs.assign_step(owner, run_id, step_id, change, base_version=None)
    assert world.identity.team_reads == [[team]]
