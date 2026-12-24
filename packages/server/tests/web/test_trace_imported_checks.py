"""``walkTrace`` tells, on an item or plan node that imported devkit audit records name, whether baton verified all
of them (``TraceNode.imported_checks``, D339, D364), from the journal's imported records; every other node, and
every node while no reader of those records is bound, answers null. Every answer is validated against the
contract."""

import uuid
from collections.abc import AsyncIterator, Collection, Mapping
from typing import Any

import pytest

from baton_server.journal.application.api import Journal
from baton_server.ledger.application.access import LedgerAccess
from baton_server.ledger.application.accounting import AccountingService
from baton_server.ledger.application.findings import FindingService
from baton_server.ledger.application.ports import Execution, ImportedChecks
from baton_server.ledger.application.results import ResultService
from baton_server.ledger.application.trace import TraceService
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.references import References
from baton_server.shared.web.as_of import StateReads
from baton_server.work.application.api import ItemDirectory
from packages.server.tests.unit.coordination.fakes import MemoryPositions
from packages.server.tests.unit.ledger.test_ledger_services import ANA, BEN, CARA, OUTSIDER, SHA, Harness
from packages.server.tests.unit.work.fakes import MemoryPlans
from packages.server.tests.web.support import FakeReferences, answer, bearer, web_client
from packages.server.tests.web.test_ledger import BEANS, CALLERS, Web, record


class FixedChecks:
    """The imported records' checks by target, as the journal would answer them, and the targets each read asked."""

    def __init__(self, checks: Mapping[str, tuple[bool, bool]]) -> None:
        self.checks = dict(checks)
        self.asked: list[set[str]] = []

    async def imported_checks(self, org_id: uuid.UUID, targets: Collection[str]) -> Mapping[str, tuple[bool, bool]]:
        self.asked.append(set(targets))
        return {target: found for target, found in self.checks.items() if target in targets}


def trace_of(harness: Harness, imported: ImportedChecks | None) -> TraceService:
    api = PortfolioApi(harness.portfolio)
    return TraceService(
        harness.graph,
        harness.results,
        harness.checks,
        harness.approvals,
        LedgerAccess(api),
        harness.journal,
        harness.clock,
        ItemDirectory(harness.items, MemoryPlans()),
        api,
        harness.nodes,
        imported=imported,
    )


async def served(imported: ImportedChecks | None) -> AsyncIterator[Web]:
    harness = Harness()
    await harness.setup()
    references = FakeReferences()
    for member, name in ((ANA, "Ana"), (BEN, "Ben"), (CARA, "Cara"), (OUTSIDER, "Olga")):
        references.person(member, name)
    overrides = {
        ResultService: harness.service,
        Execution: harness.execution,
        TraceService: trace_of(harness, imported),
        AccountingService: harness.accounting,
        FindingService: harness.finding_service,
        References: references,
        StateReads: StateReads(Journal(harness.memory, harness.clock, positions=MemoryPositions())),
    }
    async with web_client(*BEANS, callers=CALLERS, overrides=overrides) as client:
        yield Web(client, harness)


CHECKS = FixedChecks({"T-ihu5cyodam75": (True, False)})


@pytest.fixture
async def checked() -> AsyncIterator[Web]:
    async for web in served(CHECKS):
        yield web


@pytest.fixture
async def unbound() -> AsyncIterator[Web]:
    async for web in served(None):
        yield web


def walk_to_the_item(web: Web) -> dict[str, Any]:
    answer(record(web), "recordResult", 201)
    link = {"from": f"commit:{SHA}", "relation": "baton:partOf", "to": f"item:{web.harness.item}"}
    answer(web.client.post("/v1/trace/links", headers=bearer("ana"), json=link), "createTraceLink", 201)
    walked = web.client.get(f"/v1/trace?node=commit:{SHA}&direction=up&relation=baton:partOf", headers=bearer("ana"))
    return answer(walked, "walkTrace", 200)


def test_an_item_node_tells_whether_baton_verified_its_imported_records(checked: Web) -> None:
    page = walk_to_the_item(checked)
    [item] = [node for node in page["nodes"] if node["type"] == "item"]
    assert item["imported_checks"] == {"hash_checked": True, "link_checked": False}
    assert page["start"]["imported_checks"] is None  # a commit is never what an audit record names
    assert {checked.harness.item} in CHECKS.asked


def test_without_a_reader_of_imported_records_every_node_answers_null(unbound: Web) -> None:
    page = walk_to_the_item(unbound)
    assert [node["imported_checks"] for node in [page["start"], *page["nodes"]]] == [None, None]
