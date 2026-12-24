"""A due date falls due in the project's time zone (AC-322, R58.7): an item due on a day is overdue from 00:00 of the
next day in its project's zone, the same moment for every reader wherever they are."""

# ruff: noqa: F811  (each test takes the imported ``harness`` fixture as its argument)

import datetime as dt

from baton_server.portfolio.domain.projects import ProjectChanges
from packages.server.tests.unit.work.test_work_services import ANA, BEN, Harness, harness, principal  # noqa: F401


async def overdue_for_each_reader(harness: Harness, ref: str, at: dt.datetime) -> list[bool]:
    harness.clock.current = at
    return [(await harness.service.item(principal(reader), ref)).overdue for reader in (ANA, BEN)]


async def test_an_item_due_jan_15_is_overdue_for_every_reader_only_from_midnight_in_madrid(
    harness: Harness,
) -> None:
    """AC-322 (R58.7): the project's time zone is Europe/Madrid and DOC-3 is due 2027-01-15; at 23:30 in Madrid
    (17:30 in New York) it is overdue for no reader, and at 00:05 on Jan 16 in Madrid it is overdue for every reader.
    The console's words for a reader in New York, "due Jan 15 (Madrid)", are proved in the project tabs' spec."""
    await harness.portfolio.update_project(
        principal(ANA), harness.project, ProjectChanges(time_zone="Europe/Madrid"), based_on=1
    )
    doc3 = await harness.new("Draft the pricing section", due_date=dt.date(2027, 1, 15))

    before_midnight = await overdue_for_each_reader(harness, doc3, dt.datetime(2027, 1, 15, 22, 30, tzinfo=dt.UTC))
    after_midnight = await overdue_for_each_reader(harness, doc3, dt.datetime(2027, 1, 15, 23, 5, tzinfo=dt.UTC))

    assert (before_midnight, after_midnight) == ([False, False], [True, True])
