"""The estimates of a month the accounting reads answer, when its rows reach back before the first month they answer:
retention removes that older time one ended session at a time, so a row whose run started before that month (a step,
a run, an item or a kind's block) is withheld, "past retention", with no share of the reader's, and every other row's
time counts from that month, so two reads of a final month never differ by time retention removed in between.

Each test reads the ledger's in-memory ports on December 20, 2026 with 2 months kept: the cutoff is October 20, and
the reads answer from November 1."""

from __future__ import annotations

import datetime as dt
import uuid

from baton_protocol.ids import encode
from baton_server.ledger.application.commands import AccountingEstimates
from baton_server.ledger.application.ports import Planned
from baton_server.ledger.application.views import EstimatesView
from baton_server.ledger.domain.accounting import ActiveInterval, WorkContext
from baton_server.ledger.domain.refs import NodeRef, NodeType
from packages.server.tests.unit.ledger.test_accounting_months import DAN, KIND, at, payments, worked
from packages.server.tests.unit.ledger.test_ledger_services import (
    AGENT,
    ANA,
    BEN,
    CARA,
    ITEM_ID,
    ORG,
    Harness,
    principal,
)

__all__ = ["payments"]  # the ledger's in-memory ports

PAST = "past retention"
FIRST = at(1, 0, month=11)
"""The first moment the reads answer: November 1, 2026."""
NOW = at(20, 12)


def planned(
    kind: NodeType,
    id_: uuid.UUID,
    steps: frozenset[uuid.UUID],
    harness: Harness,
    started: dt.datetime,
    closed: dt.datetime,
    *,
    estimate: int = 30,
    item: uuid.UUID | None = None,
) -> Planned:
    """A step or run of review work in Payments, its run started at ``started``."""
    return Planned(
        NodeRef.of(kind, id_),
        estimate,
        KIND if kind is NodeType.STEP else None,
        steps,
        item,
        closed_at=closed,
        project_id=harness.project,
        run_started_at=started,
    )


async def read(harness: Harness, month: str = "2026-11") -> EstimatesView:
    """Ana's read of ``month`` on December 20, 2026, with 2 months kept."""
    harness.members.retention = 2
    harness.clock.current = NOW
    return await harness.accounting.estimates(
        AccountingEstimates(principal(ANA), project_id=harness.project, month=month)
    )


def shown(view: EstimatesView) -> list[tuple[str, float | None, str | None]]:
    return [(row.ref, row.actual_minutes, row.suppressed) for row in view.rows]


async def test_a_step_whose_run_started_before_the_first_month_read_is_withheld_without_the_readers_share(
    payments: Harness,
) -> None:
    """Ana worked 20 minutes on a review step on October 30, the day its run started, and 30 more on November 5, when
    she closed it; a step of a run started on November 1 at midnight took her 30 minutes that day. She reads November:
    the first step withheld, "past retention", with no minutes of hers, since retention is removing October; the
    second at its 30 minutes. Counted from 2000, the first would read 50 minutes, and 30 once October's session went."""
    old, new = uuid.UUID(int=4101), uuid.UUID(int=4102)
    await worked(payments, ANA, at(30, 9, month=10), 20, step=old)
    await worked(payments, ANA, at(5, 9, month=11), 30, step=old)
    await worked(payments, ANA, at(5, 10, month=11), 30, step=new)
    payments.execution.plans = [
        planned(NodeType.STEP, old, frozenset({old}), payments, at(30, 8, month=10), at(5, 9, 30, month=11)),
        planned(NodeType.STEP, new, frozenset({new}), payments, FIRST, at(5, 10, 30, month=11)),
    ]

    assert shown(await read(payments)) == [
        (f"step:{encode('stp', old)}", None, PAST),
        (f"step:{encode('stp', new)}", 30.0, None),
    ]


async def test_a_run_and_its_item_are_withheld_when_one_of_the_items_runs_started_before_the_first_month_read(
    payments: Harness,
) -> None:
    """The item's two runs each closed one step of Ana's in November, 30 minutes each: one run started on October 31,
    the other on November 2. Ana reads November: the first run withheld, "past retention", the second at its 30
    minutes, and the item, whose time holds both runs', withheld too."""
    first, second = uuid.UUID(int=4201), uuid.UUID(int=4202)
    one, two = uuid.UUID(int=4211), uuid.UUID(int=4212)
    await worked(payments, ANA, at(3, 9, month=11), 30, step=one)
    await worked(payments, ANA, at(4, 9, month=11), 30, step=two)
    payments.execution.plans = [
        planned(
            NodeType.RUN, first, frozenset({one}), payments, at(31, 8, month=10), at(3, 10, month=11), item=ITEM_ID
        ),
        planned(
            NodeType.RUN, second, frozenset({two}), payments, at(2, 8, month=11), at(4, 10, month=11), item=ITEM_ID
        ),
    ]

    assert shown(await read(payments)) == [
        (f"run:{encode('run', first)}", None, PAST),
        (f"run:{encode('run', second)}", 30.0, None),
        (f"item:{payments.item}", None, PAST),
    ]


