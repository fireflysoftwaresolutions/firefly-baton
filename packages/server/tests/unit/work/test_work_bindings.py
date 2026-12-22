"""The work context's ports bound to the contexts that answer them: a plan's runs and steps through the execution
context, now or as of a moment (ADR 0036), and a plan's approvals recorded in the ledger (R33), which
``plan.approved`` names."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, cast

from pyfly.container import Provider

from baton_server.execution.application.api import ExecutionApi
from baton_server.journal.application.api import AsOf
from baton_server.ledger.application.api import LedgerApi
from baton_server.shared.kernel.principal import Principal
from baton_server.work.application.bindings import ExecutionPlanRuns, LedgerPlanApprovals
from packages.server.tests.unit.knowledge.test_knowledge_bindings import provided
from packages.server.tests.unit.work.test_work_services import ANA, principal

PLAN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000f001")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000f002")
APPROVAL = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000f003")
THEN = AsOf(3, dt.datetime(2026, 12, 1, 9, 3, tzinfo=dt.UTC), 9)


class Execution:
    def __init__(self) -> None:
        self.asked: list[tuple[uuid.UUID, AsOf | None]] = []
        self.answer = object()

    async def plan_steps(self, principal: Principal, plan_id: uuid.UUID, *, moment: AsOf | None = None) -> Any:
        self.asked.append((plan_id, moment))
        return self.answer


class Ledger:
    def __init__(self) -> None:
        self.recorded: list[tuple[uuid.UUID | None, uuid.UUID, str, int, uuid.UUID | None]] = []

    async def record_plan_approval(
        self, principal: Principal, *, plan_id: uuid.UUID, human_id: str, version: int, project_id: uuid.UUID | None
    ) -> uuid.UUID:
        self.recorded.append((principal.member_id, plan_id, human_id, version, project_id))
        return APPROVAL


async def test_a_plans_steps_as_of_a_moment_are_read_from_the_execution_context_as_they_stood_then() -> None:
    execution = Execution()
    runs = ExecutionPlanRuns(cast("Provider[ExecutionApi]", provided(execution)))
    found = await runs.plan_steps(principal(ANA), PLAN, moment=THEN)
    assert (found, execution.asked) == (execution.answer, [(PLAN, THEN)])


async def test_a_plans_approval_is_recorded_in_the_ledger_and_named_by_its_id() -> None:
    ledger = Ledger()
    approvals = LedgerPlanApprovals(cast("Provider[LedgerApi]", provided(ledger)))
    approval = await approvals.record_plan_approval(
        principal(ANA), plan_id=PLAN, human_id="P-iabc00eeeeee", version=2, project_id=PROJECT
    )
    assert (approval, ledger.recorded) == (APPROVAL, [(ANA, PLAN, "P-iabc00eeeeee", 2, PROJECT)])
