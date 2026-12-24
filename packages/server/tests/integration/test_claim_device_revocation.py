"""A revoked device and the claims its sessions' proposed handoffs carry, on PostgreSQL 17 with row-level security:
the claim service on coordination's and the journal's repositories (R17.4, D323, claims.md P13).

What the unit tests cannot show: ``ClaimRepository.carried_of_device`` finds the carried claims of the device's
ended sessions through ``sessions.device_id`` and ``sessions.state``, and leaves those of its live sessions (their
own session end releases them, P13) and of the member's sessions on no device or another one; the release is
journaled with the revocation's reason.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.coordination.application.claims import ClaimService, ClaimSpec
from baton_server.coordination.domain.claims import ResourceKind
from baton_server.execution.adapters.persistence.execution import SqlSessions
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.test_board_repositories import item_in
from packages.server.tests.integration.test_claim_session_journal import claim_service
from packages.server.tests.integration.test_replay_after_outage import principal_of
from packages.server.tests.integration.units import in_unit, slice_of


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    beans = (ClaimRepository, SqlSessions, JournalRepository, ChainRepository, TextRepository)
    async with slice_of(baton, *beans, pool_size=4) as started:
        yield started


async def a_session(baton: Any, org: Any, *, device_id: uuid.UUID | None) -> uuid.UUID:
    session = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, source_id, host_kind, "
            "liveness, trust, lease_end) VALUES ($1, $2, $3, $4, $5, $6, $7, 'claude-code', 'heartbeat', "
            "'device_hook', now() + interval '1 hour')",
            org.id,
            session,
            org.member_id,
            org.agent_id,
            device_id,
            org.project_id,
            org.source_id,
        )
    return session


async def a_handoff(baton: Any, org: Any, session: uuid.UUID) -> uuid.UUID:
    handoff = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.handoffs (org_id, id, project_id, sender_kind, sender_session_id, sender_member_id, "
            "receiver_kind, receiver_member_id, context, expires_at) VALUES ($1, $2, $3, 'session', $4, $5, "
            "'next_session', $5, '{}'::jsonb, now() + interval '16 hours')",
            org.id,
            handoff,
            org.project_id,
            session,
            org.member_id,
        )
    return handoff


async def test_revoking_a_device_releases_what_its_ended_sessions_handoffs_carry_and_nothing_else(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    """AC-389 (in part: Raj granted, the handoff kept with its run and context, Cara's accept): Revoking a device
    releases the claims a pending handoff carries."""
    settings = TransactionSettings(organization.id, organization.member_id, "claim-device-revocation")
    claims: ClaimService = claim_service(organization)
    evening = await a_session(baton, organization, device_id=organization.device_id)  # Ana's laptop
    morning = await a_session(baton, organization, device_id=organization.device_id)  # the laptop, still live
    console = await a_session(baton, organization, device_id=None)  # the same member, on no device

    async def carried(session: uuid.UUID, pattern: str) -> tuple[uuid.UUID, uuid.UUID]:
        holder = principal_of(organization, organization.member_id, session_id=session)
        spec = ClaimSpec(kind=ResourceKind.PATH, source_id=organization.source_id, patterns=(pattern,))
        claim = (await in_unit(settings, lambda: claims.request(holder, spec))).claim.id
        handoff = await a_handoff(baton, organization, session)
        expires = dt.datetime.now(dt.UTC) + dt.timedelta(hours=16)
        await in_unit(settings, lambda: claims.carry(holder, [claim], handoff, expires))
        return claim, handoff

    laptops, laptops_handoff = await carried(evening, "src/api/**")
    consoles, _ = await carried(console, "docs/**")
    lives, _ = await carried(morning, "reports/**")
    async with baton.transaction("baton_app", organization.id) as connection:
        item = await item_in(connection, organization, organization.project_id, "in_progress")
    holder = principal_of(organization, organization.member_id, session_id=evening)
    lock = (
        await in_unit(
            settings, lambda: claims.lock_item(holder, item_id=item, project_id=organization.project_id, branch=None)
        )
    ).claim.id
    lock_handoff = await a_handoff(baton, organization, evening)
    expires = dt.datetime.now(dt.UTC) + dt.timedelta(hours=16)
    await in_unit(settings, lambda: claims.carry(holder, [lock], lock_handoff, expires))
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.sessions SET state = 'ended', ended_at = now(), end_reason = 'host_end', lease_end = now() "
            "WHERE org_id = $1 AND id = $2",
            organization.id,
            evening,
        )

    released = await in_unit(
        settings,
        lambda: claims.release_carried_of_device(
            organization.id, organization.device_id, lost=False, attribution=Attribution.system(organization.id)
        ),
    )

    assert released == 1
    async with baton.transaction("baton_app", organization.id) as connection:
        rows = await connection.fetch(
            "SELECT id, state, ended_reason, carried_by_handoff_id IS NOT NULL AS carried FROM baton.claims "
            "WHERE org_id = $1 AND id = ANY($2::uuid[])",
            organization.id,
            [laptops, consoles, lives, lock],
        )
        reasons = await connection.fetch(
            "SELECT payload->>'reason' AS reason, payload->>'device' AS device, payload->>'handoff' AS handoff "
            "FROM baton.journal_entries "
            "WHERE org_id = $1 AND type = 'claim.released' AND subject_id = $2",
            organization.id,
            str(laptops),
        )
    states = {row["id"]: (row["state"], row["ended_reason"], row["carried"]) for row in rows}
    # A released claim is carried by nothing: an accept of its handoff moves the rest only.
    assert states == {
        laptops: ("released", "device_lost", False),
        consoles: ("granted", None, True),
        lives: ("granted", None, True),  # left to the live session's own end, which counts it (P13)
        lock: ("granted", None, True),  # an item lock is its member's, whichever session started it (P12)
    }
    assert [(row["reason"], row["device"], row["handoff"]) for row in reasons] == [
        ("device_lost", str(organization.device_id), str(laptops_handoff))
    ]
