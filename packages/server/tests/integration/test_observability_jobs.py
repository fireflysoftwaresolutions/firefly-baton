"""The journal's jobs and the checkpoint sink's signals on PostgreSQL 17 (R9, ADR 0037, NFR-14).

On a database of its own (the jobs walk every organization), the hourly checkpoint job lists the organizations in a
resolver unit and writes, a page per unit under each organization, a checkpoint for each chain with new entries to a
directory sink, recording each sink write; a chain is stale while its first entry past the newest checkpoint the sink
took is older than the cutoff; retention reads the organization's months, and an organization whose retention is
refused ends the run failed once the others ran; and the sink job retries a checkpoint the sink refused once the sink
takes writes again.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
from pyfly.context import ApplicationContext
from pyfly.observability.metrics import MetricsRegistry

from baton_server.journal.adapters.persistence import (
    ChainRepository,
    CheckpointRepository,
    JournalRepository,
    RetentionRepository,
    TextRepository,
)
from baton_server.journal.adapters.sink.directory import DirectorySink
from baton_server.journal.application.jobs import JournalJobs, JournalRetentionError
from baton_server.journal.application.services import CheckpointWriter, JournalService
from baton_server.journal.domain.verification import Checkpoint, CheckpointReason
from baton_server.shared.kernel.events import ChainRef
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.observability.metrics import CHECKPOINT_SINK_HEALTHY, BatonMetrics
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.conftest import BatonDatabase, Organization, create_organization
from packages.server.tests.integration.test_journal_adapters import append_one, claim_granted
from packages.server.tests.integration.units import in_unit, slice_of

REPOSITORIES = (JournalRepository, ChainRepository, TextRepository, CheckpointRepository, RetentionRepository)


class SwitchableSink(DirectorySink):
    """A directory sink an outage can switch off: writes fail and it reports itself unwritable."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.down = False

    async def write(self, checkpoint: Checkpoint) -> str:
        if self.down:
            raise OSError("the sink's volume is not mounted")
        return await super().write(checkpoint)

    async def healthy(self) -> bool:
        return not self.down and await super().healthy()


@pytest.fixture(scope="module")
def own_database(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    return database_factory("baton_observability")


@pytest.fixture
async def context(own_database: BatonDatabase) -> AsyncIterator[ApplicationContext]:
    async with slice_of(own_database, *REPOSITORIES, PostgresDatabaseClock, pool_size=4) as started:
        yield started


@pytest.fixture
async def org(own_database: BatonDatabase, context: ApplicationContext) -> Organization:
    return await create_organization(own_database)


class Jobs:
    def __init__(self, root: Path) -> None:
        self.sink = SwitchableSink(root)
        self.metrics = BatonMetrics(MetricsRegistry())
        clock = PostgresDatabaseClock()
        self.writer = CheckpointWriter(CheckpointRepository(), self.sink, clock, metrics=self.metrics)
        self.service = JournalService(
            ChainRepository(),
            TextRepository(),
            CheckpointRepository(),
            self.sink,
            RetentionRepository(),
            self.writer,
            clock,
            metrics=self.metrics,
        )
        self.jobs = JournalJobs(self.service, self.writer, RetentionRepository(), clock, self.metrics)


def settings(org: Organization) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "observability")


async def chain_of(org: Organization, ref: ChainRef) -> uuid.UUID:
    return await in_unit(settings(org), lambda: JournalRepository().chain_id(org.id, ref), journal=False)


async def heads(database: BatonDatabase, org: Organization) -> dict[uuid.UUID, int]:
    """The organization's chains with entries and their head; its creation journaled one entry on its own chain."""
    async with database.connect() as connection:
        rows = await connection.fetch(
            "SELECT chain_id, seq FROM baton.journal_heads WHERE org_id = $1 AND seq > 0", org.id
        )
    return {row["chain_id"]: int(row["seq"]) for row in rows}


async def written_checkpoints(database: BatonDatabase, org: Organization) -> dict[uuid.UUID, tuple[int, str | None]]:
    async with database.connect() as connection:
        rows = await connection.fetch(
            "SELECT chain_id, max(last_seq) AS last_seq, max(sink_ref) AS sink_ref FROM baton.journal_checkpoints "
            "WHERE org_id = $1 GROUP BY chain_id",
            org.id,
        )
    return {row["chain_id"]: (int(row["last_seq"]), row["sink_ref"]) for row in rows}


