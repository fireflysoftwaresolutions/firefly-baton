"""The journal's own entries (contracts/events.md, the organization chain): ``journal.checkpoint_written`` for each
checkpoint of the organization chain, which needs no checkpoint of its own, and ``journal.retention_applied`` for
each chain that retention cut, both by the system. Other chains' checkpoints are rows, not entries."""

import datetime as dt
import uuid
from typing import Any

from baton_server.journal.application.services import CheckpointWriter, JournalService
from baton_server.journal.domain.verification import CheckpointReason
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.events import ChainRef
from baton_server.shared.kernel.pagination import PageRequest
from packages.server.tests.unit.journal.test_journal import ORG, PROJECT, Harness, attribution, claim_event


class Journaled(Harness):
    """The harness with the checkpoint writer and the service appending to its journal, as the server wires them."""

    def __init__(self) -> None:
        super().__init__()
        self.writer = CheckpointWriter(self.checkpoints, self.sink, self.clock, journal=self.journal)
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
            journal=self.journal,
        )

    async def organization_chain(self) -> uuid.UUID:
        return await self.memory.chain_id(ORG, ChainRef.organization(ORG))

    async def entries(self, chain_id: uuid.UUID, kind: str) -> list[Any]:
        return [entry for entry in self.memory.entries_by_chain.get(chain_id, []) if entry.type == kind]


async def test_a_checkpoint_of_the_organization_chain_is_journaled_on_it_by_the_system() -> None:
    harness = Journaled()
    await harness.journal.record(ORG, ChainRef.organization(ORG), [claim_event(1)], attribution())
    chain = await harness.organization_chain()
    checkpoint = await harness.writer.write(harness.memory.summary(chain), CheckpointReason.HOURLY, ORG)
    (entry,) = await harness.entries(chain, "journal.checkpoint_written")
    assert (entry.subject_type, entry.subject_id) == ("chain", str(chain))
    assert entry.content()["payload"] == {"checkpoint": str(checkpoint.id), "last_seq": 1, "reason": "hourly"}
    assert entry.content()["trust"] == TrustLevel.SYSTEM.value


async def test_a_checkpoint_of_a_project_chain_is_stored_as_a_row_and_journaled_on_no_chain() -> None:
    harness = Journaled()
    await harness.journal.record(ORG, ChainRef.project(PROJECT), [claim_event(1)], attribution())
    project = await harness.project_chain()
    checkpoint = await harness.writer.write(harness.memory.summary(project), CheckpointReason.HOURLY, ORG)
    assert await harness.checkpoints.latest(ORG, project) == checkpoint
    written = [
        entry
        for entries in harness.memory.entries_by_chain.values()
        for entry in entries
        if entry.type == "journal.checkpoint_written"
    ]
    assert written == []


async def test_the_hourly_pass_writes_no_second_checkpoint_for_the_organization_chains_own_entry() -> None:
    """The entry that tells of a checkpoint follows it; counted as a change, it would bring a checkpoint and another
    entry every hour of a quiet organization."""
    harness = Journaled()
    await harness.journal.record(ORG, ChainRef.organization(ORG), [claim_event(1)], attribution())
    chain = await harness.organization_chain()
    since = harness.clock.current - dt.timedelta(minutes=1)
    first = await harness.service.checkpoint_page(ORG, since, PageRequest(limit=50))
    assert [checkpoint.chain_id for checkpoint in first.done] == [chain]
    harness.clock.advance(hours=1)
    second = await harness.service.checkpoint_page(ORG, since, PageRequest(limit=50))
    assert second.done == []


async def test_retention_journals_what_it_cut_from_each_chain_on_the_organization_chain() -> None:
    """AC-49 (in part: the PostgreSQL retention run): Retention records its removal with a checkpoint."""
    harness = Journaled()
    await harness.journal.record(ORG, ChainRef.project(PROJECT), [claim_event(1), claim_event(2)], attribution())
    harness.clock.advance(days=400)
    await harness.journal.record(ORG, ChainRef.project(PROJECT), [claim_event(3)], attribution())
    project = await harness.project_chain()
    assert await harness.service.apply_retention(ORG, retention_months=13) == [(project, 2)]
    (retention,) = [found for found in harness.sink.written.values() if found.reason is CheckpointReason.RETENTION]
    (entry,) = await harness.entries(await harness.organization_chain(), "journal.retention_applied")
    assert (entry.subject_type, entry.subject_id) == ("chain", str(project))
    assert entry.content()["payload"] == {
        "chain": str(project),
        "through_seq": 2,
        "removed": 2,
        "checkpoint": str(retention.id),
    }
