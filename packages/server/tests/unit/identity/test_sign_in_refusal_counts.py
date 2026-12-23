"""Refused sign-ins past the hour's first 60 are counted and journaled once an hour (ADR 0051 decision 1, D381).

The counts table is faked at its port: what ``record_refusal`` counts past 60, and what the hourly job takes,
journals as one ``sign_in.refusals_counted`` per hour (counts by reason, the organization providers sorted), and
removes, so a second run journals nothing.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence

from baton_server.identity.application.org_sign_in import RefusalCount
from baton_server.identity.application.sign_in_jobs import SignInRefusalsCounted, counted_entries
from baton_server.identity.domain.providers import RefusalReason
from baton_server.journal.application.api import Journal
from packages.server.tests.unit.identity.fakes import MemoryIdentity, Organizations
from packages.server.tests.unit.identity.test_identity_services import ORG
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import START, FixedClock

P1 = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000d1")
P2 = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000d2")
HOUR = START.replace(minute=0, second=0, microsecond=0)


class Counts:
    def __init__(self) -> None:
        self.rows: dict[tuple[dt.datetime, RefusalReason, uuid.UUID | None], int] = {}

    async def count(
        self, org_id: uuid.UUID, *, hour: dt.datetime, reason: RefusalReason, provider_id: uuid.UUID | None
    ) -> None:
        key = (hour, reason, provider_id)
        self.rows[key] = self.rows.get(key, 0) + 1

    async def take(self, org_id: uuid.UUID, *, before: dt.datetime) -> Sequence[RefusalCount]:
        taken = sorted(key for key in self.rows if key[0] < before)
        return [
            RefusalCount(hour, reason, provider, self.rows.pop((hour, reason, provider)))
            for hour, reason, provider in taken
        ]


def test_one_entry_per_hour_counts_by_reason_and_names_the_organization_providers_sorted() -> None:
    counts = [
        RefusalCount(HOUR, RefusalReason.AUDIENCE, P2, 3),
        RefusalCount(HOUR, RefusalReason.AUDIENCE, P1, 2),
        RefusalCount(HOUR, RefusalReason.PROVIDER_REQUIRED, None, 4),
    ]

    (entry,) = counted_entries(ORG, counts)

    assert (entry.type, entry.subject_type, entry.subject_id) == ("sign_in.refusals_counted", "org", ORG)
    assert entry.payload == {
        "from": HOUR,
        "until": HOUR + dt.timedelta(hours=1),
        "counts": {"audience": 5, "provider_required": 4},
        "providers": [str(P1), str(P2)],
    }


async def test_the_hourly_job_journals_an_ended_hour_once_and_leaves_the_current_one() -> None:
    state, counts, clock = MemoryIdentity(), Counts(), FixedClock()
    store = MemoryJournal()
    journal = Journal(store, clock, reader=store, texts=store, text_writer=store)
    for hour in (HOUR - dt.timedelta(hours=1), HOUR):
        await counts.count(ORG, hour=hour, reason=RefusalReason.NONCE, provider_id=P1)
    job = SignInRefusalsCounted(Organizations(state), journal, clock, counts)

    first = await job.record(ORG)
    second = await job.record(ORG)

    entries = [entry for chain in store.entries_by_chain.values() for entry in chain]
    assert (first, second) == (1, 0)
    assert [entry.type for entry in entries] == ["sign_in.refusals_counted"]
    assert [entry.payload["counts"] for entry in entries] == [{"nonce": 1}]
    assert list(counts.rows) == [(HOUR, RefusalReason.NONCE, P1)]
