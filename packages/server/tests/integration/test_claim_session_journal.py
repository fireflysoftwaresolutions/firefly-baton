"""A claim a device token makes for one of its member's sessions, on PostgreSQL 17 with row-level security: the
claim service on coordination's and the journal's repositories (claims.md P1, the holder rule of createClaim).

What the unit tests cannot show: the journal row carries the session the claim is for, so ``listJournalEntries``
filtered by that session (``journal_entries.session_id``) finds the grant, although the token that asked is bound
to no session, and it names the agent that session runs, read from its sessions row.
"""

from __future__ import annotations

import dataclasses
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.coordination.application.claims import ClaimService, ClaimSpec
from baton_server.coordination.domain.claims import ResourceKind
from baton_server.coordination.domain.scope import Outcome
from baton_server.execution.adapters.persistence.execution import SqlSessions
from baton_server.identity.domain.tokens import TokenKind
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.journal.application.api import Journal
from baton_server.journal.application.ports import EntryQuery
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.test_replay_after_outage import OneProject, another_members_session
from packages.server.tests.integration.units import in_unit, slice_of


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    beans = (ClaimRepository, SqlSessions, JournalRepository, ChainRepository, TextRepository)
    async with slice_of(baton, *beans, pool_size=4) as started:
        yield started


def claim_service(org: Any) -> ClaimService:
    clock = PostgresDatabaseClock()
    texts = TextRepository()
    journal = Journal(JournalRepository(), clock, reader=ChainRepository(), texts=texts, text_writer=texts)
    repository = ClaimRepository()
    projects = OneProject(org.project_id, org.source_id)
    return ClaimService(repository, repository, SqlSessions(), projects, journal, FactBus(), clock)


async def test_a_claim_a_device_token_makes_for_its_members_session_is_in_that_sessions_journal(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    hook = await another_members_session(baton, organization)  # Ben's Codex session, live in the project
    session = hook.session_id
    assert session is not None
    device = dataclasses.replace(  # Ben's device token: his member, bound to no session and to no agent
        hook, session_id=None, agent_id=None, trust=TrustLevel.DEVICE_CLI, token_kind=TokenKind.DEVICE.value
    )
    settings = TransactionSettings(organization.id, device.member_id, "claim-session-journal")
    claims = claim_service(organization)
    spec = ClaimSpec(
        kind=ResourceKind.PATH, source_id=organization.source_id, patterns=("reports/q3/**",), session_id=session
    )

    result = await in_unit(settings, lambda: claims.request(device, spec))

    assert (result.outcome, result.claim.holder.session_id) == (Outcome.GRANT, session)
    query = EntryQuery(session_id=session, type_prefixes=("claim.",))
    page = await in_unit(
        settings,
        lambda: ChainRepository().entries(organization.id, query, PageRequest(limit=50)),
        read_only=True,
    )
    found = [(entry.type, entry.subject_id, entry.attribution.trust) for entry in page.items]
    assert found == [("claim.granted", str(result.claim.id), TrustLevel.DEVICE_CLI)]
    async with baton.transaction("baton_app", organization.id) as connection:
        runs = await connection.fetchval(
            "SELECT agent_id FROM baton.sessions WHERE org_id = $1 AND id = $2", organization.id, session
        )
    assert runs is not None
    assert page.items[0].attribution.agent_id == runs, "the trace names the agent the session runs"
