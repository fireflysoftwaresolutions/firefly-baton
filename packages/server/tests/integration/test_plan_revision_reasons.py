"""A plan's revisions and their reasons on the real schema (``plan_revisions_reason_ck``): ``createPlan`` takes its
reason as optional, so a plan's first revision may have none; every later revision whose body changed keeps one.
"""

from __future__ import annotations

import datetime as dt
import secrets
import uuid
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import pytest
from pyfly.context import ApplicationContext

from baton_server.journal.adapters.persistence import TextRepository
from baton_server.journal.domain.entries import StoredText
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.work.adapters.persistence.work import SqlPlans
from baton_server.work.domain.plans import Plan, PlanKind
from packages.server.tests.integration.units import in_unit, slice_of

T0 = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)

plans, texts = SqlPlans(), TextRepository()


@pytest.fixture
async def work(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlPlans, TextRepository, pool_size=2) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "work")


async def stored(org: Any, field: str, body: str) -> TextField:
    text = StoredText.commit(uuid.uuid4(), TextField(field, body, org.member_id))
    await texts.add(org.id, text)
    return TextField(field, body, org.member_id, text_id=text.id, commitment=text.commitment)


async def created_without_a_reason(org: Any) -> Plan:
    async def create() -> Plan:
        plan, revision, _ = Plan.create(
            id=uuid.uuid4(),
            org_id=org.id,
            human_id=f"P-{secrets.token_hex(6)}",
            kind=PlanKind.PLAN,
            project_id=org.project_id,
            initiative_id=None,
            title="Bakery market scan",
            body=await stored(org, "body", "# Scope\nIndependent bakeries in the region."),
            reason=None,
            member_id=org.member_id,
            now=T0,
        )
        await plans.add(plan, revision)
        return plan

    return await in_unit(settings(org), create)


async def test_a_plan_created_without_a_reason_is_revised_with_one(work: Any, organization: Any) -> None:
    plan = await created_without_a_reason(organization)

    async def revise() -> TextField:
        reason = await stored(organization, "reason", "Add the chain stores the client asked for")
        body = await stored(organization, "body", "# Scope\nIndependent bakeries and regional chains.")
        revision, _ = plan.revise(
            body=body, reason=reason, title=None, based_on=1, member_id=organization.member_id, now=T0
        )
        await plans.save(plan, based_on=1, revision=revision)
        return reason

    reason = await in_unit(settings(organization), revise)
    page = await in_unit(
        settings(organization), lambda: plans.revisions(organization.id, plan.id, PageRequest(limit=10))
    )
    assert [(revision.version, revision.body_changed, revision.reason) for revision in page.items] == [
        (2, True, reason),
        (1, True, None),
    ]


async def test_a_later_revision_whose_body_changed_still_needs_its_reason(
    baton: Any, work: Any, organization: Any
) -> None:
    plan = await created_without_a_reason(organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        body, digest = await connection.fetchrow(
            "SELECT body_text_id, body_sha256 FROM baton.plan_revisions WHERE org_id = $1 AND plan_id = $2",
            organization.id,
            plan.id,
        )
        with pytest.raises(asyncpg.CheckViolationError, match="plan_revisions_reason_ck"):
            await connection.execute(
                "INSERT INTO baton.plan_revisions (org_id, plan_id, version, body_text_id, body_sha256, body_changed) "
                "VALUES ($1, $2, 2, $3, $4, true)",
                organization.id,
                plan.id,
                body,
                digest,
            )
