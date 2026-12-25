"""Reads narrower than a cell (ADR 0058, C-SN-08): a team, a step, a run, an activity, an agent, a session or another
member covers part of a cell (a day, item, project and kind of work). Such a read numbers a cell's part only when the
part is the reader's own, or may be shown with the rest of its cell holding no one's time but the reader's, so no
shown number of one read less a shown number of another read of the month gives the time of fewer than 3 people.
Each test is an abuse case's probe on the ledger's in-memory ports."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from baton_protocol.ids import encode
from baton_server.ledger.application.commands import AccountingTime
from baton_server.ledger.domain.accounting import ActiveInterval, WorkContext
from baton_server.shared.kernel.principal import ProjectRole
from baton_server.work.domain.items import Actor, WorkItem
from packages.server.tests.unit.ledger.test_ledger_services import AGENT, ANA, ORG, Harness, principal

XAVI = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000f1f1")
S1 = uuid.UUID(int=5001)
SUPPRESSED = "fewer than 3 people"


def at(day: int, hour: int, minute: int = 0, *, month: int = 11) -> dt.datetime:
    return dt.datetime(2026, month, day, hour, minute, tzinfo=dt.UTC)


def pay(harness: Harness, number: int) -> uuid.UUID:
    """Payments' task PAY-``number``."""
    created, _ = WorkItem.create(
        id=uuid.UUID(int=4000 + number),
        org_id=ORG,
        human_id=f"PAY-{number}",
        type="task",
        project_id=harness.project,
        initiative_id=None,
        title=f"Payments task {number}",
        actor=Actor(ANA, ProjectRole.MAINTAINER),
        now=harness.clock.current,
    )
    harness.items.rows[created.id] = created
    return created.id


async def stretch(
    harness: Harness,
    member: uuid.UUID,
    start: dt.datetime,
    minutes: int,
    *,
    item: uuid.UUID,
    step: uuid.UUID,
    agent: uuid.UUID = AGENT,
    activity: uuid.UUID | None = None,
) -> None:
    """One interval of the member's own session on ``step`` of ``item`` in Payments, of kind of work backend."""
    harness.execution.kinds[step] = "backend"
    await harness.intervals.add(
        ActiveInterval(
            uuid.uuid4(),
            ORG,
            uuid.uuid4(),
            agent,
            member,
            WorkContext(harness.project, item, activity, step),
            start,
            start + dt.timedelta(minutes=minutes),
            start + dt.timedelta(minutes=minutes - 5),
        )
    )


@pytest.fixture
async def payments() -> Harness:
    built = Harness()
    await built.setup()
    return built


async def test_anas_day_shared_with_xavi_shows_fewer_than_3_people_with_her_share(payments: Harness) -> None:
    """Ana works 30 minutes and Xavi 20 on December 15, nobody else; once the replay bound has passed after that day,
    Ana's read of the project by day shows the day and the total with her own 30 minutes and the reason they are not
    the whole: fewer than 3 people."""
    pay1 = pay(payments, 1)
    await stretch(payments, ANA, at(15, 9, month=12), 30, item=pay1, step=S1)
    await stretch(payments, XAVI, at(15, 11, month=12), 20, item=pay1, step=S1)
    payments.clock.current = at(23, 10, month=12)

    view = await payments.accounting.time(
        AccountingTime(principal(ANA), "project", encode("prj", payments.project), group_by="day", month="2026-12")
    )

    seen = [(g.key, g.figure.wall_minutes, g.figure.contributors, g.figure.suppressed) for g in view.groups]
    assert seen == [("2026-12-15", 30.0, 1, SUPPRESSED)]
    total = view.total
    assert (total.wall_minutes, total.contributors, total.suppressed) == (30.0, 1, SUPPRESSED)
