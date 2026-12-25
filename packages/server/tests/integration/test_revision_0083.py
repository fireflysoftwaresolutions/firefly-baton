"""Revision 0083: a document claim in a case-insensitive library keeps the address as the person sent it
(``claims.doc_display_uri``).

- A SharePoint library compares its documents' paths casefolded, so ``doc_uri`` stays the casefolded key every
  comparison reads; the address as sent is kept beside it, read back now and as of a past moment, and another
  person's claim on the same document in another case still conflicts on PostgreSQL.
- The revision adds the column to ``claims`` and its history beside the running version: while a transaction of the
  running version writes a claim, the revision waits without a queued lock request, so reads of claims go on; and it
  rewrites no row, so it takes as long on a table of millions of claims as on one.
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.coordination.application.claims import ClaimService, ClaimSpec
from baton_server.coordination.application.ports import DocumentHome
from baton_server.coordination.domain.claims import Mode, ResourceKind
from baton_server.coordination.domain.scope import Outcome
from baton_server.execution.adapters.persistence.execution import SqlSessions
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.conftest import SERVER_PACKAGE, BatonDatabase, Organization, create_organization
from packages.server.tests.integration.test_claim_device_revocation import a_session
from packages.server.tests.integration.test_coordination_reads import as_of, last_position, named_claim, session_in
from packages.server.tests.integration.test_replay_after_outage import OneProject, another_members_session, principal_of
from packages.server.tests.integration.units import in_unit, slice_of

BEFORE = "0082"
SENT = "https://acme.sharepoint.com/sites/pricing/EU%20fee%20study.docx"
KEY = "https://acme.sharepoint.com/sites/pricing/eu%20fee%20study.docx"


@dataclass
class PricingLibrary(OneProject):
    """The organization's project, with the Pricing SharePoint library registered as one of its documents sources."""

    library: uuid.UUID

    async def document_home(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, uri: str | None = None, provider_id: str | None = None
    ) -> DocumentHome | None:
        if uri in (SENT, KEY):
            return DocumentHome(self.library, "insensitive", KEY, None)
        return None


@pytest.fixture
async def context(baton: BatonDatabase) -> AsyncIterator[ApplicationContext]:
    beans = (ClaimRepository, SqlSessions, JournalRepository, ChainRepository, TextRepository)
    async with slice_of(baton, *beans, pool_size=4) as started:
        yield started


async def pricing_library(baton: BatonDatabase, org: Organization) -> uuid.UUID:
    library = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO sources (org_id, id, kind, normalized_url, display_url, provider, path_case) "
            "VALUES ($1, $2, 'documents', 'https://acme.sharepoint.com/sites/pricing/', 'Pricing', 'sharepoint', "
            "'insensitive')",
            org.id,
            library,
        )
    return library


def claim_service(org: Organization, library: uuid.UUID) -> ClaimService:
    clock = PostgresDatabaseClock()
    texts = TextRepository()
    journal = Journal(JournalRepository(), clock, reader=ChainRepository(), texts=texts, text_writer=texts)
    repository = ClaimRepository()
    projects = PricingLibrary(org.project_id, org.source_id, library)
    return ClaimService(repository, repository, SqlSessions(), projects, journal, FactBus(), clock)


