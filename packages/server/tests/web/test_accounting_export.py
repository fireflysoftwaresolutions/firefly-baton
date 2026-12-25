"""``/v1/accounting/export`` over HTTP (R36.6, R36.2): a lead's JSON export of a project's month holds the figures
the accounting view shows her, and none over fewer than 3 people."""

import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator, Mapping
from typing import Any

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
    """A session of the member's Claude Code in the project on November ``day``, active ``minutes`` from 09:00."""
    start = dt.datetime(2026, 11, day, 9, 0, tzinfo=dt.UTC)
    agent = uuid.uuid4()
    harness.members.agents[agent] = "claude-code"
    await harness.intervals.add(
        ActiveInterval(
            uuid.uuid4(),
            ORG,
            uuid.uuid4(),
            agent,
            member,
            WorkContext(harness.project, None, None, None),
            start,
            start + dt.timedelta(minutes=minutes),
            start + dt.timedelta(minutes=minutes - 5),
        )
    )


Row = tuple[str, str, tuple[object, object, object]]
"""A group (total, day, item or agent kind), its key, and its wall minutes, agent minutes and suppressed reason."""


def figures(found: Mapping[str, object]) -> tuple[object, object, object]:
    return (found.get("wall_minutes"), found.get("agent_minutes"), found.get("suppressed"))


def exported(web: Web, project: str) -> list[Row]:
    """Lea's export of the project's November, read through the contract and parsed as JSON."""
    answered = web.client.get(f"/v1/accounting/export?scope=project&id={project}&month=2026-11", headers=bearer("lea"))
    answer(answered, "accountingExport", 200)
    rows = json.loads(answered.body)["rows"]
    assert all((row["scope"], row["id"]) == ("project", project) for row in rows)
    return [(row["group"], row["key"], figures(row)) for row in rows]


def viewed(web: Web, project: str) -> list[Row]:
    """What Lea's time reads of the project's November show her: its total, then its days, items and agent kinds."""

    def read(group_by: str = "") -> dict[str, Any]:
        path = f"/v1/accounting/time?scope=project&id={project}&month=2026-11{group_by and '&group_by=' + group_by}"
        return answer(web.client.get(path, headers=bearer("lea")), "accountingTime", 200)

    rows: list[Row] = [("total", "2026-11", figures(read()))]
    for group_by in ("day", "item", "agent_kind"):
        rows += [(group_by, group["key"], figures(group)) for group in read(group_by)["groups"]]
    return rows


async def test_a_months_json_export_holds_the_views_figures_and_none_over_fewer_than_three_people(web: Web) -> None:
    """AC-130: Ana, Ben and Cara worked in Payments on November 3 and only Ana and Ben on November 10, with Claude
    Code. Lea's export of November parses as JSON and holds the totals the accounting view shows her, row for row: the
    month's total, each day, the item and the agent kind. November 3 carries its minutes; November 10, which covers
    two people, carries "fewer than 3 people" and no number, and so do the total, the item and Claude Code, which
    hold it."""
    harness = web.harness
    for member, minutes in ((ANA, 60), (BEN, 30), (CARA, 20)):
        await worked(harness, member, 3, minutes)
    for member in (ANA, BEN):
        await worked(harness, member, 10, 45)
    project = encode("prj", harness.project)

    rows = exported(web, project)

    assert rows == viewed(web, project)
    assert rows == [
        ("total", "2026-11", (None, None, SUPPRESSED)),
        ("day", "2026-11-03", (60.0, 110.0, None)),
        ("day", "2026-11-10", (None, None, SUPPRESSED)),
        ("item", "none", (None, None, SUPPRESSED)),
        ("agent_kind", "claude-code", (None, None, SUPPRESSED)),
    ]


async def test_a_months_export_holds_its_total_with_its_number_when_every_cell_covers_three_people(web: Web) -> None:
    """Ana, Ben and Cara worked in Payments on November 3 only: Lea's export of November holds the month's total with
    its minutes, as her time read shows it."""
    harness = web.harness
    for member, minutes in ((ANA, 60), (BEN, 30), (CARA, 20)):
        await worked(harness, member, 3, minutes)
    project = encode("prj", harness.project)

    rows = exported(web, project)

    assert rows == viewed(web, project)
    assert rows[0] == ("total", "2026-11", (60.0, 110.0, None))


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
