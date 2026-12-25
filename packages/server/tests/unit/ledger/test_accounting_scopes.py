"""Reads narrower than a cell (ADR 0058, C-SN-08): a team, a step, a run, an activity, an agent, a session or another
member covers part of a cell (a day, item, project and kind of work). Such a read numbers a cell's part only when the
part is the reader's own, or may be shown with the rest of its cell holding no one's time but the reader's, so no
shown number of one read less a shown number of another read of the month gives the time of fewer than 3 people.
Each test is an abuse case's probe on the ledger's in-memory ports."""

from __future__ import annotations

import datetime as dt
import itertools
import uuid

import pytest

from baton_protocol.ids import encode
from baton_server.ledger.application.commands import AccountingEstimates, AccountingExport, AccountingTime
from baton_server.ledger.application.ports import Planned
from baton_server.ledger.domain.accounting import ActiveInterval, Figure, WorkContext
from baton_server.ledger.domain.refs import NodeRef, NodeType
from baton_server.shared.kernel.principal import ProjectRole
from baton_server.work.domain.items import Actor, WorkItem
from packages.server.tests.unit.ledger.test_ledger_services import (
    AGENT,
    ANA,
    BEN,
    CARA,
    LEA,
    ORG,
    TEAM,
    Harness,
    principal,
)

XAVI = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000f1f1")
OTHERS = tuple(uuid.UUID(f"0193e2a4-5b1c-7d2e-8f00-0000000001{n:02d}") for n in (1, 2, 3))
S1, S2, S3 = uuid.UUID(int=5001), uuid.UUID(int=5002), uuid.UUID(int=5003)
RUN = uuid.UUID(int=5101)
ACTIVITY = uuid.UUID(int=5201)
TEAM_A, TEAM_B = uuid.UUID(int=5301), uuid.UUID(int=5302)
SUPPRESSED = "fewer than 3 people"
GROUPINGS = ("day", "item", "project", "kind_of_work", "agent_kind")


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


async def beside_xavi(harness: Harness, *, xavi: int = 47, day: int = 2) -> uuid.UUID:
    """Ana, Ben and Cara work 60 minutes each on step s1 of PAY-1 from 09:00 on November ``day``, in the activity of
    their sessions; Xavi works ``xavi`` minutes on step s2 of PAY-1 at 14:00, the same kind of work and day."""
    pay1 = pay(harness, 1)
    for member in (ANA, BEN, CARA):
        await stretch(harness, member, at(day, 9), 60, item=pay1, step=S1, activity=ACTIVITY)
    await stretch(harness, XAVI, at(day, 14), xavi, item=pay1, step=S2)
    harness.clock.current = at(10, 10, month=12)  # November is final
    return pay1


async def read(harness: Harness, reader: uuid.UUID, scope: str, scope_id: str) -> dict[tuple[str, str], Figure]:
    """Every figure a November read of the scope shows: its total and its groups under every grouping."""
    found: dict[tuple[str, str], Figure] = {}
    for by in GROUPINGS:
        view = await harness.accounting.time(
            AccountingTime(principal(reader), scope, scope_id, group_by=by, month="2026-11")
        )
        found["total", ""] = view.total
        found.update(((by, group.key), group.figure) for group in view.groups)
    return found


def minutes(*reads: dict[tuple[str, str], Figure]) -> list[float]:
    """Every number the reads show, wall and agent."""
    return [
        value
        for found in reads
        for shown in found.values()
        for value in (shown.wall_minutes, shown.agent_minutes)
        if value is not None
    ]


def never_gives(difference: float, *reads: dict[tuple[str, str], Figure]) -> bool:
    return all(round(abs(a - b), 2) != difference for a, b in itertools.combinations(minutes(*reads), 2))


def withheld_for_lea(found: dict[tuple[str, str], Figure]) -> bool:
    return {(f.wall_minutes, f.agent_minutes, f.suppressed) for f in found.values()} == {(None, None, SUPPRESSED)}


