"""Ending a device token and replaying a rotation, through the token service on PostgreSQL 17 (ADR 0009, C-BE-11,
D54).

- Logging out of a device's live token ends the grace of the token it was rotated from: the stored parent is
  revoked for the logout at once, its rotation time kept, instead of signing in for the rest of its ten minutes.
- Replays of one rotation under one key link each token they issue from the one they revoke, so only the newest
  is live; the conditional successor write accepts each link on the database.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import secrets
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.identity.adapters.persistence.identity import SqlTokens
from baton_server.identity.application.tokens import TokenService
from baton_server.identity.domain.tokens import RevocationReason, Token, TokenKind, TokenState
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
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

ROTATED_AT = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)
LATER = ROTATED_AT + dt.timedelta(minutes=1)  # nine minutes of the parent's grace left


@pytest.fixture
async def identity(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlTokens, JournalRepository, ChainRepository, TextRepository, pool_size=2) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "identity")


def service() -> TokenService:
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
        FixedClock(LATER),
    )


def device_principal(org: Any, token: Token) -> Principal:
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=token.scopes,
        trust=TrustLevel.DEVICE_CLI,
        surface=Surface.LOCAL,
        member_id=org.member_id,
        device_id=org.device_id,
        token_id=token.id,
        token_kind=TokenKind.DEVICE.value,
        org_role=OrgRole.MEMBER,
    )


async def rotated_family(tokens: SqlTokens, org: Any) -> tuple[Token, Token]:
    """A device token rotated at ``ROTATED_AT`` (in its grace until ten minutes later) and its live successor."""
    parent = Token(
        org.id,
        uuid.uuid4(),
        TokenKind.DEVICE,
        hashlib.sha256(secrets.token_bytes(16)).digest(),
        frozenset({Scope.READ, Scope.CLAIMS}),
        ROTATED_AT - dt.timedelta(days=2),
        ROTATED_AT + dt.timedelta(days=88),
        subject_member_id=org.member_id,
        device_id=org.device_id,
    )
    successor, _ = parent.rotate(ROTATED_AT, uuid.uuid4(), hashlib.sha256(secrets.token_bytes(16)).digest())

    async def write() -> None:
        await tokens.add(dataclasses.replace(parent, successor_token_id=None, revoked_at=None, grace_until=None))
        await tokens.save(parent)
        await tokens.add(successor)

    await in_unit(settings(org), write)
    return parent, successor


async def stored(tokens: SqlTokens, org: Any, token_id: uuid.UUID) -> Token:
    token = await in_unit(settings(org), lambda: tokens.get(org.id, token_id), read_only=True)
    assert token is not None
    return token


async def test_logging_out_of_a_device_ends_the_grace_of_the_token_it_was_rotated_from(
    identity: Any, organization: Any
) -> None:
    tokens = SqlTokens()
    parent, successor = await rotated_family(tokens, organization)
    assert (await stored(tokens, organization, parent.id)).usable_at(LATER) is TokenState.IN_GRACE

    await in_unit(
        settings(organization),
        lambda: service().revoke(
            device_principal(organization, successor),
            successor.id,
            reason="logging out of the laptop",
            compromised=False,
            usable_from=None,
        ),
    )

    old = await stored(tokens, organization, parent.id)
    assert old.usable_at(LATER) is TokenState.REVOKED
    assert (old.revoked_reason, old.grace_until, old.revoked_at) == (RevocationReason.LOGOUT, None, ROTATED_AT)
    current = await stored(tokens, organization, successor.id)
    assert (current.revoked_reason, current.revoked_at) == (RevocationReason.LOGOUT, LATER)


async def test_replays_of_one_rotation_leave_only_the_newest_token_live(identity: Any, organization: Any) -> None:
    tokens = SqlTokens()
    parent, first = await rotated_family(tokens, organization)
    caller = device_principal(organization, parent)

    replays = [await in_unit(settings(organization), lambda: service().reissue(caller, first.id)) for _ in range(3)]

    issued = [first.id, *(replay.token.id for replay in replays)]
    rows = [await stored(tokens, organization, token_id) for token_id in issued]
    assert [row.id for row in rows if row.usable_at(LATER) is TokenState.ACTIVE] == [issued[-1]]
    assert [row.successor_token_id for row in rows] == [*issued[1:], None]  # each replay linked from the one before
    assert (await stored(tokens, organization, parent.id)).usable_at(LATER) is TokenState.IN_GRACE
