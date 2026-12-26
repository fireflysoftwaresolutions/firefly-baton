# ruff: noqa: S608
# The SQL names partitions the test derives from the database's own clock, never from input.
"""Retention on PostgreSQL 17 (R9.9): the nightly retention job, over a chain whose oldest entries are past the
organization's 13 months, removes them through ``baton_journal_apply_retention``, keeps the entries inside the window,
marks the new start with a retention checkpoint, records the removal on the organization chain, and the chain still
verifies from its first retained entry.

The old entries are sealed with the journal's own hashing at their past time and loaded the way a restore loads
them (the superuser turns the triggers off for its own session), since an append is always recorded now; the newest
entry is appended by the journal itself, after them."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.container import component
from pyfly.context import ApplicationContext
from pyfly.observability.metrics import MetricsRegistry

from baton_server.journal.adapters.persistence import (
    ChainRepository,
    CheckpointRepository,
    JournalRepository,
    RetentionRepository,
    TextRepository,
)
from baton_server.journal.adapters.persistence.journal import _entry_row
from baton_server.journal.application.api import Journal
from baton_server.journal.application.jobs import JournalJobs
from baton_server.journal.application.ports import CheckpointSink
from baton_server.journal.application.services import CheckpointWriter, JournalService
from baton_server.journal.domain.entries import ChainHead, Entry, seal
from baton_server.journal.domain.verification import CheckpointReason
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.events import ChainRef, DomainEvent
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.observability.metrics import BatonMetrics
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.units import in_unit, slice_of
from packages.server.tests.unit.journal.fakes import MemorySink

ZERO_HASH = "0" * 64


@component
class SinkBean(MemorySink, CheckpointSink):
    pass


@pytest.fixture
async def journal(baton: Any) -> AsyncIterator[ApplicationContext]:
    beans = (JournalRepository, ChainRepository, TextRepository, CheckpointRepository, RetentionRepository)
    services = (PostgresDatabaseClock, SinkBean, Journal, CheckpointWriter, JournalService)
    async with slice_of(baton, *beans, *services, pool_size=4) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "journal-retention")


def survey_event(n: int) -> DomainEvent:
    """A step of the market study's survey, as the journal keeps it: ids and outcomes, no contents."""
    return DomainEvent("item.transitioned", "item", uuid.uuid4(), {"from": "ready", "to": "in_progress", "n": n})


