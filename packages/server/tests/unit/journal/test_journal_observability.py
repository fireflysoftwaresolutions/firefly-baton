"""The journal's signals (ADR 0037, NFR-14): failed sink writes and verifications that do not verify are counted, a
chain is stale once an entry has waited 2 hours for a checkpoint the sink took, the checkpoint pass runs page by page,
and the checkpoint sink shows in readiness without ever failing it.

prometheus_client's collectors are process-global, so each test reads a counter before and after its change."""

from __future__ import annotations

import dataclasses
import uuid

from pyfly.observability.metrics import MetricsRegistry

from baton_protocol.ids import encode
from baton_server.journal.adapters.health import CheckpointSinkReadiness
from baton_server.journal.application.jobs import JournalJobs
from baton_server.journal.application.services import CheckpointWriter, JournalService
from baton_server.journal.domain.verification import CheckpointReason
from baton_server.shared.kernel.events import ChainRef
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Scope
from baton_server.shared.observability.metrics import (
    CHECKPOINT_SINK_HEALTHY,
    CHECKPOINT_WRITE_FAILURES,
    VERIFICATION_FAILURES,
    BatonMetrics,
)
from packages.server.tests.unit.journal.test_journal import (
    ORG,
    PROJECT,
    Harness,
    attribution,
    auditor,
    claim_event,
    write_some,
)

ACROSS_THE_LAG = {"hours": 2, "seconds": 1}


class Observed(Harness):
    """The journal harness with the metrics bean wired into the writer and the service."""

    def __init__(self) -> None:
        super().__init__()
        self.metrics = BatonMetrics(MetricsRegistry())
        self.writer = CheckpointWriter(self.checkpoints, self.sink, self.clock, metrics=self.metrics)
        self.service = JournalService(
            self.memory,
            self.memory,
            self.checkpoints,
            self.sink,
            self.memory,
            self.writer,
            self.clock,
            subjects=self.subjects,
            readers=self.readers,
            metrics=self.metrics,
        )
        self.jobs = JournalJobs(self.service, self.writer, self.memory, self.clock, self.metrics)

    def failures(self) -> float:
        return self.metrics.sample(CHECKPOINT_WRITE_FAILURES.name) or 0.0

    def verification_failures(self, project: uuid.UUID | None) -> float:
        label = encode("prj", project) if project is not None else ""
        return self.metrics.sample(VERIFICATION_FAILURES.name, project=label) or 0.0


async def test_each_failed_sink_write_is_counted_and_a_retry_that_succeeds_is_not() -> None:
    harness = Observed()
    chain = await write_some(harness)
    before = harness.failures()
    harness.sink.fail = True
    await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    await harness.writer.retry_unwritten(ORG)
    assert harness.failures() == before + 2
    harness.sink.fail = False
    assert await harness.writer.retry_unwritten(ORG) == 0
    assert harness.failures() == before + 2


async def test_a_retry_for_one_organization_leaves_another_organizations_checkpoints_waiting() -> None:
    harness = Observed()
    chain = await write_some(harness)
    harness.sink.fail = True
    waiting = await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    harness.sink.fail = False
    assert await harness.writer.retry_unwritten(uuid.uuid4()) == 1
    assert waiting.sink_name not in harness.sink.written
    assert await harness.writer.retry_unwritten(ORG) == 0


async def test_a_verification_that_does_not_verify_counts_for_its_project() -> None:
    harness = Observed()
    chain = await write_some(harness)
    before = harness.verification_failures(PROJECT)
    assert (await harness.service.verify(auditor(Scope.JOURNAL_READ), chain)).verified
    assert harness.verification_failures(PROJECT) == before
    entries = harness.memory.entries_by_chain[chain]
    entries[1] = dataclasses.replace(entries[1], payload={"mode": "shared"})
    assert not (await harness.service.verify(auditor(Scope.JOURNAL_READ), chain)).verified
    assert harness.verification_failures(PROJECT) == before + 1


async def test_an_organization_chain_that_does_not_verify_counts_without_a_project() -> None:
    harness = Observed()
    await harness.journal.record(ORG, ChainRef.organization(ORG), [claim_event(1), claim_event(2)], attribution())
    chain = await harness.memory.chain_id(ORG, ChainRef.organization(ORG))
    before = harness.verification_failures(None)
    harness.memory.entries_by_chain[chain].pop()
    assert not (await harness.service.verify(auditor(Scope.JOURNAL_READ), chain)).verified
    assert harness.verification_failures(None) == before + 1


