"""A compromise reported twice, through the token service on PostgreSQL 17 (EC-13).

A copy of a device token reports its own compromise first, as usable only from then on. The token's member, in a
console sign-in minutes old, reports the period again: both ``token.compromise_reported`` entries are in the
journal, the second with the member's reason in the text store, and the revocation stays as the first report left
it.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import secrets
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_protocol.canonical import format_time
from baton_server.identity.adapters.persistence.identity import SqlTokens
from baton_server.identity.application.tokens import TokenService
from baton_server.identity.domain.tokens import RevocationReason, Token, TokenKind
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.test_token_revocation_grace import device_principal, settings, stored
from packages.server.tests.integration.units import in_unit, slice_of
from packages.server.tests.unit.identity.fakes import (
    Delegations,
    Devices,
    MemoryIdentity,
    Notifier,
    Organizations,
    ServiceAccounts,
)
from packages.server.tests.unit.shared.clock import FixedClock

ISSUED = dt.datetime(2026, 12, 20, 9, 0, tzinfo=dt.UTC)
COPIED = ISSUED + dt.timedelta(hours=3)
REPORTED = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)
CORRECTED = REPORTED + dt.timedelta(hours=2)
REASON = "it was copied the evening it was issued"


@pytest.fixture
async def identity(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlTokens, JournalRepository, ChainRepository, TextRepository, pool_size=2) as context:
        yield context


def service(now: dt.datetime) -> TokenService:
    state = MemoryIdentity()
    texts = TextRepository()
    journal = Journal(
        JournalRepository(), PostgresDatabaseClock(), reader=ChainRepository(), texts=texts, text_writer=texts
    )
    return TokenService(
        SqlTokens(),
        Devices(state),
        Organizations(state),
        ServiceAccounts(state),
        Delegations(),
        Notifier(state),
        journal,
        FactBus(),
        FixedClock(now),
    )


def console_principal(org: Any, signed_in: dt.datetime) -> Principal:
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=org.member_id,
        console_session_id=uuid.uuid4(),
        org_role=OrgRole.MEMBER,
        step_up_until=signed_in + dt.timedelta(minutes=15),
    )


async def reports(baton: Any, org: Any) -> list[tuple[dict[str, Any], list[str]]]:
    """Each ``token.compromise_reported`` of ``org`` in order, with the texts it references as stored."""
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT payload, text_refs FROM baton.journal_entries "
            "WHERE org_id = $1 AND type = 'token.compromise_reported' ORDER BY recorded_at, seq",
            org.id,
        )
        found: list[tuple[dict[str, Any], list[str]]] = []
        for row in rows:
            refs = json.loads(row["text_refs"]) if isinstance(row["text_refs"], str) else row["text_refs"]
            bodies = [
                await connection.fetchval(
                    "SELECT body FROM baton.texts WHERE org_id = $1 AND id = $2", org.id, uuid.UUID(ref["text_id"])
                )
                for ref in refs
            ]
            payload = json.loads(row["payload"]) if isinstance(row["payload"], str) else dict(row["payload"])
            found.append((payload, bodies))
    return found


async def test_the_member_reports_again_the_period_a_stolen_token_reported_for_itself(
    identity: Any, organization: Any, baton: Any
) -> None:
    tokens = SqlTokens()
    token = Token(
        organization.id,
        uuid.uuid4(),
        TokenKind.DEVICE,
        hashlib.sha256(secrets.token_bytes(16)).digest(),
        frozenset({Scope.READ, Scope.CLAIMS}),
        ISSUED,
        ISSUED + dt.timedelta(days=90),
        subject_member_id=organization.member_id,
        device_id=organization.device_id,
    )
    await in_unit(settings(organization), lambda: tokens.add(token))
    await in_unit(
        settings(organization),
        lambda: service(REPORTED).revoke(
            device_principal(organization, token),
            token.id,
            reason="nothing to see here",
            compromised=True,
            usable_from=REPORTED,
        ),
    )

    await in_unit(
        settings(organization),
        lambda: service(CORRECTED).revoke(
            console_principal(organization, CORRECTED - dt.timedelta(minutes=5)),
            token.id,
            reason=REASON,
            compromised=True,
            usable_from=COPIED,
        ),
    )

    (first, _), (second, texts) = await reports(baton, organization)
    assert (first["usable_from"], first["usable_until"]) == (format_time(REPORTED), format_time(REPORTED))
    assert (second["usable_from"], second["usable_until"]) == (format_time(COPIED), format_time(REPORTED))
    assert texts == [REASON]
    kept = await stored(tokens, organization, token.id)
    assert (kept.revoked_reason, kept.revoked_at) == (RevocationReason.COMPROMISED, REPORTED)
