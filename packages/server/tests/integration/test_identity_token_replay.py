"""A replayed token call issues again only what the first call could still issue, on PostgreSQL 17 (D54, D11).

A service account's ``createDelegatedToken`` replayed under its idempotency key after the member revoked the
delegation must not bring the delegation back: the revocation ended the token for good, so the replay answers 401
``token-revoked`` and stores no new token.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_protocol.problems import ProblemType
from baton_server.identity.adapters.persistence.identity import SqlDelegations, SqlServiceAccounts, SqlTokens
from baton_server.identity.application.tokens import TokenService
from baton_server.identity.domain.accounts import Delegation, ServiceAccount
from baton_server.identity.domain.tokens import RevocationReason, TokenKind, generate_token, new_token
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Unauthorized
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.units import in_unit, slice_of
from packages.server.tests.unit.identity.fakes import Devices, MemoryIdentity, Notifier, Organizations

NOW = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)


@pytest.fixture
async def identity(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(
        baton,
        SqlTokens,
        SqlDelegations,
        SqlServiceAccounts,
        JournalRepository,
        ChainRepository,
        TextRepository,
        pool_size=2,
    ) as context:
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
        SqlServiceAccounts(),
        SqlDelegations(),
        Notifier(state),
        journal,
        FactBus(),
        PostgresDatabaseClock(),
    )


def account_principal(org: Any, account_id: uuid.UUID) -> Principal:
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.SERVICE_ACCOUNT,
        scopes=frozenset({Scope.READ}),
        trust=TrustLevel.SERVICE,
        surface=Surface.API_TOKENS,
        service_account_id=account_id,
        org_role=OrgRole.MEMBER,
    )


async def granted_world(organization: Any) -> tuple[ServiceAccount, Delegation, Any]:
    """A service account with a live delegation from the organization's member and its delegated token."""
    account, _ = ServiceAccount.create(
        org_id=organization.id, account_id=uuid.uuid4(), name="ci-bot", created_by=organization.member_id, now=NOW
    )
    delegation = Delegation(
        org_id=organization.id,
        id=uuid.uuid4(),
        member_id=organization.member_id,
        service_account_id=account.id,
        scopes=frozenset({Scope.READ}),
        project_ids=frozenset({organization.project_id}),
        expires_at=NOW + dt.timedelta(days=29),
        created_at=NOW,
    )
    first = new_token(
        org_id=organization.id,
        token_id=uuid.uuid4(),
        secret=generate_token(TokenKind.DELEGATED),
        scopes=delegation.scopes,
        now=NOW,
        lifetime=dt.timedelta(days=30),
        subject_member_id=organization.member_id,
        actor_service_account_id=account.id,
        delegation_id=delegation.id,
        project_ids=delegation.project_ids,
    )

    async def granted() -> None:
        await SqlServiceAccounts().add(account)
        await SqlDelegations().add(delegation)
        await SqlTokens().add(first)

    await in_unit(settings(organization), granted)
    return account, delegation, first


async def revoke_delegation(organization: Any, delegation: Delegation) -> None:
    """What revokeDelegation does for its own member, in its order: the delegation's row first, then its tokens."""
    await SqlDelegations().revoke(organization.id, delegation.id, NOW)
    await SqlTokens().revoke_where(organization.id, NOW, RevocationReason.LOGOUT, delegation_id=delegation.id)


async def another_waits_on_a_lock(baton: Any) -> None:
    """Until another session of the test database waits on a row lock (at most 10 seconds)."""
    async with baton.connect() as connection:
        for _ in range(200):
            waiting = await connection.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()"
            )
            if waiting:
                return
            await asyncio.sleep(0.05)
    raise AssertionError("no session waited on a lock")


async def live_tokens(baton: Any, organization: Any, delegation: Delegation) -> list[str | None]:
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        rows = await connection.fetch(
            "SELECT revoked_reason FROM baton.tokens WHERE delegation_id = $1 ORDER BY created_at", delegation.id
        )
    return [row["revoked_reason"] for row in rows]


