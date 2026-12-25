"""``/v1/accounting/export`` over HTTP (R36.6, R36.2): a lead's JSON export of a project's month holds the figures
the accounting view shows her, and none over fewer than 3 people."""

import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator

import pytest

from baton_protocol.ids import encode
from baton_server.journal.application.api import Journal
from baton_server.ledger.application.accounting import AccountingService
from baton_server.ledger.application.findings import FindingService
from baton_server.ledger.application.ports import Execution
from baton_server.ledger.application.results import ResultService
from baton_server.ledger.application.trace import TraceService
from baton_server.ledger.domain.accounting import ActiveInterval, WorkContext
from baton_server.shared.kernel.references import References
from baton_server.shared.web.as_of import StateReads
from packages.server.tests.unit.coordination.fakes import MemoryPositions
from packages.server.tests.unit.ledger.test_ledger_services import ANA, BEN, CARA, LEA, ORG, Harness, principal
from packages.server.tests.web.support import FakeReferences, answer, bearer, web_client
from packages.server.tests.web.test_ledger import BEANS, CALLERS, Web

SUPPRESSED = "fewer than 3 people"


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    harness = Harness()
    await harness.setup()
    overrides = {
        ResultService: harness.service,
        Execution: harness.execution,
        TraceService: harness.trace,
        AccountingService: harness.accounting,
        FindingService: harness.finding_service,
        References: FakeReferences(),
        StateReads: StateReads(Journal(harness.memory, harness.clock, positions=MemoryPositions())),
    }
    callers = {**CALLERS, "lea": principal(LEA)}
    async with web_client(*BEANS, callers=callers, overrides=overrides) as client:
        yield Web(client, harness)


async def worked(harness: Harness, member: uuid.UUID, day: int, minutes: int) -> None:
    start = dt.datetime(2026, 11, day, 9, 0, tzinfo=dt.UTC)
    await harness.intervals.add(
        ActiveInterval(
            uuid.uuid4(),
            ORG,
            uuid.uuid4(),
            uuid.uuid4(),
            member,
            WorkContext(harness.project, None, None, None),
            start,
            start + dt.timedelta(minutes=minutes),
            start + dt.timedelta(minutes=minutes - 5),
        )
    )


async def test_a_months_json_export_holds_the_views_figures_and_none_over_fewer_than_three_people(web: Web) -> None:
    """AC-130 (in part: the export has no row of the period's total, which the view shows): Ana, Ben and Cara worked
    in Payments on November 3 and only Ana and Ben on November 10. Lea's export of November parses as JSON; its day
    rows are the view's figures by day: November 3 with its minutes, November 10 "fewer than 3 people" and no
    number."""
    harness = web.harness
    for member, minutes in ((ANA, 60), (BEN, 30), (CARA, 20)):
        await worked(harness, member, 3, minutes)
    for member in (ANA, BEN):
        await worked(harness, member, 10, 45)
    project = encode("prj", harness.project)
    period = "&month=2026-11"

    exported = web.client.get(f"/v1/accounting/export?scope=project&id={project}{period}", headers=bearer("lea"))
    answer(exported, "accountingExport", 200)
    rows = json.loads(exported.body)["rows"]
    view = answer(
        web.client.get(f"/v1/accounting/time?scope=project&id={project}&group_by=day{period}", headers=bearer("lea")),
        "accountingTime",
        200,
    )

    days = {row["key"]: row for row in rows if row["group"] == "day"}
    shown = {group["key"]: group for group in view["groups"]}
    assert set(days) == set(shown)
    for key, row in days.items():
        group = shown[key]
        assert (row["wall_minutes"], row["agent_minutes"], row["suppressed"]) == (
            group.get("wall_minutes"),
            group.get("agent_minutes"),
            group.get("suppressed"),
        ), key
    assert (days["2026-11-03"]["wall_minutes"], days["2026-11-03"]["agent_minutes"]) == (60.0, 110.0)
    assert (days["2026-11-10"]["wall_minutes"], days["2026-11-10"]["suppressed"]) == (None, SUPPRESSED)
    assert all(row["scope"] == "project" and row["id"] == project for row in rows)
    # the withheld November 10 covers two people, so the total is withheld, and the one item row, which would be it
    assert (view["wall_minutes"], view["suppressed"]) == (None, SUPPRESSED)
    assert [(row["key"], row["wall_minutes"]) for row in rows if row["group"] == "item"] == [("none", None)]


async def test_a_months_total_over_three_people_answers_its_number_with_no_suppressed_reason(web: Web) -> None:
    """Ana, Ben and Cara worked in Payments on November 3 only: Lea's time read of November shows its total, with
    suppressed null, as the contract declares it."""
    harness = web.harness
    for member, minutes in ((ANA, 60), (BEN, 30), (CARA, 20)):
        await worked(harness, member, 3, minutes)
    project = encode("prj", harness.project)

    view = answer(
        web.client.get(f"/v1/accounting/time?scope=project&id={project}&month=2026-11", headers=bearer("lea")),
        "accountingTime",
        200,
    )

    assert (view["wall_minutes"], view["agent_minutes"], view["contributors"], view["suppressed"]) == (
        60.0,
        110.0,
        3,
        None,
    )
