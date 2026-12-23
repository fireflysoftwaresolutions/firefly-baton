"""Which token scope an initiative's own records need (R22.2, ADR 0024): each operation names its scope to
``require_initiative``, as it does for a project. A token with ``plans`` and not ``work`` writes an initiative's plan,
as it writes a project's; watching an initiative's item is a ``work`` change, which a read-only token may not make;
and a write never passes with the read scope, whichever scope the caller names.
"""

import dataclasses

import pytest

from baton_protocol.problems import ProblemType
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.errors import Forbidden
from baton_server.shared.kernel.principal import Principal, Scope
from baton_server.work.application.services import NewItem
from packages.server.tests.unit.work import test_plan_services as plans
from packages.server.tests.unit.work import test_work_services as work

SPEC = "# Checkout\n\n- **R1** (v1) One page for the card and the address.\n"


def scoped(principal: Principal, *scopes: Scope) -> Principal:
    return dataclasses.replace(principal, scopes=frozenset(scopes))


async def test_a_token_with_plans_but_not_work_writes_an_initiatives_plan() -> None:
    harness = plans.Harness()
    await harness.setup()
    initiative = await harness.portfolio.create_initiative(
        plans.principal(plans.ANA), slug="checkout", name="Checkout", project_ids=[harness.project]
    )
    writer = scoped(plans.principal(plans.BEN), Scope.READ, Scope.PLANS)

    view = await harness.service.create_plan(
        writer, kind="spec", title="Checkout", body=SPEC, initiative_id=initiative.initiative.id, reason="first draft"
    )

    assert view.plan.initiative_id == initiative.initiative.id
    with pytest.raises(Forbidden) as refused:
        await harness.service.create_plan(
            scoped(plans.principal(plans.BEN), Scope.READ, Scope.WORK),
            kind="spec",
            title="Checkout",
            body=SPEC,
            initiative_id=initiative.initiative.id,
            reason="first draft",
        )
    assert refused.value.slug is ProblemType.INSUFFICIENT_SCOPE


async def test_a_read_only_token_does_not_watch_an_initiatives_item() -> None:
    harness = work.Harness()
    await harness.setup()
    initiative = await harness.portfolio.create_initiative(
        work.principal(work.ANA), slug="checkout", name="Checkout", project_ids=[harness.project]
    )
    created = await harness.service.create_item(
        work.principal(work.BEN), NewItem(type="task", title="Card form", initiative_id=initiative.initiative.id)
    )
    human_id = created.item.human_id

    with pytest.raises(Forbidden) as refused:
        await harness.service.watch(scoped(work.principal(work.CARL), Scope.READ), human_id, watching=True)

    assert refused.value.slug is ProblemType.INSUFFICIENT_SCOPE
    assert harness.entries("watch.added") == []
    await harness.service.watch(scoped(work.principal(work.CARL), Scope.READ, Scope.WORK), human_id, watching=True)
    assert len(harness.entries("watch.added")) == 1


async def test_a_write_of_an_initiatives_records_never_passes_with_the_read_scope() -> None:
    harness = plans.Harness()
    await harness.setup()
    initiative = await harness.portfolio.create_initiative(
        plans.principal(plans.ANA), slug="checkout", name="Checkout", project_ids=[harness.project]
    )
    api = PortfolioApi(harness.portfolio)
    reader = scoped(plans.principal(plans.BEN), Scope.READ)

    with pytest.raises(ValueError, match="writing scope"):
        await api.require_initiative(reader, initiative.initiative.id, write=True, scope=Scope.READ)
    read = await api.require_initiative(reader, initiative.initiative.id, write=False, scope=Scope.READ)
    assert read.member