def project(harness: Harness) -> str:
    return encode("prj", harness.project)


async def test_a_team_read_beside_its_project_read_never_gives_xavis_minutes(payments: Harness) -> None:
    """AB-103: Lea reads her team (Ana, Ben, Cara and Lea) and the project. The project's November 2 cell is
    whole (227 agent minutes over 4 people); the team holds part of it, and Xavi's 47 minutes are its rest, so the
    team's total and its day, item, project, kind of work and agent kind groups carry no number. With Xavi at 53
    minutes the team's figures are the same."""
    payments.members.teams[TEAM] = [ANA, BEN, CARA, LEA]
    await beside_xavi(payments)

    whole = await read(payments, LEA, "project", project(payments))
    team = await read(payments, LEA, "team", encode("team", TEAM))

    assert (whole["total", ""].agent_minutes, whole["total", ""].contributors) == (227.0, 4)
    assert set(team) == {
        ("total", ""),
        ("day", "2026-11-02"),
        ("item", "PAY-1"),
        ("project", "acme/payments"),
        ("kind_of_work", "backend"),
        ("agent_kind", "none"),
    }
    assert withheld_for_lea(team)
    assert never_gives(47.0, whole, team)

    later = Harness()
    await later.setup()
    later.members.teams[TEAM] = [ANA, BEN, CARA, LEA]
    await beside_xavi(later, xavi=53)
    assert await read(later, LEA, "team", encode("team", TEAM)) == team


@pytest.mark.parametrize(
    ("scope", "scope_id"),
    [("step", encode("stp", S1)), ("run", encode("run", RUN)), ("activity", encode("act", ACTIVITY))],
)
async def test_a_step_run_or_activity_read_beside_its_project_read_never_gives_xavis_minutes(
    payments: Harness, scope: str, scope_id: str
) -> None:
    """AB-103: step s1, a run of it and the activity of Ana, Ben and Cara's sessions each hold their 180 agent minutes
    of the November 2 cell, whose rest is Xavi's 47 on step s2: each is withheld beside the project's 227."""
    payments.execution.runs[RUN] = frozenset({S1})
    await beside_xavi(payments)

    whole = await read(payments, LEA, "project", project(payments))
    narrowed = await read(payments, LEA, scope, scope_id)

    assert whole["total", ""].agent_minutes == 227.0
    assert withheld_for_lea(narrowed)
    assert never_gives(47.0, whole, narrowed)


async def test_team_a_less_team_b_never_gives_xavis_minutes(payments: Harness) -> None:
    """AB-103 with teams that share people: O1, O2 and O3 work 60 minutes each on step s3 of PAY-1 that day too, so
    team A (Ana, Ben, Cara and Xavi) and team B (Ana, Ben and Cara) each hold at least 3 people of a cell of 7. Each
    team's rest holds others' time, so both withhold the cell, and no pair of A, B and the project gives Xavi's 47."""
    pay1 = await beside_xavi(payments)
    for member in OTHERS:
        await stretch(payments, member, at(2, 11), 60, item=pay1, step=S3)
    payments.members.teams[TEAM_A] = [ANA, BEN, CARA, XAVI]
    payments.members.teams[TEAM_B] = [ANA, BEN, CARA]

    whole = await read(payments, LEA, "project", project(payments))
    team_a = await read(payments, LEA, "team", encode("team", TEAM_A))
    team_b = await read(payments, LEA, "team", encode("team", TEAM_B))

    assert (whole["total", ""].agent_minutes, whole["total", ""].contributors) == (407.0, 7)
    assert withheld_for_lea(team_a)
    assert withheld_for_lea(team_b)
    assert never_gives(47.0, whole, team_a, team_b)


