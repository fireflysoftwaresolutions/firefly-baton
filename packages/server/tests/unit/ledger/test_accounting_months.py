"""Accounting figures by difference (D986, C-SN-07, C-SN-08, TM-39): the accounting reads take one calendar month of
the organization's time zone, the estimates of a month carry numbers only once it is final, a kind of work counts
fixed blocks of 20 samples, and a time report's total is withheld when the time it withholds could be subtracted
from it. Each test is an abuse case's probe on the ledger's in-memory ports: no number a reader gets, in one read or
in two, differs from another by the time of fewer than 3 other people."""

from __future__ import annotations

import datetime as dt
import itertools
import uuid

import pytest

from baton_protocol.ids import encode
from baton_server.ledger.application.commands import AccountingEstimates, AccountingExport, AccountingTime
from baton_server.ledger.application.ports import Planned
from baton_server.ledger.domain.accounting import ActiveInterval, WorkContext
from baton_server.ledger.domain.refs import NodeRef, NodeType
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.principal import ProjectRole
from baton_server.work.domain.items import Actor, WorkItem
from packages.server.tests.unit.ledger.test_ledger_services import (
    AGENT,
    ANA,
    ANAS_SESSION,
    BEN,
    CARA,
    ITEM_ID,
    LEA,
    ORG,
    Harness,
    principal,
)

DAN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000f0f0")
XAVI = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000f1f1")
YARA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000f2f2")
ZOE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000f3f3")
KIND = "review"
NOT_FINAL = "the month is not final"
DAY_NOT_FINAL = "the day is not final"
SUPPRESSED = "fewer than 3 people"


def at(day: int, hour: int, minute: int = 0, *, month: int = 12, year: int = 2026) -> dt.datetime:
    return dt.datetime(year, month, day, hour, minute, tzinfo=dt.UTC)


async def worked(
    harness: Harness, member: uuid.UUID, start: dt.datetime, minutes: int, *, step: uuid.UUID | None = None
) -> None:
    """One interval of the member's own session on the item in Payments."""
    await harness.intervals.add(
        ActiveInterval(
            uuid.uuid4(),
            ORG,
            uuid.uuid4(),
            AGENT,
            member,
            WorkContext(harness.project, ITEM_ID, None, step),
            start,
            start + dt.timedelta(minutes=minutes),
            start + dt.timedelta(minutes=minutes - 5),
        )
    )


def step_row(step: uuid.UUID, estimate: int, closed: dt.datetime, *, kind: str | None = KIND) -> Planned:
    return Planned(NodeRef.of(NodeType.STEP, step), estimate, kind, frozenset({step}), closed_at=closed)


def numbers(rows: object) -> dict[str, float | None]:
    return {row.ref: row.actual_minutes for row in rows}  # type: ignore[attr-defined]


@pytest.fixture
async def payments() -> Harness:
    built = Harness()
    await built.setup()
    return built


# -- the estimates report (AB-100) -------------------------------------------------------------------------------