async def test_an_unreadable_sink_is_not_counted_as_a_verification_failure() -> None:
    harness = Observed()
    chain = await write_some(harness)
    before = harness.verification_failures(PROJECT)

    async def unreadable(org_id: uuid.UUID, chain_id: uuid.UUID) -> list[object]:
        raise OSError("sink offline")

    harness.sink.read_all = unreadable  # type: ignore[method-assign]
    assert not (await harness.service.verify(auditor(Scope.JOURNAL_READ), chain)).verified
    assert harness.verification_failures(PROJECT) == before


async def test_a_chain_is_stale_once_its_first_entry_past_a_written_checkpoint_waits_two_hours() -> None:
    harness = Observed()
    chain = await write_some(harness)
    harness.clock.advance(hours=2)
    assert (await harness.service.sink_state(ORG)).stale_chains == ()  # exactly 2 hours is still on time
    harness.clock.advance(seconds=1)
    assert (await harness.service.sink_state(ORG)).stale_chains == (chain,)

    await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    assert (await harness.service.sink_state(ORG)).stale_chains == ()
    await write_some(harness, 1)  # a new entry waits for the next checkpoint, from now
    harness.clock.advance(**ACROSS_THE_LAG)
    assert (await harness.service.sink_state(ORG)).stale_chains == (chain,)


async def test_a_checkpoint_the_sink_did_not_take_covers_nothing() -> None:
    harness = Observed()
    chain = await write_some(harness)
    harness.sink.fail = True
    await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    harness.clock.advance(**ACROSS_THE_LAG)
    state = await harness.service.sink_state(ORG)
    assert (state.healthy, state.stale_chains) == (False, (chain,))
    harness.sink.fail = False
    await harness.writer.retry_unwritten(ORG)
    state = await harness.service.sink_state(ORG)
    assert (state.healthy, state.stale_chains) == (True, ())


async def test_the_checkpoint_pass_goes_page_by_page_and_skips_a_chain_with_nothing_new() -> None:
    harness = Observed()
    project_chain = await write_some(harness)
    await harness.journal.record(ORG, ChainRef.organization(ORG), [claim_event(9)], attribution())
    org_chain = await harness.memory.chain_id(ORG, ChainRef.organization(ORG))
    since = await harness.clock.now()
    first = await harness.service.checkpoint_page(ORG, since, PageRequest(limit=1))
    assert first.next_cursor is not None
    second = await harness.service.checkpoint_page(ORG, since, PageRequest.of(1, first.next_cursor))
    assert second.next_cursor is None
    written = [checkpoint.chain_id for checkpoint in (*first.done, *second.done)]
    assert sorted(written) == sorted([project_chain, org_chain])
    assert {checkpoint.reason for checkpoint in (*first.done, *second.done)} == {CheckpointReason.HOURLY}

    again = await harness.service.checkpoint_page(ORG, since, PageRequest(limit=10))
    assert again.done == []  # each chain's checkpoint already covers its head


async def test_retention_takes_the_organizations_months_and_stops_under_a_legal_hold() -> None:
    harness = Observed()
    await harness.journal.record(ORG, ChainRef.project(PROJECT), [claim_event(1)], attribution())
    harness.clock.advance(days=100)
    await harness.journal.record(ORG, ChainRef.project(PROJECT), [claim_event(2)], attribution())
    chain = await harness.project_chain()
    harness.memory.hold = True
    held = await harness.service.retention_page(ORG, 3, PageRequest(limit=10))
    assert (held.done, held.next_cursor) == ([], None)
    harness.memory.hold = False
    done = await harness.service.retention_page(ORG, 3, PageRequest(limit=10))
    assert done.done == [(chain, 1)]


async def test_the_sink_job_reports_an_unwritable_sink_and_readiness_stays_up() -> None:
    harness = Observed()
    chain = await write_some(harness)
    harness.sink.fail = True
    await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    assert await harness.jobs.sink_health() is False
    assert harness.metrics.sample(CHECKPOINT_SINK_HEALTHY.name) == 0.0
    status = await CheckpointSinkReadiness(harness.jobs).health()
    assert status.status == "UP"
    assert status.details == {"writable": False, "unwritten": 1, "failed_writes": 1, "stale_chains": None}


async def test_the_sink_job_reports_a_writable_sink_with_nothing_waiting_as_healthy() -> None:
    harness = Observed()
    await write_some(harness)
    assert await harness.jobs.sink_health() is True
    assert harness.metrics.sample(CHECKPOINT_SINK_HEALTHY.name) == 1.0
    status = await CheckpointSinkReadiness(harness.jobs).health()
    assert (status.status, status.details["writable"], status.details["unwritten"]) == ("UP", True, 0)
