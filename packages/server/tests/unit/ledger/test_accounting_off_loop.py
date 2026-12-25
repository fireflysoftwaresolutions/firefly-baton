"""Accounting decisions off the event loop: deciding a read's cells is Python over every interval the read holds,
about 0.2 s for an estimates read of 20 people, while a claim check sharing the worker must answer within 200 ms at
p99. So a time report, an estimates report and an item's spent time make their queries on the loop and decide their
cells in a worker thread, and a short request is answered while a long decision runs."""

from __future__ import annotations

import asyncio
import threading
import uuid
from collections.abc import Collection, Iterator, Mapping

import pytest

from baton_protocol.ids import encode
from baton_server.ledger.application.commands import AccountingEstimates, AccountingTime
from packages.server.tests.unit.ledger.test_accounting_months import at, step_row, worked
from packages.server.tests.unit.ledger.test_ledger_services import ANA, BEN, CARA, ITEM_ID, LEA, Harness, principal

FOREVER = 10
"""Seconds a wait here may last before the test fails; a passing run never waits that long, since each wait ends on
an event."""
STEP = uuid.UUID(int=5001)


class HeldKinds(Mapping[uuid.UUID, str]):
    """The kinds of work of a read's steps, which its cells are named by: the first lookup, made while the read
    decides its cells, says so and waits until the test lets it go."""

    def __init__(self, kinds: Mapping[uuid.UUID, str], deciding: threading.Event, go: threading.Event) -> None:
        self._kinds, self._deciding, self._go = kinds, deciding, go

    def __getitem__(self, step: uuid.UUID) -> str:
        if not self._deciding.is_set():
            self._deciding.set()
            self._go.wait(FOREVER)
        return self._kinds[step]

    def __iter__(self) -> Iterator[uuid.UUID]:
        return iter(self._kinds)

    def __len__(self) -> int:
        return len(self._kinds)


@pytest.fixture
async def payments() -> Harness:
    """Ana, Ben and Cara work an hour each on one backend step of the item on November 2, 2026, closed at 10:00 with
    an estimate of 60 minutes; the reads come on December 10, once November is final."""
    built = Harness()
    await built.setup()
    for member in (ANA, BEN, CARA):
        await worked(built, member, at(2, 9, month=11), 60, step=STEP)
    built.execution.kinds[STEP] = "backend"
    built.execution.plans = [step_row(STEP, 60, at(2, 10, month=11), kind="backend")]
    built.clock.current = at(10, 12)
    return built


def held(harness: Harness, deciding: threading.Event, go: threading.Event) -> None:
    kinds_of_work = harness.execution.kinds_of_work

    async def kinds(org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return HeldKinds(await kinds_of_work(org_id, step_ids), deciding, go)

    harness.execution.kinds_of_work = kinds


async def reading(harness: Harness, read: str) -> object:
    """Lea's November read of Payments: its time report or its estimates, or the item's spent time."""
    if read == "time":
        project = encode("prj", harness.project)
        return await harness.accounting.time(AccountingTime(principal(LEA), "project", project, month="2026-11"))
    if read == "estimates":
        return await harness.accounting.estimates(AccountingEstimates(principal(LEA), harness.project, month="2026-11"))
    return await harness.api.spent_minutes(principal(LEA), [ITEM_ID])


@pytest.mark.parametrize("read", ["time", "estimates", "spent"])
async def test_a_short_request_is_answered_while_a_reads_cell_decision_runs(payments: Harness, read: str) -> None:
    """The read's cell decision is held at its first lookup; meanwhile a short request, the spent time of an item no
    one worked on, is answered on the same loop, and the read is still deciding when it is. A decision on the loop
    would hold the loop, so the short request would wait for the whole read."""
    deciding, go = threading.Event(), threading.Event()
    held(payments, deciding, go)
    started = asyncio.create_task(reading(payments, read))

    reached = await asyncio.to_thread(deciding.wait, FOREVER)
    short = await payments.api.spent_minutes(principal(LEA), [uuid.UUID(int=4242)])
    still_deciding = not started.done()
    go.set()
    await started

    assert (reached, short, still_deciding) == (True, {}, True)
