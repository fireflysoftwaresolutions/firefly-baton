"""A page's plans come from one read (``PlanRepository.many``): a board by plan with many plans sends the statements
one plan does, and a page with no plan sends none. The plans are a research team's quarter: three studies."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from baton_server.work.domain.plans import Plan, PlanKind, Revision
from packages.server.tests.integration.test_inbox_order_pages import captured
from packages.server.tests.integration.test_work_history import T0, plans, run, stored, work

__all__ = ["work"]  # the work repositories' context, as the history tests build it


async def study(organization: Any, number: int) -> Plan:
    body = await stored(organization, "body", f"# Study {number}")
    digest = hashlib.sha256(f"# Study {number}".encode()).hexdigest()
    plan = Plan(
        uuid.uuid4(),
        organization.id,
        f"P-0000000001{number:02d}",
        PlanKind.PLAN,
        organization.project_id,
        None,
        f"Study {number}",
        body,
        digest,
        T0,
        T0,
        owner_member_id=organization.member_id,
    )
    await plans.add(plan, Revision(plan.id, 1, body, digest, True, body, T0, organization.member_id))
    return plan


async def test_the_plans_of_a_page_come_in_the_statements_of_one_plan(work: Any, organization: Any) -> None:
    async def make() -> list[Plan]:
        return [await study(organization, number) for number in (1, 2, 3)]

    made = await run(organization, make)
    ids = [plan.id for plan in made]
    with captured() as one:
        alone = await run(organization, lambda: plans.many(organization.id, ids[:1]))
    with captured() as three:
        together = await run(organization, lambda: plans.many(organization.id, ids))
    with captured() as none:
        empty = await run(organization, lambda: plans.many(organization.id, []))
    assert (list(alone), sorted(together), empty) == ([ids[0]], sorted(ids), {})
    assert {plan.title for plan in together.values()} == {"Study 1", "Study 2", "Study 3"}
    assert len(three) == len(one)
    reads = [statement for statement, _ in three if "FROM baton.plans" in statement]
    assert len(reads) == 1
    assert not [statement for statement, _ in none if "FROM baton.plans" in statement]
