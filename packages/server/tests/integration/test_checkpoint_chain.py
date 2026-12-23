"""Two checkpoint writers on one chain at once, on PostgreSQL 17 (contracts/events.md, "Checkpoints" and
"Verification"). Each checkpoint names the digest of the one before it, and verification walks them in ``last_seq``
then ``issued_at`` order, so two writers that both start from the same previous checkpoint fork the checkpoint chain
and verification answers ``checkpoint_chain_broken``. An export and the hourly job are two such writers.

Writers take the chain's checkpoint lock, then read the latest checkpoint and the head as committed after it; the
export writes its checkpoint that way before it takes the snapshot its lines are read from. Each test stops one
writer at a chosen point (with an event, never a timer) while the other one writes, then lets it go on."""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.journal.adapters.persistence import (
    ChainRepository,
    CheckpointRepository,
    JournalRepository,
    RetentionRepository,
    TextRepository,
)
from baton_server.journal.adapters.sink.directory import DirectorySink
from baton_server.journal.application.commands import ExportJournal
from baton_server.journal.application.handlers import ExportJournalHandler
from baton_server.journal.application.ports import ChainReader, ChainSummary, CheckpointStore
from baton_server.journal.application.services import CheckpointWriter, JournalService
from baton_server.journal.domain.entries import ChainHead
from baton_server.journal.domain.verification import Checkpoint, CheckpointReason
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.events import ChainRef
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.test_journal_adapters import append_one, claim_granted
from packages.server.tests.integration.units import in_unit, slice_of

REPOSITORIES = (
    JournalRepository,
    ChainRepository,
    TextRepository,
    CheckpointRepository,
    RetentionRepository,
    PostgresDatabaseClock,
)
PAGE = PageRequest(limit=100)
STEP = 10.0
"""The most seconds a test waits for the other writer to reach its point: a writer that never gets there fails."""


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, pool_size=6) as started:
        yield started


class Gate:
    """Where a writer stops until the test lets it go on."""

    def __init__(self) -> None:
        self.reached = asyncio.Event()
        self.go = asyncio.Event()

    async def stop(self) -> None:
        self.reached.set()
        await self.go.wait()


class StopAfterFirstChainRead(ChainRepository):
    """The export's reader: it stops once it has read the chain it exports (the start of its unit)."""

    def __init__(self, gate: Gate) -> None:
        super().__init__()
        self._gate: Gate | None = gate

    async def chain(
        self, org_id: uuid.UUID, chain_id: uuid.UUID, *, position: int | None = None
    ) -> ChainSummary | None:
        found = await super().chain(org_id, chain_id, position=position)
        gate, self._gate = self._gate, None
        if gate is not None:
            await gate.stop()
        return found


class HoldTheChainLock(CheckpointRepository):
    """The hourly job's checkpoint store: once it holds the chain's lock, it stops."""

    def __init__(self, gate: Gate) -> None:
        super().__init__()
        self._gate = gate

    async def lock_chain(self, org_id: uuid.UUID, chain_id: uuid.UUID) -> ChainHead:
        head = await super().lock_chain(org_id, chain_id)
        await self._gate.stop()
        return head


def service(sink: DirectorySink, *, reader: ChainReader | None = None, store: CheckpointStore | None = None) -> Any:
    clock = PostgresDatabaseClock()
    writer = CheckpointWriter(store or CheckpointRepository(), sink, clock)
    return JournalService(
        reader or ChainRepository(),
        TextRepository(),
        CheckpointRepository(),
        sink,
        RetentionRepository(),
        writer,
        clock,
    )


def auditor(org: Any) -> Principal:
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.JOURNAL_READ, Scope.JOURNAL_EXPORT}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=org.member_id,
        org_role=OrgRole.AUDITOR,
    )


def as_member(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "checkpoint-chain")


def as_system(org: Any) -> TransactionSettings:
    return TransactionSettings.system(org.id, "journal-checkpoints")


async def grow(org: Any, count: int) -> uuid.UUID:
    """``count`` more entries on the project's chain, each in its own unit; answers the chain."""
    ref = ChainRef.project(org.project_id)
    for n in range(count):
        await in_unit(as_member(org), lambda n=n: append_one(org, ref, claim_granted(n)), journal=False)
    return await in_unit(as_member(org), lambda: JournalRepository().chain_id(org.id, ref), journal=False)