async def test_dans_review_step_is_never_the_difference_of_two_estimates_reads(payments: Harness) -> None:
    """AC-522, AB-100: Ana, Ben and Cara finished 20 review steps in November (120 minutes, the kind's first block)
    and one together on December 14; Dan finished one alone on December 15 (35 minutes), and one he began alone on
    November 30 that Ana, Ben and Cara finished on December 1. Lea reads December on December 16, then December and
    November once both are final, with and without the review filter: the running month numbers nothing, the kind's
    row is the same fixed block in both months, Dan's steps are withheld, and no number is 120 + 35 = 155 or differs
    by 35."""
    samples = [uuid.UUID(int=1000 + n) for n in range(20)]
    for n, (step, member) in enumerate(zip(samples, itertools.cycle((ANA, BEN, CARA)), strict=False)):
        await worked(payments, member, at(2, 8 + n // 4, (n % 4) * 10, month=11), 6, step=step)
    together, dans, spanning = uuid.UUID(int=2001), uuid.UUID(int=2002), uuid.UUID(int=2003)
    for member in (ANA, BEN, CARA):
        await worked(payments, member, at(14, 9), 30, step=together)
        await worked(payments, member, at(1, 9), 20, step=spanning)
    await worked(payments, DAN, at(15, 9), 35, step=dans)
    await worked(payments, DAN, at(30, 22, month=11), 40, step=spanning)
    writing = uuid.UUID(int=2004)  # another kind of work, which the review filter leaves out
    for member in (ANA, BEN, CARA):
        await worked(payments, member, at(14, 13), 25, step=writing)
    payments.execution.kinds = dict.fromkeys((*samples, together, dans, spanning), KIND) | {writing: "writing"}
    payments.execution.plans = [
        *(step_row(step, 5, at(2, 8 + n // 4, (n % 4) * 10 + 6, month=11)) for n, step in enumerate(samples)),
        step_row(spanning, 60, at(1, 10)),
        step_row(together, 20, at(14, 9, 30)),
        step_row(dans, 30, at(15, 9, 35)),
        step_row(writing, 20, at(14, 14), kind="writing"),
    ]
    ref = {step: f"step:{encode('stp', step)}" for step in (together, dans, spanning)}

    payments.clock.current = at(16, 10)
    running = await payments.accounting.estimates(
        AccountingEstimates(principal(LEA), project_id=payments.project, month="2026-12")
    )
    assert running.final_from == at(8, 0, month=1, year=2027)
    assert {(row.actual_minutes, row.ratio, row.suppressed) for row in running.rows} == {(None, None, NOT_FINAL)}

    payments.clock.current = at(8, 0, month=1, year=2027)
    december = await payments.accounting.estimates(
        AccountingEstimates(principal(LEA), project_id=payments.project, month="2026-12")
    )
    november = await payments.accounting.estimates(
        AccountingEstimates(principal(LEA), project_id=payments.project, month="2026-11")
    )
    filtered = await payments.accounting.estimates(
        AccountingEstimates(principal(LEA), project_id=payments.project, month="2026-12", kind_of_work=KIND)
    )

    shown = numbers(december.rows)
    assert shown[ref[together]] == 30.0
    assert [(r.ratio, r.suppressed) for r in december.rows if r.ref == ref[dans]] == [(None, SUPPRESSED)]
    # three people's December, Dan's November alone: a November time report could be subtracted from it
    assert [(r.ratio, r.suppressed) for r in december.rows if r.ref == ref[spanning]] == [(None, SUPPRESSED)]
    kind = f"kind_of_work:{KIND}"
    assert (shown[kind], numbers(november.rows)[kind]) == (120.0, 120.0)
    assert next(r for r in december.rows if r.ref == kind).ratio == 1.2
    assert shown[f"step:{encode('stp', writing)}"] == 25.0
    assert [(r.ref, r.actual_minutes, r.ratio) for r in filtered.rows] == [
        (r.ref, r.actual_minutes, r.ratio) for r in december.rows if r.kind_of_work == KIND
    ]
    assert f"step:{encode('stp', writing)}" not in numbers(filtered.rows)
    figures = [
        row.actual_minutes for row in (*december.rows, *november.rows) if row.actual_minutes and row.ratio is not None
    ]
    assert 155.0 not in figures
    assert all(round(abs(a - b), 2) != 35.0 for a, b in itertools.combinations(figures, 2))


async def test_a_readers_own_share_is_all_a_running_month_shows(payments: Harness) -> None:
    """AC-522, C-SN-07: before the month is final, each row shows the reader's own share, never another person's
    time."""
    step = uuid.UUID(int=2101)
    for member, minutes in ((ANA, 30), (BEN, 20), (CARA, 10)):
        await worked(payments, member, at(14, 9), minutes, step=step)
    await worked(payments, ANA, at(14, 11), 20, step=step)  # after its close: a later month's time, not this row's
    payments.execution.plans = [step_row(step, 20, at(14, 10))]
    payments.clock.current = at(20, 10)

    view = await payments.accounting.estimates(
        AccountingEstimates(principal(ANA), project_id=payments.project, month="2026-12")
    )

    assert [(row.actual_minutes, row.ratio, row.suppressed) for row in view.rows] == [(30.0, None, NOT_FINAL)]


# -- the time report and the export (AB-101) ---------------------------------------------------------------------


async def ab101(payments: Harness) -> None:
    """Ana, Ben and Cara work in Payments on December 14 (105 minutes); Ben alone 50 minutes on December 15."""
    for member, hour, minutes in ((ANA, 9, 45), (BEN, 10, 30), (CARA, 11, 30)):
        await worked(payments, member, at(14, hour), minutes)
    await worked(payments, BEN, at(15, 9), 50)


async def test_bens_fifty_minutes_are_never_a_time_reports_total_minus_its_days(payments: Harness) -> None:
    """AC-523, AB-101: on December 23, once the replay bound has passed after both days, Lea's December by day shows
    December 14's 105 minutes and withholds December 15 and the total, since the withheld day covers one person; by item
    and without groups the total stays withheld, so no figure minus another gives Ben's 50 minutes."""
    await ab101(payments)
    project = encode("prj", payments.project)
    payments.clock.current = at(23, 10)

    def read(group_by: str | None) -> AccountingTime:
        return AccountingTime(principal(LEA), "project", project, group_by=group_by, month="2026-12")

    by_day = await payments.accounting.time(read("day"))
    by_item = await payments.accounting.time(read("item"))
    total = await payments.accounting.time(read(None))

    assert [(g.key, g.figure.wall_minutes, g.figure.suppressed) for g in by_day.groups] == [
        ("2026-12-14", 105.0, None),
        ("2026-12-15", None, SUPPRESSED),
    ]
    assert {(v.total.wall_minutes, v.total.suppressed) for v in (by_day, by_item, total)} == {(None, SUPPRESSED)}
    assert [(g.figure.wall_minutes, g.figure.suppressed) for g in by_item.groups] == [(None, SUPPRESSED)]
    assert (by_day.month, by_day.end) == ("2026-12", at(23, 0))


async def test_two_reads_of_the_running_month_on_one_day_give_the_same_figures(payments: Harness) -> None:
    """AB-101: Lea reads December twice on December 22, before and after Ben works: both count through December 21."""
    for member, hour, minutes in ((ANA, 9, 45), (BEN, 10, 30), (CARA, 11, 30)):
        await worked(payments, member, at(14, hour), minutes)
    project = encode("prj", payments.project)
    read = AccountingTime(principal(LEA), "project", project, group_by="day", month="2026-12")
    payments.clock.current = at(22, 8)
    before = await payments.accounting.time(read)
    await worked(payments, BEN, at(22, 9), 50)
    payments.clock.current = at(22, 12)
    after = await payments.accounting.time(read)

    assert (before.total, before.groups, before.end) == (after.total, after.groups, after.end)
    assert (after.total.wall_minutes, after.end) == (105.0, at(22, 0))


async def test_two_reads_on_december_22_around_bens_work_count_through_december_21_and_never_give_his_time(
    payments: Harness,
) -> None:
    """AC-523: with Ben's lone 50 minutes of December 15 in, Lea reads December by day twice on December 22, before
    and after Ben works that day: both count through December 21 and give the same figures, December 15
    carries no number and the total counts December 14 alone, and no figure minus another gives Ben's 50 minutes."""
    await ab101(payments)
    project = encode("prj", payments.project)
    read = AccountingTime(principal(LEA), "project", project, group_by="day", month="2026-12")
    payments.clock.current = at(22, 8)
    before = await payments.accounting.time(read)
    await worked(payments, BEN, at(22, 9), 50)
    payments.clock.current = at(22, 12)
    after = await payments.accounting.time(read)

    assert (before.total, before.groups, before.end) == (after.total, after.groups, after.end)
    assert after.end == at(22, 0)
    assert [(g.key, g.figure.wall_minutes) for g in after.groups] == [("2026-12-14", 105.0), ("2026-12-15", None)]
    assert (after.total.wall_minutes, after.total.suppressed) == (105.0, None)  # final days only
    shown = [
        minutes
        for view in (before, after)
        for figure in (view.total, *(g.figure for g in view.groups))
        for minutes in (figure.wall_minutes, figure.agent_minutes)
        if minutes is not None
    ]
    assert all(round(abs(a - b), 2) != 50.0 for a, b in itertools.combinations(shown, 2))


async def test_the_export_withholds_what_its_total_would_show_by_difference(payments: Harness) -> None:
    """C-SN-08: the export's day rows withhold December 15, and its item row and its agent kind row, which would each
    be the withheld total, are withheld too, as the total is; December 14 keeps its number."""
    await ab101(payments)
    payments.clock.current = at(23, 10)

    view = await payments.accounting.export(
        AccountingExport(principal(LEA), "project", encode("prj", payments.project), month="2026-12")
    )

    assert [(row["group"], row["key"], row["wall_minutes"], row["suppressed"]) for row in view.rows] == [
        ("total", "2026-12", None, SUPPRESSED),
        ("day", "2026-12-14", 105.0, None),
        ("day", "2026-12-15", None, SUPPRESSED),
        ("item", payments.item, None, SUPPRESSED),
        ("agent_kind", "none", None, SUPPRESSED),
    ]


async def test_an_ended_months_total_minus_its_shown_days_is_never_one_persons_time(payments: Harness) -> None:
    """AB-101 once December has ended: the total is withheld because the withheld day covers Ben alone, and the one
    item group, which would add up to that total, is withheld with it; December 14 keeps its number."""
    await ab101(payments)
    project = encode("prj", payments.project)
    payments.clock.current = at(9, 10, month=1, year=2027)  # its last day is 7 days past its end

    def read(group_by: str) -> AccountingTime:
        return AccountingTime(principal(LEA), "project", project, group_by=group_by, month="2026-12")

    by_day, by_item = await payments.accounting.time(read("day")), await payments.accounting.time(read("item"))

    assert [(g.key, g.figure.wall_minutes) for g in by_day.groups] == [("2026-12-14", 105.0), ("2026-12-15", None)]
    assert {(v.total.wall_minutes, v.total.suppressed) for v in (by_day, by_item)} == {(None, SUPPRESSED)}
    assert [(g.figure.wall_minutes, g.figure.suppressed) for g in by_item.groups] == [(None, SUPPRESSED)]


async def test_a_groups_day_by_day_growth_in_the_running_month_is_withheld(payments: Harness) -> None:
    """A group of the running month read on two days differs by its time on the day between: the item whose December
    15 is Ben's alone is withheld, though its December covers three people, while the other group, whose every day
    covers at least 3 people, keeps its number. December 15, and the total, cover Ben's time alone on the item that
    day, so they are withheld too: December 15 minus the shown group would be his 50 minutes."""
    await ab101(payments)
    for member in (ANA, CARA, DAN):
        await harness_without_item(payments, member, at(15, 14), 10)
    payments.clock.current = at(23, 10)

    def read(group_by: str) -> AccountingTime:
        return AccountingTime(
            principal(LEA), "project", encode("prj", payments.project), group_by=group_by, month="2026-12"
        )

    view, by_day = await payments.accounting.time(read("item")), await payments.accounting.time(read("day"))

    assert [(g.key, g.figure.wall_minutes, g.figure.suppressed) for g in view.groups] == [
        (payments.item, None, SUPPRESSED),
        ("none", 10.0, None),
    ]
    assert [(g.key, g.figure.wall_minutes, g.figure.suppressed) for g in by_day.groups] == [
        ("2026-12-14", 105.0, None),
        ("2026-12-15", None, SUPPRESSED),
    ]
    assert (view.total.wall_minutes, view.total.suppressed) == (None, SUPPRESSED)


async def harness_without_item(harness: Harness, member: uuid.UUID, start: dt.datetime, minutes: int) -> None:
    """One interval of the member's own session in Payments on no work item."""
    await harness.intervals.add(
        ActiveInterval(
            uuid.uuid4(),
            ORG,
            uuid.uuid4(),
            AGENT,
            member,
            WorkContext(harness.project, None, None, None),
            start,
            start + dt.timedelta(minutes=minutes),
            start + dt.timedelta(minutes=minutes - 5),
        )
    )


async def on_item(harness: Harness, member: uuid.UUID, item: uuid.UUID, start: dt.datetime, minutes: int) -> None:
    """One interval of the member's own session on ``item`` in Payments."""
    await harness.intervals.add(
        ActiveInterval(
            uuid.uuid4(),
            ORG,
            uuid.uuid4(),
            AGENT,
            member,
            WorkContext(harness.project, item, None, None),
            start,
            start + dt.timedelta(minutes=minutes),
            start + dt.timedelta(minutes=minutes - 5),
        )
    )


def payments_item(harness: Harness, number: int) -> uuid.UUID:
    """Payments' task PAY-``number``."""
    created, _ = WorkItem.create(
        id=uuid.UUID(int=3000 + number),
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


async def test_xavis_minutes_are_never_a_shown_day_minus_a_shown_item(payments: Harness) -> None:
    """AB-102: Ana, Ben and Cara work an hour each on PAY-1 on November 2 and Xavi alone 47 minutes on PAY-3 that
    afternoon; Yara and Zoe each work alone on another item on November 3. Lea's November export answers days and
    items in one read, and her two time reports group the month by day and by item: November 2 (227 agent minutes
    over 4 people) carries no number while PAY-1 (180 over 3) does, so no shown figure minus another gives Xavi's
    47 minutes."""
    pay1, pay3, pay4, pay5 = (payments_item(payments, number) for number in (1, 3, 4, 5))
    for member in (ANA, BEN, CARA):
        await on_item(payments, member, pay1, at(2, 9, month=11), 60)
    await on_item(payments, XAVI, pay3, at(2, 14, month=11), 47)
    await on_item(payments, YARA, pay4, at(3, 9, month=11), 30)
    await on_item(payments, ZOE, pay5, at(3, 10, month=11), 20)
    payments.clock.current = at(10, 10)  # November is final
    project = encode("prj", payments.project)

    exported = await payments.accounting.export(AccountingExport(principal(LEA), "project", project, month="2026-11"))
    by = {
        group_by: await payments.accounting.time(
            AccountingTime(principal(LEA), "project", project, group_by=group_by, month="2026-11")
        )
        for group_by in ("day", "item")
    }

    rows = [(row["group"], row["key"], row["agent_minutes"], row["suppressed"]) for row in exported.rows]
    assert rows == [
        ("total", "2026-11", None, SUPPRESSED),
        ("day", "2026-11-02", None, SUPPRESSED),
        ("day", "2026-11-03", None, SUPPRESSED),
        ("item", "PAY-1", 180.0, None),
        ("item", "PAY-3", None, SUPPRESSED),
        ("item", "PAY-4", None, SUPPRESSED),
        ("item", "PAY-5", None, SUPPRESSED),
        ("agent_kind", "none", None, SUPPRESSED),
    ]
    read = [(group_by, g.key, g.figure.agent_minutes) for group_by, v in by.items() for g in v.groups]
    assert read == [(group, key, minutes) for group, key, minutes, _ in rows if group in by]
    assert {(v.total.agent_minutes, v.total.suppressed) for v in by.values()} == {(None, SUPPRESSED)}
    shown = [
        minutes
        for figure in (*(g.figure for v in by.values() for g in v.groups), *(v.total for v in by.values()))
        for minutes in (figure.wall_minutes, figure.agent_minutes)
        if minutes is not None
    ]
    shown += [
        value
        for row in exported.rows
        for value in (row["wall_minutes"], row["agent_minutes"])
        if isinstance(value, float)
    ]
    assert all(round(abs(a - b), 2) != 47.0 for a, b in itertools.combinations(shown, 2))


async def test_a_day_younger_than_the_replay_bound_shows_each_reader_only_their_own_time(payments: Harness) -> None:
    """D1019: an activity event replayed up to 7 days late could still add one person's time to a day already read,
    so six days after December 14 ends, Lea reads no number for it and Ana only her own 45 minutes; seven days after,
    Lea reads its 105."""
    for member, hour, minutes in ((ANA, 9, 45), (BEN, 10, 30), (CARA, 11, 30)):
        await worked(payments, member, at(14, hour), minutes)
    project = encode("prj", payments.project)

    def read(reader: uuid.UUID) -> AccountingTime:
        return AccountingTime(principal(reader), "project", project, group_by="day", month="2026-12")

    payments.clock.current = at(21, 0)
    lea, ana = await payments.accounting.time(read(LEA)), await payments.accounting.time(read(ANA))
    payments.clock.current = at(22, 0)
    settled = await payments.accounting.time(read(LEA))

    assert [(g.key, g.figure.wall_minutes, g.figure.suppressed) for g in lea.groups] == [
        ("2026-12-14", None, DAY_NOT_FINAL)
    ]
    assert [(g.key, g.figure.wall_minutes, g.figure.suppressed) for g in ana.groups] == [
        ("2026-12-14", 45.0, DAY_NOT_FINAL)
    ]
    assert lea.total.wall_minutes is None
    assert [(g.key, g.figure.wall_minutes, g.figure.suppressed) for g in settled.groups] == [
        ("2026-12-14", 105.0, None)
    ]
    assert settled.total.wall_minutes == 105.0


# -- the month partition -----------------------------------------------------------------------------------------


async def test_a_month_starts_and_ends_at_midnight_of_the_organizations_zone(payments: Harness) -> None:
    """D986: December in Madrid starts at 23:00 UTC on November 30, so time then counts in December."""
    from baton_server.ledger.domain.accounting import calendar_month, zone

    payments.members.zone = "Europe/Madrid"
    for member in (ANA, BEN, CARA):
        await worked(payments, member, at(30, 23, 10, month=11), 20)
    payments.clock.current = at(16, 10)

    view = await payments.accounting.time(
        AccountingTime(principal(LEA), "project", encode("prj", payments.project), month="2026-12")
    )

    assert (view.start, view.total.wall_minutes) == (at(30, 23, month=11), 20.0)
    month = calendar_month("2026-03", zone("Europe/Madrid"), at(16, 10))
    assert (month.start, month.end) == (at(28, 23, month=2), at(31, 22, month=3))


@pytest.mark.parametrize(
    ("change", "pointer"),
    [
        ({"month": "2026-13"}, "/month"),
        ({"month": "2027-01"}, "/month"),
        ({"month": None}, "/month"),
        ({"group_by": "week"}, "/group_by"),
    ],
)
async def test_a_read_takes_one_started_month_and_no_weeks(
    payments: Harness, change: dict[str, str | None], pointer: str
) -> None:
    """D986: a month that has not started, a malformed one or none, and weeks, which do not nest in months, are 422."""
    payments.clock.current = at(16, 10)
    fields: dict[str, str | None] = {"month": "2026-12", "group_by": "day", **change}
    query = AccountingTime(
        principal(LEA), "project", encode("prj", payments.project), group_by=fields["group_by"], month=fields["month"]
    )

    with pytest.raises(ValidationFailed) as refused:
        await payments.accounting.time(query)

    assert [error["pointer"] for error in refused.value.extensions["errors"]] == [pointer]


# -- the replay bound --------------------------------------------------------------------------------------------


async def test_an_activity_event_older_than_the_seven_day_replay_bound_counts_no_time(payments: Harness) -> None:
    """OQ-172: a final month never changes, so an event more than 7 days old adds no interval; one at the bound does."""
    payments.clock.current = at(16, 10)
    for age in (dt.timedelta(days=7, seconds=1), dt.timedelta(days=7)):
        await payments.api.record_activity(
            ORG,
            session_id=ANAS_SESSION,
            agent_id=AGENT,
            member_id=ANA,
            context=WorkContext(payments.project, ITEM_ID),
            at=payments.clock.current - age,
        )

    assert [interval.start for interval in payments.intervals.rows.values()] == [at(9, 10)]


# -- retention ---------------------------------------------------------------------------------------------------

PAST_RETENTION = "past retention"


async def beside_xavi(harness: Harness) -> None:
    """Ana, Ben and Cara work an hour each from 09:00 on November 2, 2026, and Xavi 47 minutes at 14:00; Ana, Ben and
    Cara work an hour each from 09:00 on December 2."""
    for member in (ANA, BEN, CARA):
        await worked(harness, member, at(2, 9, month=11), 60)
        await worked(harness, member, at(2, 9), 60)
    await worked(harness, XAVI, at(2, 14, month=11), 47)


async def month_read(harness: Harness, read: str, month: str) -> object:
    """Lea's read of Payments for ``month``: a time report's month and agent minutes, an estimates report's month and
    when it is final, or an export's day rows."""
    project = encode("prj", harness.project)
    if read == "time":
        view = await harness.accounting.time(AccountingTime(principal(LEA), "project", project, month=month))
        return view.month, view.total.agent_minutes
    if read == "estimates":
        report = await harness.accounting.estimates(AccountingEstimates(principal(LEA), harness.project, month=month))
        return report.month, report.final_from
    exported = await harness.accounting.export(AccountingExport(principal(LEA), "project", project, month=month))
    return [(row["key"], row["agent_minutes"]) for row in exported.rows if row["group"] == "day"]


def refusals(refused: pytest.ExceptionInfo[ValidationFailed]) -> list[tuple[str, str]]:
    return [(error["pointer"], error["message"]) for error in refused.value.extensions["errors"]]


@pytest.mark.parametrize("read", ["time", "estimates", "export"])
async def test_a_month_retention_is_removing_answers_422_and_the_month_after_its_cutoff_answers(
    payments: Harness, read: str
) -> None:
    """Retention removes a month's activity one ended session at a time once the organization's cutoff, now less its
    13 months, passes the month's start: on December 25, 2027, Lea's November 2026 would show 227 agent minutes over 4
    people one day and 180 over 3 the next, once Xavi's session goes. Each read of it answers 422 at /month, "past
    retention"; December 2026, which starts after the cutoff (November 25, 2026, 10:00), still answers."""
    await beside_xavi(payments)
    payments.clock.current = at(25, 10, year=2027)

    with pytest.raises(ValidationFailed) as refused:
        await month_read(payments, read, "2026-11")
    december = await month_read(payments, read, "2026-12")

    assert refusals(refused) == [("/month", PAST_RETENTION)]
    assert (
        december
        == {
            "time": ("2026-12", 180.0),
            "estimates": ("2026-12", at(8, 0, month=1, year=2027)),
            "export": [("2026-12-02", 180.0)],
        }[read]
    )


async def test_under_a_legal_hold_a_month_past_the_retention_cutoff_answers(payments: Harness) -> None:
    """A legal hold stops removal, so no session of November 2026 goes while it holds and two reads cannot differ: on
    December 25, 2027, Lea reads its 227 agent minutes over 4 people."""
    await beside_xavi(payments)
    payments.clock.current = at(25, 10, year=2027)
    payments.members.legal_hold = True

    assert await month_read(payments, "time", "2026-11") == ("2026-11", 227.0)


async def test_a_month_is_past_retention_once_the_cutoff_is_less_than_an_intervals_tail_before_it(
    payments: Harness,
) -> None:
    """An interval runs 5 minutes past its last event: one whose last event is at 23:58 on November 30, 2026 holds 3
    minutes of December, and retention removes it whole once the cutoff passes 23:58. Thirteen months before 23:55 on
    December 31, 2027 is 23:55 on November 30, 2026 (the day clamped to November's 30), and December 2026 still
    answers; a minute later the cutoff is 4 minutes before December, and it answers 422 at /month."""
    await beside_xavi(payments)
    payments.clock.current = dt.datetime(2027, 12, 31, 23, 55, tzinfo=dt.UTC)
    answered = await month_read(payments, "time", "2026-12")
    payments.clock.current += dt.timedelta(minutes=1)

    with pytest.raises(ValidationFailed) as refused:
        await month_read(payments, "time", "2026-12")

    assert answered == ("2026-12", 180.0)
    assert refusals(refused) == [("/month", PAST_RETENTION)]


@pytest.mark.parametrize(
    ("cutoff", "start"),
    [
        (at(25, 10, month=11), at(30, 23, month=11)),  # Madrid's December, 23:00 UTC on November 30
        (at(30, 22, 55, month=11), at(30, 23, month=11)),  # the tail ends as December starts
        (at(30, 22, 56, month=11), at(31, 23)),  # the tail runs into December: January
        (None, None),  # no cutoff: a legal hold before retention ever ran
    ],
)
def test_a_read_over_all_time_starts_at_the_first_month_retention_has_not_begun_removing(
    cutoff: dt.datetime | None, start: dt.datetime | None
) -> None:
    """A month is past retention when it starts before the cutoff or less than an interval's 5-minute tail after it,
    in the organization's calendar; a read over all time starts at the first month that is not."""
    from baton_server.ledger.domain.accounting import retained_from, zone

    assert retained_from(cutoff, zone("Europe/Madrid")) == start


# -- an item's spent time ----------------------------------------------------------------------------------------

TOGETHER, ALONE = uuid.UUID(int=3001), uuid.UUID(int=3002)


async def beside_xavis_lone_day(harness: Harness, month: int = 11) -> None:
    """Ana, Ben and Cara work an hour at once from 09:00 on the 2nd of ``month``, 2026, on one step of the item in
    Payments, and Xavi 47 minutes alone on another of its steps at 14:00 on the 3rd, both backend."""
    harness.execution.kinds |= {TOGETHER: "backend", ALONE: "backend"}
    for member in (ANA, BEN, CARA):
        await worked(harness, member, at(2, 9, month=month), 60, step=TOGETHER)
    await worked(harness, XAVI, at(3, 14, month=month), 47, step=ALONE)


async def spent(harness: Harness, reader: uuid.UUID, now: dt.datetime) -> int | None:
    """The item's spent minutes as ``reader`` reads them at ``now``."""
    harness.clock.current = now
    return (await harness.api.spent_minutes(principal(reader), [ITEM_ID]))[ITEM_ID]


async def test_an_items_spent_time_never_moves_by_a_lone_persons_cell(payments: Harness) -> None:
    """ADR 0058: Ana, Ben and Cara's hour together on November 2 is a cell of 3 people, and Xavi's 47 minutes alone on
    November 3 a cell of one other person, which the time report withholds. Lea reads the item on November 10, when
    November 2 is final and November 3 is not yet, and on November 12, when both are: 60 minutes both times, so two
    reads never differ by Xavi's minutes. A running total numbered once 3 people had worked the item read 107."""
    await beside_xavis_lone_day(payments)

    assert [await spent(payments, LEA, at(day, 12, month=11)) for day in (10, 12)] == [60, 60]


async def test_an_items_spent_time_counts_others_time_only_once_their_day_is_final(payments: Harness) -> None:
    """A replayed event can add to a day until 7 days after it ends (D1019), so others' time on the item counts only
    after that. On November 9 Lea, who did not work the item, reads null and Ben his own hour; on November 10, once
    November 2 is final, both read its hour."""
    await beside_xavis_lone_day(payments)
    before = [await spent(payments, reader, at(9, 12, month=11)) for reader in (LEA, BEN)]
    after = [await spent(payments, reader, at(10, 12, month=11)) for reader in (LEA, BEN)]

    assert (before, after) == ([None, 60], [60, 60])


async def test_an_items_spent_time_counts_the_readers_own_time_at_once(payments: Harness) -> None:
    """ADR 0058: the reader's own time counts in every cell, on a day that is not final and in a cell that may not be
    shown. Lea works 20 minutes on the item at 15:00 on November 3, beside Xavi's 47 there: she reads 20 on November
    4, when only her own time counts, and 80 on November 12, the hour of November 2 and her 20 but never Xavi's
    minutes; Ben reads 60."""
    await beside_xavis_lone_day(payments)
    await worked(payments, LEA, at(3, 15, month=11), 20, step=ALONE)

    reads = (
        await spent(payments, LEA, at(4, 12, month=11)),
        await spent(payments, LEA, at(12, 12, month=11)),
        await spent(payments, BEN, at(12, 12, month=11)),
    )

    assert reads == (20, 80, 60)


async def test_a_month_retention_passes_drops_only_whole_cells_of_an_items_spent_time(payments: Harness) -> None:
    """D1078: an item's spent time counts from the first month the accounting reads answer. With 2 months kept, Lea
    reads the item on November 30, October and November counted: 120 minutes, Ana, Ben and Cara's two hours and never
    Xavi's lone days. On December 2 retention has passed October's start and she reads 60: the value drops by
    October's whole cell, never by Xavi's 47 minutes."""
    await beside_xavis_lone_day(payments, month=10)
    await beside_xavis_lone_day(payments, month=11)
    payments.members.retention = 2

    reads = (await spent(payments, LEA, at(30, 12, month=11)), await spent(payments, LEA, at(2, 12)))

    assert reads == (120, 60)
