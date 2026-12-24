"""The trace shows a plan or an item that belongs to an initiative, with no project of its own, only to a reader who
may see that initiative (R1.5, CWE-204): to anyone else a walk from it answers as a walk from an id that names
nothing, and its title appears nowhere.

The initiative is Ana's cash close, whose only member project is the payments project her team alone sees. Olga
leads another team and sees neither."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest

from baton_server.journal.application.api import Journal
from baton_server.ledger.application.access import LedgerAccess
from baton_server.ledger.application.accounting import AccountingService
from baton_server.ledger.application.findings import FindingService
from baton_server.ledger.application.ports import Execution, TraceEdge
from baton_server.ledger.application.results import ResultService
from baton_server.ledger.application.trace import TraceService
from baton_server.ledger.domain.refs import NodeRef, Relation
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.principal import ProjectRole
from baton_server.shared.kernel.references import References
from baton_server.shared.web.as_of import StateReads
from baton_server.work.application.api import ItemDirectory
from baton_server.work.domain.items import Actor, WorkItem
from baton_server.work.domain.plans import Plan
from packages.server.tests.unit.coordination.fakes import MemoryPositions
from packages.server.tests.unit.ledger.test_ledger_services import ANA, ORG, OUTSIDER, Harness, principal
from packages.server.tests.unit.work.fakes import MemoryPlans
from packages.server.tests.web.support import FakeReferences, answer, bearer, web_client
from packages.server.tests.web.test_ledger import BEANS, CALLERS, Web

PLAN, UNKNOWN_PLAN = "P-ihu5cyodam75", "P-ihu5cyodam76"
ITEM, UNKNOWN_ITEM = "T-ihu5cyodam77", "T-ihu5cyodam78"
PLAN_TITLE, ITEM_TITLE = "Q1 cash forecast", "Quarterly salaries"


async def in_the_initiative(harness: Harness, plans: MemoryPlans) -> None:
    """Ana's initiative over her team's project, with a plan and an item of its own and no project."""
    view = await harness.portfolio.create_initiative(
        principal(ANA), slug="cash-close", name="Cash close", project_ids=[harness.project]
    )
    initiative = view.initiative.id
    body = await harness.journal.store_text(
        ORG, "body", "# Cash forecast\n\nThe first quarter's receipts by week.\n", author_member_id=ANA, limit=200_000
    )
    plan, revision, _ = Plan.create(
        id=uuid.UUID(int=0x91A),
        org_id=ORG,
        human_id=PLAN,
        kind="plan",
        project_id=None,
        initiative_id=initiative,
        title=PLAN_TITLE,
        body=body,
        reason=None,
        member_id=ANA,
        now=harness.clock.current,
    )
    await plans.add(plan, revision)
    item, _ = WorkItem.create(
        id=uuid.UUID(int=0x17E),
        org_id=ORG,
        human_id=ITEM,
        type="task",
        project_id=None,
        initiative_id=initiative,
        title=ITEM_TITLE,
        actor=Actor(ANA, ProjectRole.MAINTAINER),
        now=harness.clock.current,
    )
    harness.items.rows[item.id] = item


@pytest.fixture
async def traced() -> AsyncIterator[Web]:
    harness = Harness()
    await harness.setup()
    plans = MemoryPlans()
    await in_the_initiative(harness, plans)
    api = PortfolioApi(harness.portfolio)
    trace = TraceService(
        harness.graph,
        harness.results,
        harness.checks,
        harness.approvals,
        LedgerAccess(api),
        harness.journal,
        harness.clock,
        ItemDirectory(harness.items, plans),
        api,
        harness.nodes,
    )
    references = FakeReferences()
    for member, name in ((ANA, "Ana"), (OUTSIDER, "Olga")):
        references.person(member, name)
    overrides = {
        ResultService: harness.service,
        Execution: harness.execution,
        TraceService: trace,
        AccountingService: harness.accounting,
        FindingService: harness.finding_service,
        References: references,
        StateReads: StateReads(Journal(harness.memory, harness.clock, positions=MemoryPositions())),
    }
    async with web_client(*BEANS, callers=CALLERS, overrides=overrides) as client:
        yield Web(client, harness)


def walk(traced: Web, node: str, who: str, status: int) -> dict[str, Any]:
    return answer(traced.client.get(f"/v1/trace?node={node}", headers=bearer(who)), "walkTrace", status)


def same_problem(hidden: dict[str, Any], unknown: dict[str, Any]) -> None:
    """The two answers are one problem: every field but the instance, the request's own id."""
    assert hidden["detail"] == "No such node."
    assert {key: value for key, value in hidden.items() if key != "instance"} == {
        key: value for key, value in unknown.items() if key != "instance"
    }


async def test_a_walk_from_a_plan_of_an_initiative_the_reader_cannot_see_answers_as_from_an_unknown_plan(
    traced: Web,
) -> None:
    hidden = walk(traced, f"plan:{PLAN}", "outsider", 404)
    same_problem(hidden, walk(traced, f"plan:{UNKNOWN_PLAN}", "outsider", 404))
    assert PLAN_TITLE not in str(hidden)
    assert walk(traced, f"plan:{PLAN}", "ana", 200)["start"]["label"] == PLAN_TITLE  # the initiative's own see it


async def test_a_walk_from_an_item_of_an_initiative_the_reader_cannot_see_answers_as_from_an_unknown_item(
    traced: Web,
) -> None:
    hidden = walk(traced, f"item:{ITEM}", "outsider", 404)
    same_problem(hidden, walk(traced, f"item:{UNKNOWN_ITEM}", "outsider", 404))
    assert ITEM_TITLE not in str(hidden)
    assert walk(traced, f"item:{ITEM}", "ana", 200)["start"]["label"] == ITEM_TITLE


async def test_an_edge_into_a_hidden_plan_starts_no_walk_from_it_and_a_visible_one_keeps_its_title(traced: Web) -> None:
    """Only a cited source (a ``uri`` node) starts a walk because an edge leads to it: the item that implements the
    plan, an edge with no project, neither opens the plan to Olga nor turns Ana's start into a bare id."""
    plan = NodeRef.parse(f"plan:{PLAN}")
    edge = TraceEdge(
        uuid.UUID(int=0xED6E),
        ORG,
        NodeRef.parse(f"item:{ITEM}"),
        Relation.IMPLEMENTS,
        plan,
        uuid.UUID(int=0xE47),
        traced.harness.clock.current,
    )
    await traced.harness.graph.add([edge])
    down = f"plan:{PLAN}&direction=down"
    hidden = walk(traced, down, "outsider", 404)
    same_problem(hidden, walk(traced, f"plan:{UNKNOWN_PLAN}&direction=down", "outsider", 404))
    seen = walk(traced, down, "ana", 200)
    assert (seen["start"]["ref"], seen["start"]["label"]) == (str(plan), PLAN_TITLE)
    assert [(e["from"], e["to"]) for e in seen["edges"]] == [(f"item:{ITEM}", str(plan))]