async def test_a_run_less_one_of_its_steps_never_gives_xavis_minutes(payments: Harness) -> None:
    """AB-103 with nested scopes: beside O1, O2 and O3 on step s3, a run of steps s1 and s2 holds Ana, Ben, Cara and
    Xavi, and step s1 Ana, Ben and Cara; both withhold the cell, so the run less the step is never Xavi's 47."""
    pay1 = await beside_xavi(payments)
    for member in OTHERS:
        await stretch(payments, member, at(2, 11), 60, item=pay1, step=S3)
    payments.execution.runs[RUN] = frozenset({S1, S2})

    whole = await read(payments, LEA, "project", project(payments))
    run = await read(payments, LEA, "run", encode("run", RUN))
    step = await read(payments, LEA, "step", encode("stp", S1))

    assert whole["total", ""].agent_minutes == 407.0
    assert withheld_for_lea(run)
    assert withheld_for_lea(step)
    assert never_gives(47.0, whole, run, step)


async def test_a_team_read_before_and_after_xavi_joins_never_gives_his_minutes(payments: Harness) -> None:
    """AB-103 across a change of membership: without Xavi the team withholds the November 2 cell; with him it is the
    whole cell and shows the project's 227 agent minutes, so the two reads never differ by his 47."""
    await beside_xavi(payments)
    team = encode("team", TEAM)
    payments.members.teams[TEAM] = [ANA, BEN, CARA, LEA]
    before = await read(payments, LEA, "team", team)
    payments.members.teams[TEAM] = [ANA, BEN, CARA, LEA, XAVI]
    after = await read(payments, LEA, "team", team)
    whole = await read(payments, LEA, "project", project(payments))

    assert withheld_for_lea(before)
    assert after == whole
    assert (after["total", ""].wall_minutes, after["total", ""].agent_minutes) == (107.0, 227.0)
    assert never_gives(47.0, before, after, whole)


async def alone_then_beside_xavi(harness: Harness) -> None:
    """Ana, Ben and Cara alone on PAY-1 on November 2, and with Xavi beside them on November 3."""
    pay1 = pay(harness, 1)
    for member in (ANA, BEN, CARA):
        await stretch(harness, member, at(2, 9), 60, item=pay1, step=S1)
        await stretch(harness, member, at(3, 9), 60, item=pay1, step=S1)
    await stretch(harness, XAVI, at(3, 14), 47, item=pay1, step=S2)
    harness.members.teams[TEAM] = [ANA, BEN, CARA, LEA]
    harness.clock.current = at(10, 10, month=12)


async def test_a_team_that_worked_its_items_alone_keeps_its_numbers(payments: Harness) -> None:
    """A team whose November 2 cell is all its own shows that day's numbers, the project's own; its November 3, where
    Xavi worked beside it, its PAY-1 group and its total, which cover that day, are withheld."""
    await alone_then_beside_xavi(payments)

    whole = await read(payments, LEA, "project", project(payments))
    team = await read(payments, LEA, "team", encode("team", TEAM))

    second = team["day", "2026-11-02"]
    assert (second.wall_minutes, second.agent_minutes, second.contributors, second.suppressed) == (60.0, 180.0, 3, None)
    assert second == whole["day", "2026-11-02"]
    for key in (("day", "2026-11-03"), ("item", "PAY-1"), ("total", "")):
        assert (team[key].agent_minutes, team[key].suppressed) == (None, SUPPRESSED), key