async def test_a_document_claimed_in_a_sharepoint_library_keeps_the_address_sent_now_and_as_of_a_moment(
    context: ApplicationContext, baton: BatonDatabase, organization: Organization
) -> None:
    """Ana claims EU fee study.docx by its address; Ben's claim on the same document, written in lower case, conflicts
    with hers. Her claim is stored under the library's casefolded key and keeps the address as she sent it, read back
    now and, after she releases it, as of the moment it was granted."""
    library = await pricing_library(baton, organization)
    claims = claim_service(organization, library)
    settings = TransactionSettings(organization.id, organization.member_id, "document-display")
    ana = principal_of(
        organization,
        organization.member_id,
        session_id=await a_session(baton, organization, device_id=organization.device_id),
    )
    ben = await another_members_session(baton, organization)

    def document(uri: str) -> ClaimSpec:
        return ClaimSpec(kind=ResourceKind.DOC, mode=Mode.EXCLUSIVE, doc_uri=uri, project_id=organization.project_id)

    granted = await in_unit(settings, lambda: claims.request(ana, document(SENT)))
    granted_at = await last_position(baton, organization)
    denied = await in_unit(settings, lambda: claims.request(ben, document(KEY)))
    repository = ClaimRepository()
    now = await in_unit(settings, lambda: repository.get(organization.id, granted.claim.id), read_only=True)
    await in_unit(settings, lambda: claims.release(ana, granted.claim.id, granted.claim.fencing_token))
    then = await as_of(
        organization, granted_at, lambda moment: repository.get(organization.id, granted.claim.id, moment=moment)
    )
    async with baton.connect() as connection:
        row = await connection.fetchrow(
            "SELECT doc_uri, doc_display_uri FROM baton.claims WHERE org_id = $1 AND id = $2",
            organization.id,
            granted.claim.id,
        )

    assert (granted.outcome, denied.outcome) == (Outcome.GRANT, Outcome.DENY)
    assert [claim.id for claim in denied.conflicts] == [granted.claim.id]
    assert row is not None
    assert (row["doc_uri"], row["doc_display_uri"]) == (KEY, SENT)
    assert now is not None
    assert then is not None
    assert [now.doc_display_uri, then.doc_display_uri] == [SENT, SENT]
    assert [now.resource_text(), then.resource_text()] == ["EU fee study.docx", "EU fee study.docx"]


async def revision_waits(database: BatonDatabase, deadline: float) -> None:
    """Until the revision's transaction is waiting, for a lock or between its attempts at it."""
    loop = asyncio.get_running_loop()
    async with database.connect() as observer:
        while loop.time() < deadline:
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND usename = 'baton_owner' "
                "AND state = 'active' AND wait_event_type IN ('Lock', 'Timeout')"
            ):
                return
    raise AssertionError("revision 0083 never waited for the running version's transaction")


async def read_claims_while_the_revision_waits(database: BatonDatabase) -> tuple[int | None, str, Any, Any, Any, bool]:
    org = await create_organization(database)
    claim = await named_claim(database, org, await session_in(database, org), "survey")
    files = (  # the table's file and each history partition's (the partitioned history itself has none)
        "SELECT array_agg(pg_relation_filenode(oid) ORDER BY oid) FROM pg_class WHERE oid = 'baton.claims'::regclass "
        "OR oid IN (SELECT inhrelid FROM pg_inherits WHERE inhparent = 'baton.claims_history'::regclass)"
    )
    async with database.connect() as connection:
        before = await connection.fetchval(files)
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as writer:  # a write of the running version: a claim
        await writer.execute(
            "UPDATE baton.claims SET hold_until = now() + interval '9 hours' WHERE org_id = $1 AND id = $2",
            org.id,
            claim,
        )
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0083",
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        async with database.transaction("baton_app", org.id) as reader:
            await reader.execute("SET LOCAL lock_timeout = '2s'")
            claims = await reader.fetchval("SELECT count(*) FROM baton.claims WHERE org_id = $1", org.id)
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
        kept = await connection.fetchval(
            "SELECT doc_display_uri FROM baton.claims WHERE org_id = $1 AND id = $2", org.id, claim
        )
        rewritten = await connection.fetchval(files) != before  # a rewrite gives a table a new file
    return revision.returncode, output.decode(errors="replace")[-2000:], version, claims, kept, rewritten


def test_claims_are_read_while_the_revision_waits_for_a_transaction_that_writes_one(
    database_factory: Callable[..., BatonDatabase],
) -> None:
    database = database_factory("baton_revision_0083_locks", BEFORE)

    returncode, output, version, claims, kept, rewritten = database.run(read_claims_while_the_revision_waits(database))

    assert returncode == 0, output
    assert (version, claims, kept, rewritten) == ("0083", 1, None, False)