async def test_the_hourly_job_checkpoints_every_chain_with_new_entries_and_records_each_sink_write(
    own_database: BatonDatabase, org: Organization, tmp_path: Path
) -> None:
    for chain, events in ((ChainRef.project(org.project_id), 3), (ChainRef.organization(org.id), 1)):
        for n in range(events):
            await in_unit(settings(org), lambda chain=chain, n=n: append_one(org, chain, claim_granted(n)))
    jobs = Jobs(tmp_path)
    assert await jobs.jobs.checkpoints() >= 2  # this organization's two chains, and any other with new entries
    project_chain = await chain_of(org, ChainRef.project(org.project_id))
    org_chain = await chain_of(org, ChainRef.organization(org.id))
    written = await written_checkpoints(own_database, org)
    expected = await heads(own_database, org)
    assert set(expected) == {project_chain, org_chain}
    assert expected[project_chain] == 3
    assert {chain: last for chain, (last, _) in written.items()} == expected  # each checkpoint covers its head
    assert all(sink_ref is not None for _, sink_ref in written.values())
    assert sorted(path.name.split("-")[0] for path in (tmp_path / str(project_chain)).iterdir()) == ["3"]

    # Nothing new since: the next tick writes nothing for these chains.
    await jobs.jobs.checkpoints()
    assert await written_checkpoints(own_database, org) == written


async def test_a_chain_is_stale_until_the_sink_took_a_checkpoint_covering_its_first_waiting_entry(
    own_database: BatonDatabase, org: Organization, tmp_path: Path
) -> None:
    chain = ChainRef.project(org.project_id)
    await in_unit(settings(org), lambda: append_one(org, chain, claim_granted(1)))
    store = CheckpointRepository()
    now = await in_unit(settings(org), PostgresDatabaseClock().now, read_only=True)
    later, earlier = now + dt.timedelta(hours=1), now - dt.timedelta(hours=1)
    chain_id = await chain_of(org, chain)

    async def stale(before: dt.datetime) -> list[uuid.UUID]:
        return list(await in_unit(settings(org), lambda: store.stale_chains(org.id, before=before), read_only=True))

    waiting = sorted(await heads(own_database, org))  # the project's chain and the organization's own
    assert chain_id in waiting
    assert await stale(later) == waiting  # their entries wait, with no checkpoint at all
    assert await stale(earlier) == []  # and have not waited that long yet

    jobs = Jobs(tmp_path)
    jobs.sink.down = True
    await jobs.jobs.checkpoints()
    assert await stale(later) == waiting  # a checkpoint the sink refused covers nothing
    assert await jobs.jobs.sink_health() is False
    assert jobs.metrics.sample(CHECKPOINT_SINK_HEALTHY.name) == 0.0

    jobs.sink.down = False
    assert await jobs.jobs.sink_health() is True  # the waiting checkpoint is written within the sink job's tick
    assert jobs.writer.pending() == ()
    assert await stale(later) == []

    await in_unit(settings(org), lambda: append_one(org, chain, claim_granted(2)))
    assert await stale(later) == [chain_id]  # the new entry waits for the next checkpoint
    assert jobs.jobs.report().unwritten == 0


async def test_retention_reads_each_organizations_months_and_the_organizations_of_the_deployment(
    org: Organization, tmp_path: Path
) -> None:
    gateway = RetentionRepository()
    resolver = TransactionSettings.resolver("observability")
    listed = await in_unit(resolver, gateway.organizations, read_only=True)
    assert org.id in listed
    assert listed == sorted(listed)
    assert await in_unit(settings(org), lambda: gateway.retention_months(org.id), read_only=True) == 13

    await in_unit(settings(org), lambda: append_one(org, ChainRef.project(org.project_id), claim_granted(1)))
    jobs = Jobs(tmp_path)
    assert await jobs.jobs.retention() == 0  # nothing is 13 months old
    chain_id = await chain_of(org, ChainRef.project(org.project_id))
    latest = await in_unit(settings(org), lambda: CheckpointRepository().latest(org.id, chain_id), read_only=True)
    assert latest is not None
    assert latest.reason is CheckpointReason.RETENTION  # written before anything is removed


async def test_retention_refused_in_one_organization_runs_the_others_and_then_ends_failed(
    own_database: BatonDatabase, context: ApplicationContext, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An organization whose retention is refused keeps its journal for the next night; the organizations after it in
    the night's order still get their retention, and the run then ends failed, naming only the organizations it could
    not prune, so a night where every organization fails never reads as a success."""
    refused, other = sorted([await create_organization(own_database) for _ in range(2)], key=lambda org: org.id)
    reads = RetentionRepository.retention_months

    async def refusing(gateway: RetentionRepository, org_id: uuid.UUID) -> int:
        if org_id == refused.id:
            raise LookupError(f"organization {org_id} is not visible in this unit")
        return await reads(gateway, org_id)

    monkeypatch.setattr(RetentionRepository, "retention_months", refusing)
    jobs = Jobs(tmp_path)

    with pytest.raises(JournalRetentionError, match=r"journal retention failed for 1 of \d+ organizations") as ended:
        await jobs.jobs.retention()

    assert ended.value.failed == (refused.id,)
    assert str(other.id) not in str(ended.value)
    for org, reason in ((refused, None), (other, CheckpointReason.RETENTION)):
        chain_id = await chain_of(org, ChainRef.organization(org.id))
        latest = await in_unit(
            settings(org),
            lambda org=org, chain_id=chain_id: CheckpointRepository().latest(org.id, chain_id),
            read_only=True,
        )
        assert (latest.reason if latest is not None else None) is reason, org.id