async def test_a_team_export_decides_as_the_team_read(payments: Harness) -> None:
    """C-SN-08: the team's export of November answers its total, days, items and agent kinds with the team read's
    figures and reasons."""
    await alone_then_beside_xavi(payments)

    team = await read(payments, LEA, "team", encode("team", TEAM))
    exported = await payments.accounting.export(
        AccountingExport(principal(LEA), "team", encode("team", TEAM), month="2026-11")
    )

    rows = [
        (row["group"], row["key"], row["wall_minutes"], row["agent_minutes"], row["suppressed"])
        for row in exported.rows
    ]
    assert rows == [
        ("total", "2026-11", None, None, SUPPRESSED),
        ("day", "2026-11-02", 60.0, 180.0, None),
        ("day", "2026-11-03", None, None, SUPPRESSED),
        ("item", "PAY-1", None, None, SUPPRESSED),
        ("agent_kind", "none", None, None, SUPPRESSED),
    ]
    read_keys = (("total", ""), ("day", "2026-11-02"), ("day", "2026-11-03"), ("item", "PAY-1"), ("agent_kind", "none"))
    assert [row[2:] for row in rows] == [
        (team[key].wall_minutes, team[key].agent_minutes, team[key].suppressed) for key in read_keys
    ]


async def test_lea_beside_xavi_in_her_teams_cell_sees_her_own_share_with_the_reason(payments: Harness) -> None:
    """Lea, in the team, works 30 minutes on step s1 of PAY-1 that day too: her team's groups are withheld for Xavi's
    time beside them and show her own 30 minutes with the reason."""
    pay1 = await beside_xavi(payments)
    await stretch(payments, LEA, at(2, 11), 30, item=pay1, step=S1)
    payments.members.teams[TEAM] = [ANA, BEN, CARA, LEA]

    team = await read(payments, LEA, "team", encode("team", TEAM))

    assert {(f.wall_minutes, f.agent_minutes, f.contributors, f.suppressed) for f in team.values()} == {
        (30.0, 30.0, 1, SUPPRESSED)
    }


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


# -- estimates rows (AB-104) -------------------------------------------------------------------------------------


def step_row(harness: Harness, step: uuid.UUID, estimate: int, closed: dt.datetime) -> Planned:
    return Planned(
        NodeRef.of(NodeType.STEP, step),
        estimate,
        "backend",
        frozenset({step}),
        closed_at=closed,
        project_id=harness.project,
    )


async def estimates(harness: Harness) -> dict[str, tuple[float | None, float | None, str | None]]:
    """Lea's November estimates report of Payments: each row's actual minutes, ratio and reason, by ref."""
    view = await harness.accounting.estimates(
        AccountingEstimates(principal(LEA), project_id=harness.project, month="2026-11")
    )
    return {row.ref: (row.actual_minutes, row.ratio, row.suppressed) for row in view.rows}


def never_differ_by(
    difference: float,
    rows: dict[str, tuple[float | None, float | None, str | None]],
    *reads: dict[tuple[str, str], Figure],
) -> bool:
    """No numbered row less a shown number of a time read, or less another numbered row, is ``difference``."""
    numbered = [actual for actual, _, why in rows.values() if actual is not None and why is None]
    shown = [
        value
        for found in reads
        for figure in found.values()
        if figure.suppressed is None
        for value in (figure.wall_minutes,)
        if value is not None
    ]
    pairs = [*itertools.product(numbered, shown), *itertools.combinations(numbered, 2)]
    return all(round(abs(a - b), 2) != difference for a, b in pairs)


STEP_S1 = f"step:{encode('stp', S1)}"


async def test_a_step_row_beside_xavis_lone_afternoon_never_gives_his_minutes(payments: Harness) -> None:
    """AB-104: Ana, Ben and Cara work an hour each on step s1 of PAY-1 from 09:00 on November 2 and s1 closes at
    10:00; Xavi works 47 minutes alone on step s2 of PAY-1, of the same kind of work, at 14:00. The time report's
    PAY-1 group is the whole cell, 107 wall minutes; s1's row is part of it beside Xavi's time, so it is withheld."""
    await beside_xavi(payments)
    payments.execution.plans = [step_row(payments, S1, 60, at(2, 10))]

    rows = await estimates(payments)
    report = await read(payments, LEA, "project", project(payments))

    assert rows[STEP_S1] == (None, None, SUPPRESSED)
    assert report["item", "PAY-1"].wall_minutes == 107.0
    assert never_differ_by(47.0, rows, report)