async def test_a_replay_that_waits_for_a_revocation_of_the_delegation_issues_nothing(
    baton: Any, identity: Any, organization: Any
) -> None:
    """The revocation holds the delegation's row; the replay's FOR SHARE read waits, then sees it revoked."""
    account, delegation, first = await granted_world(organization)

    async def revoking() -> None:
        await revoke_delegation(organization, delegation)
        await another_waits_on_a_lock(baton)

    async def replaying() -> Any:
        return await service().reissue(account_principal(organization, account.id), first.id)

    revoked, replayed = await asyncio.gather(
        in_unit(settings(organization), revoking),
        in_unit(settings(organization), replaying, retried=False),
        return_exceptions=True,
    )

    assert revoked is None
    assert isinstance(replayed, Unauthorized)
    assert replayed.slug == ProblemType.TOKEN_REVOKED
    assert await live_tokens(baton, organization, delegation) == [RevocationReason.LOGOUT.value]


async def test_a_revocation_that_waits_for_a_replay_revokes_the_token_the_replay_issued(
    baton: Any, identity: Any, organization: Any
) -> None:
    """The replay holds the delegation's row FOR SHARE; the revocation's update waits, then its tokens statement
    sees the successor the replay committed and revokes it too."""
    account, delegation, first = await granted_world(organization)
    replay_done = asyncio.Event()

    async def replaying() -> Any:
        again = await service().reissue(account_principal(organization, account.id), first.id)
        replay_done.set()
        await another_waits_on_a_lock(baton)
        return again

    async def revoking() -> None:
        await replay_done.wait()
        await revoke_delegation(organization, delegation)

    replayed, revoked = await asyncio.gather(
        in_unit(settings(organization), replaying, retried=False),
        in_unit(settings(organization), revoking),
        return_exceptions=True,
    )

    assert revoked is None
    assert not isinstance(replayed, BaseException)
    assert await live_tokens(baton, organization, delegation) == [
        RevocationReason.REISSUED.value,
        RevocationReason.LOGOUT.value,
    ]


async def test_replaying_a_delegated_token_call_after_the_delegation_was_revoked_issues_nothing(
    baton: Any, identity: Any, organization: Any
) -> None:
    account, _ = ServiceAccount.create(
        org_id=organization.id, account_id=uuid.uuid4(), name="ci-bot", created_by=organization.member_id, now=NOW
    )
    delegation = Delegation(
        org_id=organization.id,
        id=uuid.uuid4(),
        member_id=organization.member_id,
        service_account_id=account.id,
        scopes=frozenset({Scope.READ}),
        project_ids=frozenset({organization.project_id}),
        expires_at=NOW + dt.timedelta(days=29),
        created_at=NOW,
    )
    first = new_token(
        org_id=organization.id,
        token_id=uuid.uuid4(),
        secret=generate_token(TokenKind.DELEGATED),
        scopes=delegation.scopes,
        now=NOW,
        lifetime=dt.timedelta(days=30),
        subject_member_id=organization.member_id,
        actor_service_account_id=account.id,
        delegation_id=delegation.id,
        project_ids=delegation.project_ids,
    )
    tokens, delegations = SqlTokens(), SqlDelegations()

    async def granted() -> None:
        await SqlServiceAccounts().add(account)
        await delegations.add(delegation)
        await tokens.add(first)

    async def revoked_by_the_member() -> None:
        # What revokeDelegation does for its own member: the delegation and its tokens end together.
        await delegations.revoke(organization.id, delegation.id, NOW)
        await tokens.revoke_where(organization.id, NOW, RevocationReason.LOGOUT, delegation_id=delegation.id)

    await in_unit(settings(organization), granted)
    await in_unit(settings(organization), revoked_by_the_member)

    with pytest.raises(Unauthorized) as refused:
        await in_unit(
            settings(organization), lambda: service().reissue(account_principal(organization, account.id), first.id)
        )

    assert refused.value.slug == ProblemType.TOKEN_REVOKED
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        count = await connection.fetchval("SELECT count(*) FROM baton.tokens WHERE delegation_id = $1", delegation.id)
        reason = await connection.fetchval("SELECT revoked_reason FROM baton.tokens WHERE id = $1", first.id)
    assert (count, reason) == (1, RevocationReason.LOGOUT.value)


def member_principal(org: Any, token: Any | None = None) -> Principal:
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ}),
        trust=TrustLevel.DEVICE_CLI,
        surface=Surface.LOCAL,
        member_id=org.member_id,
        device_id=org.device_id,
        org_role=OrgRole.MEMBER,
        token_id=token.id if token is not None else None,
        token_kind=token.kind.value if token is not None else None,
    )


