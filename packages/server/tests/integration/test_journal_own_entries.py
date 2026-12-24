"""The journal's own entries on PostgreSQL 17 (contracts/events.md, the organization chain): the container hands
the journal to the checkpoint writer and the journal service, and a checkpoint of the organization chain is written
with its ``journal.checkpoint_written`` entry in one unit, which the next hourly pass leaves without a checkpoint of
its own. Retention's ``journal.retention_applied`` is the unit tests' (``test_journal_own_entries``)."""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.container import component
from pyfly.context import ApplicationContext

from baton_server.journal.adapters.persistence import (
    ChainRepository,
    CheckpointRepository,
    JournalRepository,
    RetentionRepository,
    TextRepository,
)
from baton_server.journal.application.api import Journal
from baton_server.journal.application.ports import CheckpointSink, EntryQuery
from baton_server.journal.application.services import CheckpointWriter, JournalService
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.events import ChainRef, DomainEvent
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.units import in_unit, slice_of
from packages.server.tests.unit.journal.fakes import MemorySink


@component
class SinkBean(MemorySink, CheckpointSink):
    pass


@pytest.fixture
async def journal(baton: Any) -> AsyncIterator[ApplicationContext]:
    beans = (JournalRepository, ChainRepository, TextRepository, CheckpointRepository, RetentionRepository)
    services = (PostgresDatabaseClock, SinkBean, Journal, CheckpointWriter, JournalService)
    async with slice_of(baton, *beans, *services, pool_size=4) as context:
        yield context


async def test_a_checkpoint_of_the_organization_chain_and_its_entry_are_written_in_one_unit(
    journal: ApplicationContext, organization: Any
) -> None:
    settings = TransactionSettings(organization.id, organization.member_id, "journal-own-entries")
    chain = ChainRef.organization(organization.id)
    event = DomainEvent("policy.defaults_changed", "org", organization.id, {"policy_version": 2, "changed": []})
    appender, service = journal.get_bean(Journal), journal.get_bean(JournalService)
    attribution = Attribution(organization.id, TrustLevel.CONSOLE, member_id=organization.member_id)
    (first,) = await in_unit(settings, lambda: appender.record(organization.id, chain, [event], attribution))
    since = first.recorded_at - dt.timedelta(minutes=1)
    written = await in_unit(settings, lambda: service.checkpoint_page(organization.id, since, PageRequest(limit=50)))
    (checkpoint,) = [found for found in written.done if found.chain_id == first.chain_id]

    async def told() -> list[Any]:
        query = EntryQuery(subject_type="chain", subject_id=str(first.chain_id))
        found = await ChainRepository().entries(organization.id, query, PageRequest.of(10, None))
        return [entry for entry in found.items if entry.type == "journal.checkpoint_written"]

    (entry,) = await in_unit(settings, told)
    assert entry.payload == {"checkpoint": str(checkpoint.id), "last_seq": first.seq, "reason": "hourly"}
    assert (entry.seq, entry.attribution.trust) == (first.seq + 1, TrustLevel.SYSTEM)
    again = await in_unit(settings, lambda: service.checkpoint_page(organization.id, since, PageRequest(limit=50)))
    assert [found for found in again.done if found.chain_id == first.chain_id] == []