async def test_a_step_row_whose_step_went_on_after_its_close_is_withheld(payments: Harness) -> None:
    """AB-104: s1 closes at 10:00 and Ana works 20 minutes more on it at 11:00 that day. The time report's cell holds
    those 20 minutes and the row, which counts s1's time up to its close, does not, so the row is withheld."""
    pay1 = pay(payments, 1)
    for member in (ANA, BEN, CARA):
        await stretch(payments, member, at(2, 9), 60, item=pay1, step=S1)
    await stretch(payments, ANA, at(2, 11), 20, item=pay1, step=S1)
    payments.execution.plans = [step_row(payments, S1, 60, at(2, 10))]
    payments.clock.current = at(10, 10, month=12)

    rows = await estimates(payments)
    report = await read(payments, LEA, "project", project(payments))

    assert rows[STEP_S1] == (None, None, SUPPRESSED)
    assert report["day", "2026-11-02"].wall_minutes == 80.0
    assert never_differ_by(20.0, rows, report)


async def test_a_step_row_alone_in_its_cells_keeps_its_number(payments: Harness) -> None:
    """AC-507's case beside the cell rule: Ana, Ben and Cara alone on s1, closed at 10:00 with an estimate of 60. The
    row is the whole cell and shows 60 wall minutes and ratio 1.0, the time report's November 2 group's 60."""
    pay1 = pay(payments, 1)
    for member in (ANA, BEN, CARA):
        await stretch(payments, member, at(2, 9), 60, item=pay1, step=S1)
    payments.execution.plans = [step_row(payments, S1, 60, at(2, 10))]
    payments.clock.current = at(10, 10, month=12)

    rows = await estimates(payments)
    report = await read(payments, LEA, "project", project(payments))

    assert rows[STEP_S1] == (60.0, 1.0, None)
    assert report["day", "2026-11-02"].wall_minutes == 60.0


async def test_a_run_that_is_all_its_cells_work_keeps_its_number(payments: Harness) -> None:
    """A run of s1 and s2, ended at 15:00, holds Ana, Ben and Cara's hour and Xavi's 47 minutes: all the time of its
    cell, so it shows the PAY-1 group's 107 wall minutes, while s1's row inside it, beside Xavi's time, is withheld."""
    await beside_xavi(payments)
    run = Planned(
        NodeRef.of(NodeType.RUN, RUN),
        120,
        "backend",
        frozenset({S1, S2}),
        closed_at=at(2, 15),
        project_id=payments.project,
    )
    payments.execution.plans = [step_row(payments, S1, 60, at(2, 10)), run]

    rows = await estimates(payments)
    report = await read(payments, LEA, "project", project(payments))

    assert rows[STEP_S1] == (None, None, SUPPRESSED)
    assert rows[f"run:{encode('run', RUN)}"][0] == 107.0 == report["item", "PAY-1"].wall_minutes
    assert never_differ_by(47.0, rows, report)


async def test_a_row_whose_time_spans_months_is_decided_in_each_months_cells(payments: Harness) -> None:
    """s1 was also worked on October 31 by Ana, Ben and Cara, with Xavi beside them on s2 that day; its November
    cell is all its own, but its October part is not the whole cell, so the row is withheld."""
    pay1 = pay(payments, 1)
    for member in (ANA, BEN, CARA):
        await stretch(payments, member, at(31, 9, month=10), 30, item=pay1, step=S1)
        await stretch(payments, member, at(2, 9), 60, item=pay1, step=S1)
    await stretch(payments, XAVI, at(31, 14, month=10), 47, item=pay1, step=S2)
    payments.execution.plans = [step_row(payments, S1, 90, at(2, 10))]
    payments.clock.current = at(10, 10, month=12)

    rows = await estimates(payments)

    assert rows[STEP_S1] == (None, None, SUPPRESSED)
