"""A run joins and leaves only a plan it may belong to (R26.9, R2.12, D457) over HTTP: a project's plan takes no run
of another project, gives up no run it does not hold, and an auditor, who views every project, changes none of it.

The plan, its runs and the callers are the plan web suite's: work on the unit suite's in-memory ports, execution's
real API on its in-memory world, joined by the ``ExecutionPlanRuns`` binding. Every answer is checked against
contracts/openapi.yaml."""

import dataclasses
import uuid
from collections.abc import AsyncIterator

import pytest
from pyfly.testing import PyFlyTestClient

from baton_server.shared.kernel.principal import OrgRole
from baton_server.work.adapters.web.controller import WorkController
from baton_server.work.application.bodies import WorkBodies
from packages.server.tests.unit.work.test_work_services import ANA, principal
from packages.server.tests.web.support import answer, bearer, web_client
from packages.server.tests.web.test_plan_work_runs import BODY, Launch, eu_fee_launch, runs
from packages.server.tests.web.test_work import CALLERS, HANDLERS

IDA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000e1da")  # Ida Novak, an auditor
TIDY = "Tidy the interim readout"


@pytest.fixture
async def launch() -> Launch:
    found = await eu_fee_launch()
    found.harness.directory.person(IDA, "Ida Novak")
    return found


@pytest.fixture
async def client(launch: Launch) -> AsyncIterator[PyFlyTestClient]:
    callers = {**CALLERS, "ida": dataclasses.replace(principal(IDA), org_role=OrgRole.AUDITOR)}
    async with web_client(
        WorkController, WorkBodies, *HANDLERS, callers=callers, overrides=launch.services.overrides
    ) as started:
        yield started


async def test_a_plan_refuses_a_run_of_another_project_and_one_it_does_not_hold_and_an_auditor_changes_nothing(
    client: PyFlyTestClient, launch: Launch
) -> None:
    """AC-429: P-7 is a plan of `acme/market-study-eu` that holds run U-8; run U-12 belongs to `acme/payments`, and
    run U-14 is in the market study's plan P-9. When Lea adds U-12 to P-7, and removes U-14 from P-7, each with the
    reason "Tidy the interim readout", both are refused with 422 naming the run, P-7 still holds U-8 alone, and U-12
    and U-14 stay where they were; an addition by Ida Novak, an auditor, who views every project, is refused with 403
    and changes nothing."""
    plans = launch.services.plans
    p7 = (
        await plans.create_plan(
            principal(ANA), kind="plan", title="Interim readout", body=BODY, project_id=launch.worked
        )
    ).plan
    p9 = (
        await plans.create_plan(principal(ANA), kind="plan", title="Final readout", body=BODY, project_id=launch.worked)
    ).plan
    u8 = launch.run(launch.worked, p7.id)
    u12 = launch.run(launch.outside)
    u14 = launch.run(launch.worked, p9.id)
    loose = launch.run(launch.worked)

    adding = client.post(
        f"/v1/plans/{p7.human_id}/work", headers=bearer("ana"), json={"runs": runs(u12), "reason": TIDY}
    )
    removing = client.post(
        f"/v1/plans/{p7.human_id}/work:remove", headers=bearer("ana"), json={"runs": runs(u14), "reason": TIDY}
    )
    audited = client.post(
        f"/v1/plans/{p7.human_id}/work", headers=bearer("ida"), json={"runs": runs(loose), "reason": TIDY}
    )

    [outside], [elsewhere] = runs(u12), runs(u14)
    refused_add, refused_remove = answer(adding, "addPlanWork", 422), answer(removing, "removePlanWork", 422)
    assert refused_add["errors"] == [{"pointer": "/runs/0", "message": f"other scope: {outside}"}]
    assert refused_remove["errors"] == [{"pointer": "/runs/0", "message": f"not in the plan: {elsewhere}"}]
    assert (outside in refused_add["detail"], elsewhere in refused_remove["detail"]) == (True, True)
    assert answer(audited, "addPlanWork", 403)["slug"] == "forbidden"
    held = [run.id for run in launch.world.state.runs.values() if run.plan_id == p7.id]
    assert held == [u8.id]
    assert (u12.plan_id, u14.plan_id, loose.plan_id) == (None, p9.id, None)
