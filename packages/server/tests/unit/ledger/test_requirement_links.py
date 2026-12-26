"""Links to a plan's requirement ids (R26.5): an id the plan's body carries is addressable, any other id is not."""

import uuid

import pytest

from baton_server.ledger.application.access import LedgerAccess
from baton_server.ledger.application.commands import CreateTraceLink
from baton_server.ledger.application.trace import TraceService
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.events import TextField
from baton_server.work.application.api import ItemDirectory
from baton_server.work.domain.plans import Plan, PlanKind
from packages.server.tests.unit.ledger.test_ledger_services import ANA, ORG, Harness, principal
from packages.server.tests.unit.work.fakes import MemoryPlans

PLAN = "P-ii8hy6i0cnzb"
MIGRATION = "P-ii8hy6i0cnzc"
REQUIREMENTS = "# Refunds\n\n## Requirements\n\n| ID | Requirement | Priority |\n| --- | --- | --- |\n" + "".join(
    f"| R{n} | Refund rule number {n}. | must |\n" for n in range(1, 10)
)


class Linking:
    """The ledger harness, its trace reading the plans of ``plans``, which hold ``plan``."""

    def __init__(self, harness: Harness, plans: MemoryPlans, plan: Plan) -> None:
        self.harness = harness
        self.plans = plans
        self.plan = plan
        self.trace = TraceService(
            harness.graph,
            harness.results,
            harness.checks,
            harness.approvals,
            LedgerAccess(PortfolioApi(harness.portfolio)),
            harness.journal,
            harness.clock,
            ItemDirectory(harness.items, plans),
            PortfolioApi(harness.portfolio),
            harness.nodes,
        )

    async def link_item_to(self, requirement: str) -> None:
        await self.trace.link(
            CreateTraceLink(
                principal(ANA), f"item:{self.harness.item}", "baton:implements", f"requirement:{requirement}"
            )
        )


@pytest.fixture
async def linking() -> Linking:
    harness = Harness()
    await harness.setup()
    plans = MemoryPlans()
    plan, revision, _ = Plan.create(
        id=uuid.uuid4(),
        org_id=ORG,
        human_id=PLAN,
        kind=PlanKind.PLAN,
        project_id=harness.project,
        initiative_id=None,
        title="Refunds",
        body=TextField("body", REQUIREMENTS, ANA, text_id=uuid.uuid4()),
        reason=TextField("reason", "first draft", ANA, text_id=uuid.uuid4()),
        member_id=ANA,
        now=harness.clock.current,
    )
    await plans.add(plan, revision)
    return Linking(harness, plans, plan)


async def test_an_item_links_to_a_requirement_its_plan_carries_and_an_id_the_plan_lacks_is_refused(
    linking: Linking,
) -> None:
    """AC-103: the plan holds R1 to R9 in a requirements table; T-1 links to P-1#R4, which the plan carries, and
    P-1#R10 is refused as unknown."""
    harness = linking.harness
    assert {name: anchor.heading for name, anchor in linking.plan.anchors.items()} == {
        f"R{n}": f"Refund rule number {n}." for n in range(1, 10)
    }
    await linking.link_item_to(f"{PLAN}#R4")
    assert (f"item:{harness.item}", "baton:implements", f"requirement:{PLAN}#R4") in harness.edges()
    (entry,) = harness.entries("trace.linked")
    assert entry.payload == {"relation": "baton:implements", "to_type": "requirement", "to_id": f"{PLAN}#R4"}

    with pytest.raises((NotFound, ValidationFailed)):
        await linking.link_item_to(f"{PLAN}#R10")
    assert not any(to_ref == f"requirement:{PLAN}#R10" for _, _, to_ref in harness.edges())
    assert len(harness.entries("trace.linked")) == 1


async def test_a_requirement_id_in_a_doc_is_no_anchor_to_link_to(linking: Linking) -> None:
    """AC-150: MIGRATION.md is a doc whose body carries **R1**, and Ana reads it; a doc has versions but no
    requirement ids (R26.7), so her link of T-1 to R1 of it is refused as unknown and nothing is linked."""
    harness = linking.harness
    doc, revision, _ = Plan.create(
        id=uuid.uuid4(),
        org_id=ORG,
        human_id=MIGRATION,
        kind=PlanKind.DOC,
        project_id=harness.project,
        initiative_id=None,
        title="MIGRATION.md",
        body=TextField("body", "# Migration\n\n- **R1** (v1) Refunds move per currency.\n", ANA, text_id=uuid.uuid4()),
        reason=TextField("reason", "imported", ANA, text_id=uuid.uuid4()),
        member_id=ANA,
        now=harness.clock.current,
    )
    await linking.plans.add(doc, revision)

    with pytest.raises((NotFound, ValidationFailed)):
        await linking.link_item_to(f"{MIGRATION}#R1")
    assert harness.entries("trace.linked") == []
