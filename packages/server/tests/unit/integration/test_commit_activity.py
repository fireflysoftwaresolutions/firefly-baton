"""A commit belongs to the work its session was doing when it was made (R33.2): the post-commit hook records it as a
result of the session's running activity and of that activity's run step, through which the ledger links it to the
work item. The work is a refund fix: Ana's session rounds refunds to the cent, a step of the refunds run."""

import uuid

from baton_server.coordination.domain.policy import CoordinationPolicy
from baton_server.execution.domain.work import Activity
from packages.server.tests.unit.coordination.builders import ORG
from packages.server.tests.unit.integration.test_hook_service import World, commit_done, device_principal
from packages.server.tests.unit.shared.clock import START

ITEM = uuid.uuid5(uuid.NAMESPACE_URL, "item:refunds-round-to-the-cent")
STEP = uuid.uuid5(uuid.NAMESPACE_URL, "step:round-refunds")


async def test_a_commit_made_while_the_sessions_activity_runs_is_a_result_of_that_activity_and_its_step() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    activity, _ = Activity.start(
        org_id=ORG,
        activity_id=uuid.uuid4(),
        session_id=ana.session_id,
        item_id=ITEM,
        title="Round refunds to the cent",
        now=START,
        step_id=STEP,
    )
    world.state.activities[activity.id] = activity

    await world.hooks.git_event(device_principal("ana"), commit_done(None))

    assert world.records.commits == [("e" * 40, ana.session_id, None)]
    assert world.records.works == [(activity.id, STEP)]
