# ruff: noqa: F811  (the test takes the imported ``plans`` fixture as its argument)

"""Who does what counts the open take requests of its steps in one read for the page (NFR-17): a plan of 500 units
answers within its second only when the count does not cost one query per open step."""

import uuid

from baton_protocol.ids import encode
from baton_server.work.application.plan_work import PlanWorkDeps, PlanWorkService
from packages.server.tests.unit.work.fakes import TakeRecord, Target
from packages.server.tests.unit.work.test_plan_work import WHY, Plans, _PlanRuns, _Step, plans  # noqa: F401
from packages.server.tests.unit.work.test_work_services import ANA, BEN, principal

RUN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a002")


def asked_by_ben(step: _Step) -> TakeRecord:
    """Ben's open take request for the step."""
    return TakeRecord(
        uuid.uuid4(), f"step:{encode('stp', step.step_id)}", step.name, step.project_id, BEN, None,
        Target(ANA, None), "maintainer", (), "person", None,
    )  # fmt: skip


async def test_who_does_what_counts_its_steps_open_take_requests_in_one_read_whatever_their_number(
    plans: Plans,
) -> None:
    plan = await plans.plan()
    item = await plans.harness.new("Interview five distributors", by=ANA)
    await plans.work.add_work(principal(ANA), plan, items=[item], runs=[], reason=WHY)
    harness = plans.harness
    steps = [
        _Step(RUN, None, uuid.UUID(int=40 + n), n, name, state=state, project_id=harness.project)
        for n, (name, state) in enumerate(
            [
                ("Draft the survey", "pending"),
                ("Field the survey", "running"),
                ("Clean the answers", "done"),
                ("Write the readout", "pending"),
            ],
            start=1,
        )
    ]
    inbox = harness.inbox
    for asked in (asked_by_ben(steps[0]), asked_by_ben(steps[0]), asked_by_ben(steps[1])):
        inbox.takes[asked.id] = asked
    work = PlanWorkService(
        PlanWorkDeps(
            plans=harness.plans,
            items=harness.items,
            work=harness.service,
            plan_service=plans.service,
            portfolio=harness.portfolio_api,
            directory=harness.directory,
            runs=_PlanRuns(*steps),
            load=harness.load,
            inbox=inbox,
        )
    )
    unit_reads, count_reads = len(inbox.take_reads), len(inbox.take_count_reads)

    found = await work.work(principal(ANA), plan, limit=None, cursor=None)

    assert found.step_takes == {steps[0].step_id: 2, steps[1].step_id: 1, steps[3].step_id: 0}  # open steps only
    assert found.take_requests_waiting == 3
    assert (len(inbox.take_reads), len(inbox.take_count_reads)) == (unit_reads, count_reads + 2)
