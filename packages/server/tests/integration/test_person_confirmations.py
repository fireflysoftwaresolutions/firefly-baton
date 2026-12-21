"""Person confirmations on the real schema (ADR 0047, D169): a device token's person-only write waits for its
person's approval. A confirmation is decided once and used once, expires by the database's clock, is counted per
member under the member row's lock, stays inside its organization, and is cleaned up a day after it expired.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import uuid
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import pytest
from pyfly.context import ApplicationContext

from baton_server.identity.adapters.persistence.confirmations import (
    ConfirmationState,
    PersonConfirmation,
    SqlPersonConfirmations,
)
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.maintenance import MaintenanceJobs
from packages.server.tests.integration.units import in_unit, slice_of

confirmations = SqlPersonConfirmations()


@pytest.fixture
async def identity(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlPersonConfirmations, MaintenanceJobs, pool_size=4) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "identity")


async def run(org: Any, work: Any) -> Any:
    return await in_unit(settings(org), work)


async def summary(baton: Any, org: Any) -> uuid.UUID:
    text_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
            "VALUES ($1, $2, 'summary', $3, 'Change the board limits of Field survey', $4, $5)",
            org.id,
            text_id,
            org.member_id,
            b"s" * 16,
            hashlib.sha256(b"summary").digest(),
        )
    return text_id


async def asked(baton: Any, org: Any, *, expires_in: dt.timedelta = dt.timedelta(minutes=5)) -> PersonConfirmation:
    """A pending confirmation of the organization's person, for its device, stored."""
    async with baton.connect() as connection:
        now = await connection.fetchval("SELECT now()")
    made = PersonConfirmation(
        org_id=org.id,
        id=uuid.uuid4(),
        member_id=org.member_id,
        device_id=org.device_id,
        operation="putBoardLimits",
        method="PUT",
        path=f"/v1/projects/{org.project_id}/board/limits",
        query_sha256=hashlib.sha256(b"scope=project").digest(),
        body_sha256=hashlib.sha256(b'{"columns":[]}').digest(),
        summary_text_id=await summary(baton, org),
        expires_at=now + expires_in,
    )
    await run(org, lambda: confirmations.add(made))
    return made


async def test_a_confirmation_is_decided_once_and_used_once(baton: Any, identity: Any, organization: Any) -> None:
    made = await asked(baton, organization)
    stored = await run(organization, lambda: confirmations.get(organization.id, made.id))
    assert stored is not None
    assert (stored.state, stored.query_sha256, stored.body_sha256, stored.decided_at) == (
        ConfirmationState.PENDING,
        made.query_sha256,
        made.body_sha256,
        None,
    )
    assert await run(organization, lambda: confirmations.use(organization.id, made.id)) is False  # not approved yet
    approved = await run(organization, lambda: confirmations.decide(organization.id, made.id, approved=True))
    assert approved is not None
    assert approved.state is ConfirmationState.APPROVED
    assert approved.decided_at is not None
    assert await run(organization, lambda: confirmations.decide(organization.id, made.id, approved=False)) is None
    assert await run(organization, lambda: confirmations.use(organization.id, made.id)) is True
    assert await run(organization, lambda: confirmations.use(organization.id, made.id)) is False  # one request only
    used = await run(organization, lambda: confirmations.get(organization.id, made.id))
    assert used is not None
    assert (used.state, used.used_at is not None) == (ConfirmationState.USED, True)


async def test_an_expired_confirmation_is_neither_decided_nor_used(
    baton: Any, identity: Any, organization: Any
) -> None:
    lapsed = await asked(baton, organization, expires_in=dt.timedelta(seconds=-1))
    assert await run(organization, lambda: confirmations.decide(organization.id, lapsed.id, approved=True)) is None
    approved = await asked(baton, organization)
    await run(organization, lambda: confirmations.decide(organization.id, approved.id, approved=True))
    async with baton.transaction("baton_app", organization.id) as connection:  # five minutes pass
        await connection.execute(
            "UPDATE baton.person_confirmations SET expires_at = now() - interval '1 second' WHERE id = $1",
            approved.id,
        )
    assert await run(organization, lambda: confirmations.use(organization.id, approved.id)) is False


async def test_a_members_pending_confirmations_are_counted_and_listed_without_the_expired_or_decided(
    baton: Any, identity: Any, organization: Any
) -> None:
    first, second = await asked(baton, organization), await asked(baton, organization)
    await asked(baton, organization, expires_in=dt.timedelta(seconds=-1))
    decided = await asked(baton, organization)
    await run(organization, lambda: confirmations.decide(organization.id, decided.id, approved=False))
    assert await run(organization, lambda: confirmations.count_pending(organization.id, organization.member_id)) == 2
    pending = await run(organization, lambda: confirmations.pending_of(organization.id, organization.member_id))
    assert [confirmation.id for confirmation in pending] == [first.id, second.id]


async def blocked_on_a_row(baton: Any) -> None:
    """Return once some transaction of this database waits for a lock (a row's: its holder's transaction id), each
    poll one round trip."""
    async with baton.connect() as observer:
        for _ in range(5000):
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
            ):
                return
    raise AssertionError("no transaction ever waited for the member row")


async def test_two_counts_of_one_members_confirmations_take_turns_on_the_member_row(
    baton: Any, identity: Any, organization: Any
) -> None:
    order: list[str] = []
    counted = asyncio.Event()
    release = asyncio.Event()

    async def first() -> None:
        await confirmations.count_pending(organization.id, organization.member_id)
        order.append("first counted")
        counted.set()
        await release.wait()
        order.append("first ends")

    async def second() -> None:
        await counted.wait()
        waiter = asyncio.ensure_future(
            run(organization, lambda: confirmations.count_pending(organization.id, organization.member_id))
        )
        await blocked_on_a_row(baton)  # the second count waits on the member row's lock
        order.append("second waits")
        release.set()
        await waiter
        order.append("second counted")

    await asyncio.gather(run(organization, first), second())
    assert order == ["first counted", "second waits", "first ends", "second counted"]


async def test_another_organization_never_sees_a_confirmation(
    baton: Any, identity: Any, organization: Any, other_organization: Any
) -> None:
    made = await asked(baton, organization)
    assert await run(other_organization, lambda: confirmations.get(other_organization.id, made.id)) is None
    assert await run(other_organization, lambda: confirmations.get(organization.id, made.id)) is None
    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
        async with baton.transaction("baton_app", other_organization.id) as connection:
            await connection.execute(
                "INSERT INTO baton.person_confirmations (org_id, id, member_id, device_id, operation, method, path, "
                "query_sha256, body_sha256, summary_text_id, expires_at) VALUES ($1, $2, $3, $4, 'putBoardLimits', "
                "'PUT', '/v1/x', $5, $5, $6, now() + interval '5 minutes')",
                organization.id,
                uuid.uuid4(),
                organization.member_id,
                organization.device_id,
                bytes(32),
                made.summary_text_id,
            )


async def test_the_cleanup_removes_confirmations_a_day_after_they_expired(
    baton: Any, identity: ApplicationContext, organization: Any
) -> None:
    kept = await asked(baton, organization, expires_in=dt.timedelta(hours=-23))
    removed = await asked(baton, organization, expires_in=dt.timedelta(hours=-25))
    await identity.get_bean(MaintenanceJobs).remove_expired_rows()
    assert await run(organization, lambda: confirmations.get(organization.id, kept.id)) is not None
    assert await run(organization, lambda: confirmations.get(organization.id, removed.id)) is None