async def hourly(org: Any, journal: Any) -> list[Checkpoint]:
    """One page of the hourly pass, in a ``READ COMMITTED`` unit as the job runs it."""
    since = dt.datetime.now(dt.UTC) - dt.timedelta(days=1)
    done = await in_unit(as_system(org), lambda: journal.checkpoint_page(org.id, since, PAGE), journal=False)
    return list(done.done)


async def export(org: Any, journal: Any, chain: uuid.UUID) -> list[Any]:
    """``exportJournal`` through its handler, its units opened by the handler itself as the API runs it."""
    with bind_transaction_settings(as_member(org)):
        return await ExportJournalHandler(journal).do_handle(ExportJournal(auditor(org), chain))


async def checkpoint_chain(org: Any, sink: DirectorySink, chain: uuid.UUID) -> Sequence[Checkpoint]:
    """The chain's checkpoints in the sink, in the order verification walks them."""
    found = await sink.read_all(org.id, chain)
    return sorted(found, key=lambda checkpoint: (checkpoint.last_seq, checkpoint.issued_at))


async def verified(org: Any, journal: Any, chain: uuid.UUID) -> Any:
    return await in_unit(
        as_member(org), lambda: journal.verify_chain(org.id, chain), read_only=True, snapshot=True, journal=False
    )


async def test_an_export_open_while_the_hourly_job_writes_links_to_the_hourly_checkpoint(
    context: ApplicationContext, organization: Any, tmp_path: Path
) -> None:
    sink = DirectorySink(tmp_path)
    plain = service(sink)
    chain = await grow(organization, 3)
    await hourly(organization, plain)
    await grow(organization, 2)
    gate = Gate()

    exporting = asyncio.create_task(export(organization, service(sink, reader=StopAfterFirstChainRead(gate)), chain))
    await asyncio.wait_for(gate.reached.wait(), STEP)
    (written,) = await hourly(organization, plain)
    gate.go.set()
    lines = await exporting

    first, second, third = await checkpoint_chain(organization, sink, chain)
    assert [c.reason for c in (first, second, third)] == [
        CheckpointReason.HOURLY,
        CheckpointReason.HOURLY,
        CheckpointReason.EXPORT,
    ]
    assert second.digest == written.digest
    assert third.prev_checkpoint == second.digest  # not first.digest, which the hourly checkpoint already follows
    assert (await verified(organization, plain, chain)).verified
    assert [line["entry"]["seq"] for line in lines if "entry" in line] == [1, 2, 3, 4, 5]
    assert {line["digest"] for line in lines if "checkpoint" in line} >= {third.digest}


async def test_an_export_waits_for_the_hourly_job_holding_the_chain_lock_then_links_to_its_checkpoint(
    context: ApplicationContext, baton: Any, organization: Any, tmp_path: Path
) -> None:
    sink = DirectorySink(tmp_path)
    plain = service(sink)
    chain = await grow(organization, 2)
    await hourly(organization, plain)
    await grow(organization, 1)
    gate = Gate()

    holding = asyncio.create_task(hourly(organization, service(sink, store=HoldTheChainLock(gate))))
    await asyncio.wait_for(gate.reached.wait(), STEP)
    exporting = asyncio.create_task(export(organization, plain, chain))
    await asyncio.wait_for(waiting_on_a_chain_lock(baton), STEP)
    gate.go.set()
    (written,) = await holding
    await exporting

    *_, hourly_one, exported = await checkpoint_chain(organization, sink, chain)
    assert (hourly_one.digest, exported.reason) == (written.digest, CheckpointReason.EXPORT)
    assert exported.prev_checkpoint == written.digest
    assert (await verified(organization, plain, chain)).verified


async def waiting_on_a_chain_lock(baton: Any) -> None:
    """Returns once a session of this database waits on an advisory lock: the export, behind the hourly job."""
    async with baton.connect() as connection:
        while not await connection.fetchval(
            "SELECT count(*) > 0 FROM pg_stat_activity "
            "WHERE datname = current_database() AND wait_event_type = 'Lock' AND wait_event = 'advisory'"
        ):
            pass
