"""A state change and its journal entry commit together (R9.1), on PostgreSQL 17: when the journal's append fails
inside the claim's transaction, neither the claim nor an entry stays; once the journal works, the same request makes
one claim and one entry. Each batch of the ended claims' cleanup goes with its ``retention.state_removed`` entry, and
an organization whose batch is refused ends the run failed once the others ran."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.coordination.application.claims import ClaimService, ClaimSpec
from baton_server.coordination.application.jobs import ClaimCleanupError, ClaimSweeper
from baton_server.coordination.domain.claims import ResourceKind
from baton_server.coordination.domain.scope import Outcome
from baton_server.execution.adapters.persistence.execution import SqlSessions
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.journal.application.api import Journal
from baton_server.journal.domain.entries import Entry
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.test_coordination_reads import named_claim, session_in
from packages.server.tests.integration.test_replay_after_outage import OneProject, another_members_session
from packages.server.tests.integration.units import in_unit, slice_of


class JournalDown(JournalRepository):
    """The journal's repository whose append fails after the claim's own writes, inside the same transaction."""

    async def append(self, entries: Sequence[Entry]) -> None:
        raise ConnectionError("the journal append failed")


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    beans = (ClaimRepository, SqlSessions, JournalRepository, ChainRepository, TextRepository)
    async with slice_of(baton, *beans, pool_size=4) as started:
        yield started


def claim_service(org: Any, journal_repository: JournalRepository) -> ClaimService:
    clock = PostgresDatabaseClock()
    texts = TextRepository()
    journal = Journal(journal_repository, clock, reader=ChainRepository(), texts=texts, text_writer=texts)
    repository = ClaimRepository()
    return ClaimService(
        repository, repository, SqlSessions(), OneProject(org.project_id, org.source_id), journal, FactBus(), clock
    )


async def counts(baton: Any, org: Any) -> tuple[int, int]:
    async with baton.transaction("baton_app", org.id) as connection:
        claims = await connection.fetchval("SELECT count(*) FROM baton.claims WHERE org_id = $1", org.id)
        entries = await connection.fetchval(
            "SELECT count(*) FROM baton.journal_entries WHERE org_id = $1 AND type LIKE 'claim.%'", org.id
        )
    return int(claims), int(entries)


async def test_a_claim_whose_journal_append_fails_leaves_no_claim_and_no_entry_and_a_retry_makes_one_each(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    """AC-477 (in part: the retry with the same idempotency key): A state change and its journal entry commit
    together."""
    ana = await another_members_session(baton, organization)
    settings = TransactionSettings(organization.id, ana.member_id, "claim-journal-atomic")
    spec = ClaimSpec(kind=ResourceKind.PATH, source_id=organization.source_id, patterns=("src/a.py",))

    with pytest.raises(ConnectionError, match="the journal append failed"):
        await in_unit(settings, lambda: claim_service(organization, JournalDown()).request(ana, spec))
    assert await counts(baton, organization) == (0, 0)

    retried = await in_unit(settings, lambda: claim_service(organization, JournalRepository()).request(ana, spec))
    assert retried.outcome is Outcome.GRANT
    assert await counts(baton, organization) == (1, 1)


async def test_cleanup_refused_in_one_organization_removes_the_others_ended_claims_and_then_ends_failed(
    context: ApplicationContext, baton: Any, organization: Any, other_organization: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An organization whose batch the database refuses keeps its ended claims for the next day; the organizations
    after it in the day's order still lose theirs, each batch with its ``retention.state_removed`` entry, and the run
    then ends failed, naming only the organizations it could not clean, so a day where every organization fails never
    reads as a success."""
    refused, other = sorted([organization, other_organization], key=lambda org: org.id)
    ended = await named_claim(baton, other, await session_in(baton, other), "survey", state="released")
    async with baton.transaction("baton_app", other.id) as connection:
        await connection.execute(
            "UPDATE claims SET ended_at = now() - interval '31 days' WHERE org_id = $1 AND id = $2", other.id, ended
        )
    batch = ClaimRepository.delete_ended

    async def refusing(repository: ClaimRepository, org_id: uuid.UUID, *, cutoff: dt.datetime, limit: int) -> int:
        if org_id == refused.id:
            raise PermissionError("permission denied for table claims")
        return await batch(repository, org_id, cutoff=cutoff, limit=limit)

    monkeypatch.setattr(ClaimRepository, "delete_ended", refusing)
    sweeper = ClaimSweeper(claim_service(other, JournalRepository()), PostgresDatabaseClock())

    with pytest.raises(ClaimCleanupError, match=r"claim cleanup failed for 1 of \d+ organizations") as failed:
        await sweeper.clean()

    assert failed.value.failed == (refused.id,)
    assert str(other.id) not in str(failed.value)
    assert failed.value.removed >= 1  # the other organization's claim ended 31 days ago
    async with baton.transaction("baton_app", other.id) as connection:
        left = await connection.fetchval("SELECT count(*) FROM claims WHERE org_id = $1 AND id = $2", other.id, ended)
        removals = await connection.fetchval(
            "SELECT count(*) FROM journal_entries WHERE org_id = $1 AND type = 'retention.state_removed'", other.id
        )
    assert (left, removals) == (0, 1)
