"""A device token's rotation and its family's revocation on PostgreSQL 17 (C-BE-11, ADR 0009, AB-13).

- Rotations of one token racing each other write one successor: every unit reads the parent before any writes,
  the later writes wait for the earlier one's row lock and find its successor, and raise the reuse a second
  rotation in sequence raises (the caller then revokes the family).
- A revocation ends the grace of a rotated token still in it: a copied parent stops working with its family,
  device or member, not ten minutes later.
"""

from __future__ import annotations

import asyncio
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
from baton_server.identity.domain.tokens import (
    RevocationReason,
    Token,
    TokenKind,
    TokenReuseDetected,
    TokenState,
)
from baton_server.shared.kernel.principal import Scope
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.units import in_unit, slice_of

T0 = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)
RACERS = 4


@pytest.fixture
async def identity(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlTokens, pool_size=RACERS + 1) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "identity")


def device_token(org: Any) -> Token:
    return Token(
        org.id,
        uuid.uuid4(),
        TokenKind.DEVICE,
        hashlib.sha256(secrets.token_bytes(16)).digest(),
        frozenset({Scope.READ, Scope.CLAIMS}),
        T0,
        T0 + dt.timedelta(days=90),
        subject_member_id=org.member_id,
        device_id=org.device_id,
    )


def new_hash() -> bytes:
    return hashlib.sha256(secrets.token_bytes(16)).digest()


async def test_racing_rotations_of_one_token_write_one_successor(identity: Any, organization: Any) -> None:
    tokens = SqlTokens()
    parent = device_token(organization)
    await in_unit(settings(organization), lambda: tokens.add(parent))
    everyone_read = asyncio.Barrier(RACERS)

    async def rotate() -> uuid.UUID:
        current = await tokens.get(organization.id, parent.id)
        assert current is not None
        assert current.successor_token_id is None
        await everyone_read.wait()  # every unit has read the parent without a successor before any writes
        successor, _ = current.rotate(T0 + dt.timedelta(minutes=1), uuid.uuid4(), new_hash())
        await tokens.save(current)
        await tokens.add(successor)
        return successor.id

    outcomes = await asyncio.gather(
        *(in_unit(settings(organization), rotate, retried=False) for _ in range(RACERS)), return_exceptions=True
    )

    written = [outcome for outcome in outcomes if isinstance(outcome, uuid.UUID)]
    assert len(written) == 1
    assert all(isinstance(outcome, TokenReuseDetected) for outcome in outcomes if outcome not in written)
    stored = await in_unit(settings(organization), lambda: tokens.get(organization.id, parent.id))
    assert stored is not None
    assert stored.successor_token_id == written[0]
    successors = await in_unit(
        settings(organization), lambda: tokens.revoke_family(organization.id, parent.id, T0, RevocationReason.ADMIN)
    )
    assert {token.id for token in successors} == {parent.id, written[0]}  # nothing else was ever written


async def rotated_family(tokens: SqlTokens, organization: Any) -> tuple[Token, Token]:
    """A parent rotated at T0 (in grace until T0 + 10 minutes) and its live successor."""
    parent = device_token(organization)
    successor, _ = parent.rotate(T0, uuid.uuid4(), new_hash())

    async def write() -> None:
        await tokens.add(dataclasses.replace(parent, successor_token_id=None, revoked_at=None, grace_until=None))
        await tokens.save(parent)
        await tokens.add(successor)

    await in_unit(settings(organization), write)
    return parent, successor


async def test_revoking_a_family_ends_the_grace_of_its_rotated_parent(identity: Any, organization: Any) -> None:
    tokens = SqlTokens()
    parent, successor = await rotated_family(tokens, organization)
    at = T0 + dt.timedelta(minutes=1)

    revoked = await in_unit(
        settings(organization),
        lambda: tokens.revoke_family(organization.id, parent.family, at, RevocationReason.COMPROMISED),
    )

    assert {token.id for token in revoked} == {parent.id, successor.id}  # journaled and notified, the parent too
    stored = await in_unit(settings(organization), lambda: tokens.get(organization.id, parent.id))
    assert stored is not None
    assert (stored.revoked_reason, stored.grace_until, stored.revoked_at) == (RevocationReason.COMPROMISED, None, T0)
    assert stored.usable_at(at) is TokenState.REVOKED


async def test_revoking_a_device_ends_the_grace_of_its_rotated_tokens(identity: Any, organization: Any) -> None:
    tokens = SqlTokens()
    parent, _ = await rotated_family(tokens, organization)
    at = T0 + dt.timedelta(minutes=2)

    await in_unit(
        settings(organization),
        lambda: tokens.revoke_where(organization.id, at, RevocationReason.ADMIN, device_id=organization.device_id),
    )

    stored = await in_unit(settings(organization), lambda: tokens.get(organization.id, parent.id))
    assert stored is not None
    assert stored.usable_at(at) is TokenState.REVOKED


async def test_a_rotated_token_past_its_grace_keeps_its_rotation_record(identity: Any, organization: Any) -> None:
    tokens = SqlTokens()
    parent, successor = await rotated_family(tokens, organization)
    later = T0 + dt.timedelta(hours=1)

    revoked = await in_unit(
        settings(organization),
        lambda: tokens.revoke_family(organization.id, parent.family, later, RevocationReason.COMPROMISED),
    )

    assert [token.id for token in revoked] == [successor.id]
    stored = await in_unit(settings(organization), lambda: tokens.get(organization.id, parent.id))
    assert stored is not None
    assert stored.revoked_reason is RevocationReason.ROTATED