async def kinds_block(harness: Harness, first_started: dt.datetime) -> None:
    """Review's first block of 20 samples: Ana, Ben, Cara and Dan's steps closed on November 2, 6 minutes each and 5
    each, every run started that day but the first one's, started at ``first_started``."""
    samples = [uuid.UUID(int=4300 + n) for n in range(20)]
    members = (ANA, BEN, CARA, DAN)
    for n, step in enumerate(samples):
        await worked(harness, members[n % 4], at(2, 8 + n // 4, (n % 4) * 10, month=11), 6, step=step)
    harness.execution.kinds = dict.fromkeys(samples, KIND)
    harness.execution.plans = [
        planned(
            NodeType.STEP,
            step,
            frozenset({step}),
            harness,
            first_started if n == 0 else at(2, 7, month=11),
            at(2, 8 + n // 4, (n % 4) * 10 + 6, month=11),
            estimate=5,
        )
        for n, step in enumerate(samples)
    ]


async def test_a_kinds_block_is_withheld_when_one_samples_run_started_before_the_first_month_read(
    payments: Harness,
) -> None:
    """The block's first sample belongs to a run started on October 31 at 23:59: review's row of November is withheld,
    "past retention", with no minutes of Ana's, so it never shrinks as retention removes October's time."""
    await kinds_block(payments, at(31, 23, 59, month=10))

    rows = [row for row in (await read(payments)).rows if row.ref == f"kind_of_work:{KIND}"]

    assert [(row.estimate_minutes, row.actual_minutes, row.ratio, row.suppressed) for row in rows] == [
        (100, None, None, PAST)
    ]


async def test_a_kinds_block_whose_samples_runs_started_from_the_first_month_read_keeps_its_number(
    payments: Harness,
) -> None:
    """The block's first sample belongs to a run started on November 1 at midnight, the first moment the reads answer:
    review's row of November numbers the block's 120 minutes over 4 people."""
    await kinds_block(payments, FIRST)

    rows = [row for row in (await read(payments)).rows if row.ref == f"kind_of_work:{KIND}"]

    assert [(row.estimate_minutes, row.actual_minutes, row.ratio, row.suppressed) for row in rows] == [
        (100, 120.0, 1.2, None)
    ]


async def test_a_row_past_retention_says_so_in_a_month_not_yet_final(payments: Harness) -> None:
    """A step of a run started on October 30 that Ana closed on December 5: she reads December on December 20, before
    it is final, and the step is withheld "past retention", not "the month is not final", since it never gets a number,
    and with no minutes of hers."""
    step = uuid.UUID(int=4401)
    await worked(payments, ANA, at(5, 9), 30, step=step)
    payments.execution.plans = [
        planned(NodeType.STEP, step, frozenset({step}), payments, at(30, 8, month=10), at(5, 9, 30)),
    ]

    assert shown(await read(payments, "2026-12")) == [(f"step:{encode('stp', step)}", None, PAST)]


async def test_an_items_time_without_steps_counts_from_its_first_runs_start(payments: Harness) -> None:
    """The item's run started on November 2 and closed on November 6 with no steps, so its row and the item's are the
    item's own time: Ana's 25 minutes on November 5 count, and not her 40 on November 1, before the run started, which
    a read once retention passes November 1 would no longer hold, nor her 15 on October 25."""
    run = uuid.UUID(int=4501)
    for start, minutes in ((at(25, 9, month=10), 15), (at(1, 9, month=11), 40), (at(5, 9, month=11), 25)):
        await payments.intervals.add(
            ActiveInterval(
                uuid.uuid4(),
                ORG,
                uuid.uuid4(),
                AGENT,
                ANA,
                WorkContext(payments.project, ITEM_ID, None, None),
                start,
                start + dt.timedelta(minutes=minutes),
                start + dt.timedelta(minutes=minutes - 5),
            )
        )
    payments.execution.plans = [
        planned(NodeType.RUN, run, frozenset(), payments, at(2, 8, month=11), at(6, 10, month=11), item=ITEM_ID),
    ]

    assert [(ref, minutes) for ref, minutes, _ in shown(await read(payments))] == [
        (f"run:{encode('run', run)}", 25.0),
        (f"item:{payments.item}", 25.0),
    ]
