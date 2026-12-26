"""The journal as a pyfly bean: the container builds it from the port beans and hands it every observer bean, so
the live stream (or any other observer) sees each sealed batch inside the appending unit."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from pyfly.container import component
from pyfly.testing import service_slice

from baton_server.journal.application.api import EntryObserver, Journal
from baton_server.journal.application.ports import JournalPort
from baton_server.journal.domain.entries import Entry
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import FixedClock

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")


@component
class PortBean(MemoryJournal, JournalPort):
    pass


@component
class ClockBean(FixedClock, DatabaseClock):
    pass


@component
class FirstObserver(EntryObserver):
    def __init__(self) -> None:
        self.seen: list[Entry] = []

    async def observe(self, entries: Sequence[Entry]) -> None:
        self.seen.extend(entries)


@component
class SecondObserver(EntryObserver):
    def __init__(self) -> None:
        self.seen: list[Entry] = []

    async def observe(self, entries: Sequence[Entry]) -> None:
        self.seen.extend(entries)


async def test_the_container_builds_the_journal_with_every_observer_bean() -> None:
    async with await service_slice(Journal, PortBean, ClockBean, FirstObserver, SecondObserver) as context:
        journal = context.get_bean(Journal)
        draft = EntryDraft("claim.released", "claim", uuid.uuid4(), {"reason": "released"})
        sealed = await journal.record(
            ORG, ChainRef.organization(ORG), [draft], Attribution(org_id=ORG, trust=TrustLevel.SYSTEM)
        )
        first = context.get_bean(FirstObserver)
        second = context.get_bean(SecondObserver)
        assert [entry.id for entry in first.seen] == [entry.id for entry in sealed]
        assert [entry.id for entry in second.seen] == [entry.id for entry in sealed]
        assert context.get_bean(PortBean).entries_by_chain[sealed[0].chain_id] == sealed
