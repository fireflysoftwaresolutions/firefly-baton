"""A session start and the revocation of its device at the same moment, on PostgreSQL 17 through the served
application's own services, each in its own unit and connection (ADR 0052 decision 1, ADR 0024).

Ana's laptop starts a session with its device token, and the start is held after it read the device, before the
session's row is written. Meanwhile Ana revokes the laptop. A revocation that read the device's live sessions before
the start committed would leave the new session live, with a fresh session token, on a revoked device. The device's
row is where they queue: the start reads it ``FOR SHARE`` and the revocation locks it ``FOR UPDATE`` before it revokes
the tokens and ends the sessions, so it waits for the start and ends the session it started.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from baton_server.execution.adapters.persistence.execution import SqlSessions
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.identity.application.devices import DeviceService
from baton_server.identity.domain.tokens import TokenKind
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.integration.conftest import Organization, create_organization
from packages.server.tests.integration.test_erasure_reactivation_race import WAIT, blocked_or_done
from packages.server.tests.mcp.conftest import Running, application, port  # noqa: F401 - the MCP suite's fixtures

pytestmark = pytest.mark.asyncio(loop_scope="module")


def laptop(org: Organization) -> Principal:
    """Ana's device token, as the hook's session start presents it."""
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK}),
        trust=TrustLevel.DEVICE_HOOK,
        surface=Surface.LOCAL,
        member_id=org.member_id,
        device_id=org.device_id,
        token_kind=TokenKind.DEVICE.value,
        org_role=OrgRole.ADMIN,
    )


def console(org: Organization) -> Principal:
    """Ana in the console: her own device needs no fresh sign-in to revoke."""
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=org.member_id,
        console_session_id=uuid.uuid4(),
        org_role=OrgRole.ADMIN,
    )


@contextmanager
def held_before_the_session_is_written(
    sessions: SqlSessions, held: asyncio.Event, release: asyncio.Event
) -> Iterator[None]:
    """The next session written waits, once, until ``release``: the start has read its device and holds what it
    locked, and has written nothing yet."""
    add = sessions.add

    async def waiting(*args: Any, **kwargs: Any) -> Any:
        sessions.add = add
        held.set()
        await asyncio.wait_for(release.wait(), WAIT)
        return await add(*args, **kwargs)

    sessions.add = waiting
    try:
        yield
    finally:
        sessions.add = add


async def test_a_session_started_while_its_device_is_revoked_is_ended_by_the_revocation(
    baton: Any,
    application: Running,  # noqa: F811 - the MCP suite's fixture
) -> None:
    org = await create_organization(baton)
    sessions, devices = application.bean(SessionService), application.bean(DeviceService)

    async def in_unit(work: Callable[[], Awaitable[Any]]) -> Any:
        return await application.in_unit(org.id, org.member_id, work)

    start = SessionStartRequest(host_kind="claude-code", host_session_id=uuid.uuid4().hex)
    held, release = asyncio.Event(), asyncio.Event()
    with held_before_the_session_is_written(application.bean(SqlSessions), held, release):
        starting = asyncio.create_task(in_unit(lambda: sessions.start(laptop(org), start)))
        revoking: asyncio.Task[Any] | None = None
        try:
            await asyncio.wait_for(held.wait(), WAIT)
            revoking = asyncio.create_task(
                in_unit(lambda: devices.revoke(console(org), org.device_id, lost=False, reason="I gave it back"))
            )
            await blocked_or_done(baton, revoking)
        finally:
            release.set()
        started = await asyncio.wait_for(starting, WAIT)
        await asyncio.wait_for(revoking, WAIT)

    async with baton.connect() as superuser:
        state = await superuser.fetchval(
            "SELECT state FROM baton.sessions WHERE org_id = $1 AND id = $2", org.id, started.session.id
        )
        live_tokens = await superuser.fetchval(
            "SELECT count(*) FROM baton.tokens WHERE org_id = $1 AND session_id = $2 AND revoked_at IS NULL",
            org.id,
            started.session.id,
        )
    assert (state, live_tokens) == ("ended", 0), "the revocation waited for the start and ended its session"
