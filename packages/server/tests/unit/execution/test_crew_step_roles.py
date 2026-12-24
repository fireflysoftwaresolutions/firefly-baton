"""devkit's crew roles map to step roles, and no agent is accountable (R28.13): a step a lane works on answers
to the run's owner, and neither a lane nor an agent ever becomes a step's accountable."""

import uuid

import pytest

from baton_server.execution.domain.work import Step
from baton_server.shared.kernel.assignment import Candidate, Change, Holder, Via
from baton_server.shared.kernel.errors import ValidationFailed
from packages.server.tests.unit.execution.test_step_roles import BEN, BEN_AGENT, OWNER, assignment, run_with

RAJ, RAJS_AGENT = OWNER, BEN_AGENT


def test_lane_steps_answer_to_the_runs_owner_and_no_lane_or_agent_becomes_accountable() -> None:
    """AC-330 (in part: devkit has no field to name the crew member it makes accountable for a kind of work, so the
    review step's responsible is set by the lane devkit names for it, not taken from that accountable): Raj's run has
    "api" worked by the lane backend and "review" by the lane code reviewer; each step answers to Raj; making the
    code reviewer's lane or Raj's agent the api step's accountable is refused with "The accountable is one person."
    and changes nothing."""
    backend, code_reviewer = uuid.uuid4(), uuid.uuid4()
    run = run_with(Step(uuid.uuid4(), 0, "api"), Step(uuid.uuid4(), 1, "review"))
    api, review = run.steps
    for step, lane in ((api, backend), (review, code_reviewer)):
        holder = Candidate(Holder.lane(lane, agent=RAJS_AGENT, person=RAJ))
        run.assign_step(step.id, assignment(run, step, Change(responsible=holder, via=Via.CREW)))

    refused = []
    for holder in (Holder.lane(code_reviewer, agent=RAJS_AGENT, person=RAJ), Holder.agent(RAJS_AGENT, person=BEN)):
        with pytest.raises(ValidationFailed) as error:
            run.assign_step(api.id, assignment(run, api, Change(accountable=Candidate(holder), via=Via.CREW)))
        refused.append(error.value.detail)

    assert [step.responsible for step in run.steps] == [
        Holder.lane(backend, agent=RAJS_AGENT, person=RAJ),
        Holder.lane(code_reviewer, agent=RAJS_AGENT, person=RAJ),
    ]
    assert [run.accountable_of(step) for step in run.steps] == [RAJ, RAJ]
    assert refused == ["The accountable is one person."] * 2