async def attach_month(baton: Any, month: dt.date) -> None:
    """The past month's partitions of the journal, made as ``baton_journal_ensure_partitions`` makes them (it only
    looks ahead), unless an earlier test of this database made them."""
    upper = (month.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_owner")
        for parent in ("journal_entries", "journal_paths"):
            part = f"{parent}_y{month:%Y}m{month:%m}"
            if await connection.fetchval("SELECT to_regclass($1)", f"baton.{part}") is not None:
                continue
            await connection.execute(
                f"CREATE TABLE baton.{part} (LIKE baton.{parent} INCLUDING DEFAULTS INCLUDING CONSTRAINTS)"
            )
            await connection.execute(
                f"ALTER TABLE baton.{parent} ATTACH PARTITION baton.{part} FOR VALUES FROM ('{month}') TO ('{upper}')"
            )
            await connection.execute(f"REVOKE ALL ON baton.{part} FROM PUBLIC, baton_app, baton_readonly")
            await connection.execute(f"ALTER TABLE baton.{part} ENABLE ROW LEVEL SECURITY")
            await connection.execute(f"ALTER TABLE baton.{part} FORCE ROW LEVEL SECURITY")
            await connection.execute(
                f"CREATE POLICY tenant_isolation ON baton.{part} "
                "USING (org_id = nullif(current_setting('baton.org_id', true), '')::uuid) "
                "WITH CHECK (org_id = nullif(current_setting('baton.org_id', true), '')::uuid)"
            )


async def load_past_entries(baton: Any, org: Any, chain_id: uuid.UUID, ages: list[str]) -> list[Entry]:
    """Entries 1 to n of the chain, each recorded ``ages[k]`` ago by the database's clock and sealed as the journal
    seals them, loaded as a restore loads them; the head follows the last one."""
    async with baton.connect() as connection:
        times = [await connection.fetchval(f"SELECT date_trunc('second', now() - interval '{age}')") for age in ages]
    for moment in times:
        await attach_month(baton, moment.date().replace(day=1))
    head = ChainHead(chain_id=chain_id, seq=0, hash=ZERO_HASH)
    entries: list[Entry] = []
    for n, moment in enumerate(times, start=1):
        entry = seal(
            head=head,
            org_id=org.id,
            entry_id=uuid.uuid4(),
            event=survey_event(n),
            recorded_at=moment,
            project_id=org.project_id,
            attribution=Attribution.system(org.id),
            text_ids=[],
        )
        entries.append(entry)
        head = ChainHead(chain_id=chain_id, seq=entry.seq, hash=entry.hash)
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        for entry in entries:
            row = _entry_row(entry)
            row["payload"], row["text_refs"] = json.dumps(row["payload"]), json.dumps(row["text_refs"])
            columns = ", ".join(row)
            values = ", ".join(f"${k}" for k in range(1, len(row) + 1))
            await connection.execute(f"INSERT INTO baton.journal_entries ({columns}) VALUES ({values})", *row.values())
        await connection.execute(
            "UPDATE baton.journal_heads SET seq = $3, hash = $4 WHERE org_id = $1 AND chain_id = $2",
            org.id,
            chain_id,
            head.seq,
            bytes.fromhex(head.hash),
        )
    return entries


async def test_retention_removes_the_entries_past_13_months_keeps_the_rest_and_the_chain_still_verifies(
    journal: ApplicationContext, baton: Any, organization: Any
) -> None:
    """AC-49 (R9.9): with the organization's retention of 13 months, a chain holds two entries from 15 months ago,
    one from 12 months ago and one appended now; the retention job removes the two oldest, keeps the other two, marks
    the new start with its retention checkpoint, records the removal on the organization chain, and the chain still
    verifies from its first retained entry."""
    appender, service = journal.get_bean(Journal), journal.get_bean(JournalService)
    sink, clock = journal.get_bean(SinkBean), journal.get_bean(PostgresDatabaseClock)
    jobs = JournalJobs(
        service, journal.get_bean(CheckpointWriter), RetentionRepository(), clock, BatonMetrics(MetricsRegistry())
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute("UPDATE baton.organizations SET retention_months = 13 WHERE id = $1", organization.id)
    study = ChainRef.project(organization.project_id)
    chain_id = await in_unit(settings(organization), lambda: JournalRepository().chain_id(organization.id, study))
    old = await load_past_entries(baton, organization, chain_id, ["15 months", "15 months", "12 months"])
    (newest,) = await in_unit(
        settings(organization),
        lambda: appender.record(organization.id, study, [survey_event(4)], Attribution.system(organization.id)),
    )
    assert (newest.seq, newest.prev_hash) == (4, old[-1].hash)

    assert await jobs.retention() == 2

    async with baton.transaction("baton_app", organization.id) as connection:
        left = await connection.fetch(
            "SELECT seq FROM baton.journal_entries WHERE org_id = $1 AND chain_id = $2 ORDER BY seq",
            organization.id,
            chain_id,
        )
        head = await connection.fetchrow(
            "SELECT first_retained_seq, retained_prev_hash FROM baton.journal_heads "
            "WHERE org_id = $1 AND chain_id = $2",
            organization.id,
            chain_id,
        )
        recorded = await connection.fetch(
            "SELECT e.payload, c.kind FROM baton.journal_entries e JOIN baton.journal_chains c "
            "ON c.org_id = e.org_id AND c.id = e.chain_id "
            "WHERE e.org_id = $1 AND e.type = 'journal.retention_applied' AND e.subject_id = $2",
            organization.id,
            str(chain_id),
        )
    assert [row["seq"] for row in left] == [3, 4]
    assert (head["first_retained_seq"], head["retained_prev_hash"].hex()) == (3, old[1].hash)
    (retention,) = [
        checkpoint
        for checkpoint in sink.written.values()
        if checkpoint.chain_id == chain_id and checkpoint.reason is CheckpointReason.RETENTION
    ]
    assert (retention.first_seq, retention.last_seq, retention.last_hash) == (1, 4, newest.hash)
    [(payload, kind)] = [(json.loads(row["payload"]), row["kind"]) for row in recorded]
    assert kind == "organization"
    assert payload == {"chain": str(chain_id), "through_seq": 2, "removed": 2, "checkpoint": str(retention.id)}
    verified = await in_unit(
        settings(organization),
        lambda: service.verify_chain(organization.id, chain_id),
        read_only=True,
        snapshot=True,
        journal=False,
    )
    assert (verified.verified, verified.first_seq, verified.entries, verified.last_seq) == (True, 3, 2, 4)