async def stored_token(organization: Any, kind: TokenKind, session_id: uuid.UUID | None = None) -> Any:
    token = new_token(
        org_id=organization.id,
        token_id=uuid.uuid4(),
        secret=generate_token(kind),
        scopes=frozenset({Scope.READ}),
        now=dt.datetime.now(dt.UTC),
        lifetime=dt.timedelta(hours=12),
        subject_member_id=organization.member_id,
        device_id=organization.device_id,
        session_id=session_id,
    )
    await in_unit(settings(organization), lambda: SqlTokens().add(token))
    return token


async def live_work_session(baton: Any, organization: Any) -> uuid.UUID:
    session_id = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, host_kind, liveness, trust, "
            "lease_end) VALUES ($1, $2, $3, $4, $5, 'claude-code', 'heartbeat', 'device_hook', "
            "now() + interval '1 hour')",
            organization.id,
            session_id,
            organization.member_id,
            organization.agent_id,
            organization.device_id,
        )
    return session_id


_TOKENS_OF = {
    "session_id": "SELECT revoked_reason FROM baton.tokens WHERE session_id = $1 ORDER BY created_at, id",
    "device_id": "SELECT revoked_reason FROM baton.tokens WHERE device_id = $1 ORDER BY created_at, id",
}


async def tokens_where(baton: Any, organization: Any, column: str, value: uuid.UUID) -> list[str | None]:
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        rows = await connection.fetch(_TOKENS_OF[column], value)
    return [row["revoked_reason"] for row in rows]


async def test_a_session_token_replay_that_waits_for_the_session_end_issues_nothing(
    baton: Any, identity: Any, organization: Any
) -> None:
    """The end holds the session's row and revoked its token; the replay's lock waits, then sees the end."""
    session_id = await live_work_session(baton, organization)
    first = await stored_token(organization, TokenKind.SESSION, session_id)

    async def ending() -> None:
        await service().revoke_for_session(organization.id, session_id)
        await another_waits_on_a_lock(baton)

    ended, replayed = await asyncio.gather(
        in_unit(settings(organization), ending),
        in_unit(
            settings(organization),
            lambda: service().reissue(member_principal(organization), first.id),
            retried=False,
        ),
        return_exceptions=True,
    )

    assert ended is None
    assert isinstance(replayed, Unauthorized)
    assert replayed.slug == ProblemType.TOKEN_REVOKED
    assert await tokens_where(baton, organization, "session_id", session_id) == [RevocationReason.SESSION_ENDED.value]


async def test_a_session_end_that_waits_for_a_replay_revokes_the_token_the_replay_issued(
    baton: Any, identity: Any, organization: Any
) -> None:
    """The replay holds the session's row FOR SHARE; the end waits for it, then revokes the successor it committed."""
    session_id = await live_work_session(baton, organization)
    first = await stored_token(organization, TokenKind.SESSION, session_id)
    replay_done = asyncio.Event()

    async def replaying() -> Any:
        again = await service().reissue(member_principal(organization), first.id)
        replay_done.set()
        await another_waits_on_a_lock(baton)
        return again

    async def ending() -> int:
        await replay_done.wait()
        return await service().revoke_for_session(organization.id, session_id)

    replayed, ended = await asyncio.gather(
        in_unit(settings(organization), replaying, retried=False),
        in_unit(settings(organization), ending),
        return_exceptions=True,
    )

    assert not isinstance(replayed, BaseException)
    assert ended == 1
    assert await tokens_where(baton, organization, "session_id", session_id) == [
        RevocationReason.REISSUED.value,
        RevocationReason.SESSION_ENDED.value,
    ]


async def test_a_rotation_that_waits_for_a_logout_answers_token_revoked_and_issues_nothing(
    baton: Any, identity: Any, organization: Any
) -> None:
    """The logout holds the device token's row; the rotation's conditional write waits, finds it revoked, and
    answers 401 ``token-revoked`` instead of storing a live successor."""
    current = await stored_token(organization, TokenKind.DEVICE)

    async def logging_out() -> None:
        await SqlTokens().revoke_where(organization.id, NOW, RevocationReason.LOGOUT, device_id=organization.device_id)
        await another_waits_on_a_lock(baton)

    logged_out, rotated = await asyncio.gather(
        in_unit(settings(organization), logging_out),
        in_unit(
            settings(organization),
            lambda: service().rotate_current(member_principal(organization, current)),
            retried=False,
        ),
        return_exceptions=True,
    )

    assert logged_out is None
    assert isinstance(rotated, Unauthorized)
    assert rotated.slug == ProblemType.TOKEN_REVOKED
    assert await tokens_where(baton, organization, "device_id", organization.device_id) == [
        RevocationReason.LOGOUT.value
    ]
