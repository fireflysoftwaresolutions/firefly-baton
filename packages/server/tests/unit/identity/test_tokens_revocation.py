"""A device token that ends takes the rotated tokens it came from with it, and a replayed token call leaves one
token live (ADR 0009, C-BE-11, D54).

- Logging out or an admin revoking a device's live token ends the grace of the token it replaced: without that,
  the old token keeps signing in for up to ten minutes after the device was logged out.
- Revoking an old token still in its grace ends that token only: the device's current token keeps working.
- Each replay of a token-issuing call under one key revokes the newest token issued under it, not the first one
  again, so repeating the call never leaves two tokens live.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.identity.domain.accounts import Delegation, ServiceAccount
from baton_server.identity.domain.events import DeviceCompromised
from baton_server.identity.domain.tokens import RevocationReason, Token, TokenKind, generate_token, new_token
from baton_server.shared.kernel.errors import Unauthorized
from baton_server.shared.kernel.principal import Scope, Surface
from packages.server.tests.unit.identity.test_identity_services import ANA, ORG, World
from packages.server.tests.unit.shared.clock import START


async def test_logging_out_a_rotated_device_token_ends_the_grace_of_the_token_it_replaced() -> None:
    world = World()
    old = await world.login()
    principal = await world.authenticator.authenticate_bearer(old, "r1")
    world.clock.advance(days=2)
    rotated = await world.token_service.rotate_current(principal)
    current = await world.authenticator.authenticate_bearer(rotated.secret, "r2")
    world.clock.advance(minutes=1)

    await world.token_service.revoke(
        current, rotated.token.id, reason="logging out of the laptop", compromised=False, usable_from=None
    )

    world.ticks += 10
    with pytest.raises(Unauthorized):
        await world.authenticator.authenticate_bearer(old, "r3")  # nine minutes of its grace were left
    reasons = {token.id: token.revoked_reason for token in world.state.tokens.values()}
    assert set(reasons.values()) == {RevocationReason.LOGOUT}  # a logout, not a compromise
    assert set(world.state.notified) == set(reasons)
    assert world.journaled().count("token.revoked") == 2
    assert not any(isinstance(fact, DeviceCompromised) for fact in world.published)


async def test_revoking_an_old_token_in_its_grace_leaves_the_current_token_working() -> None:
    world = World()
    old = await world.login()
    principal = await world.authenticator.authenticate_bearer(old, "r1")
    world.clock.advance(days=2)
    rotated = await world.token_service.rotate_current(principal)
    current = await world.authenticator.authenticate_bearer(rotated.secret, "r2")
    assert principal.token_id is not None

    await world.token_service.revoke(
        current, principal.token_id, reason="the old token was in a backup", compromised=False, usable_from=None
    )

    world.ticks += 10
    with pytest.raises(Unauthorized):
        await world.authenticator.authenticate_bearer(old, "r3")
    assert (await world.authenticator.authenticate_bearer(rotated.secret, "r4")).token_id == rotated.token.id


async def test_replaying_a_rotation_again_and_again_leaves_only_the_newest_token_live() -> None:
    world = World()
    old = await world.login()
    principal = await world.authenticator.authenticate_bearer(old, "r1")
    world.clock.advance(days=2)
    first = await world.token_service.rotate_current(principal)

    replays = [await world.token_service.reissue(principal, first.token.id) for _ in range(3)]

    issued = [first.token.id, *(replay.token.id for replay in replays)]
    live = [token_id for token_id in issued if world.state.tokens[token_id].revoked_at is None]
    assert live == [replays[-1].token.id]
    assert set(issued[:-1]) <= set(world.state.notified)
    for attempt, replay in enumerate(replays[:-1]):
        world.ticks += 10
        with pytest.raises(Unauthorized):
            await world.authenticator.authenticate_bearer(replay.secret, f"r{attempt + 2}")
    world.ticks += 10
    assert (await world.authenticator.authenticate_bearer(replays[-1].secret, "r9")).token_id == replays[-1].token.id
    world.ticks += 10
    assert (await world.authenticator.authenticate_bearer(old, "r10")).member_id is not None  # still in its grace


async def test_replaying_a_session_token_call_after_its_session_ended_issues_nothing() -> None:
    world = World()
    caller = world.console()
    first = await world.token_service.issue_session_token(
        caller, session_id=uuid.uuid4(), device_id=uuid.uuid4(), agent_id=None
    )
    world.state.tokens[first.token.id].revoke(world.clock.current, RevocationReason.SESSION_ENDED)
    before = set(world.state.tokens)

    with pytest.raises(Unauthorized) as refused:
        await world.token_service.reissue(caller, first.token.id)

    assert refused.value.slug == ProblemType.TOKEN_REVOKED
    assert set(world.state.tokens) == before
    assert world.state.tokens[first.token.id].revoked_reason is RevocationReason.SESSION_ENDED


@pytest.mark.parametrize("reason", [RevocationReason.ADMIN, RevocationReason.LOGOUT, RevocationReason.MEMBER_REMOVED])
async def test_replaying_after_the_newest_token_was_revoked_for_good_issues_nothing(reason: RevocationReason) -> None:
    world = World()
    caller = world.console()
    first = await world.token_service.issue_session_token(
        caller, session_id=uuid.uuid4(), device_id=uuid.uuid4(), agent_id=None
    )
    again = await world.token_service.reissue(caller, first.token.id)
    world.state.tokens[again.token.id].revoke(world.clock.current, reason)

    with pytest.raises(Unauthorized):
        await world.token_service.reissue(caller, first.token.id)

    assert [token.id for token in world.state.tokens.values() if token.revoked_at is None] == []


def delegated(
    world: World, *, revoked: bool, expires_in: dt.timedelta = dt.timedelta(days=30)
) -> tuple[Delegation, Token]:
    now = world.clock.current
    delegation = Delegation(
        org_id=ORG,
        id=uuid.uuid4(),
        member_id=ANA,
        service_account_id=uuid.uuid4(),
        scopes=frozenset({Scope.READ}),
        project_ids=frozenset(),
        expires_at=now + expires_in,
        created_at=now,
        revoked_at=now if revoked else None,
    )
    world.state.delegations[delegation.id] = delegation
    token = new_token(
        org_id=ORG,
        token_id=uuid.uuid4(),
        secret=generate_token(TokenKind.DELEGATED),
        scopes=delegation.scopes,
        now=now,
        lifetime=dt.timedelta(days=30),
        subject_member_id=ANA,
        actor_service_account_id=delegation.service_account_id,
        delegation_id=delegation.id,
    )
    world.state.tokens[token.id] = token
    return delegation, token


async def test_replaying_a_delegated_token_call_after_the_delegation_was_revoked_issues_nothing() -> None:
    world = World()
    caller = world.console()
    _, token = delegated(world, revoked=True)  # the delegation ended; its token was not revoked yet
    before = set(world.state.tokens)

    with pytest.raises(Unauthorized) as refused:
        await world.token_service.reissue(caller, token.id)

    assert refused.value.slug == ProblemType.TOKEN_REVOKED
    assert set(world.state.tokens) == before
    assert world.state.tokens[token.id].revoked_at is None


async def test_replaying_a_delegated_token_call_while_the_delegation_lives_issues_its_successor() -> None:
    world = World()
    caller = world.console()
    delegation, token = delegated(world, revoked=False)

    again = await world.token_service.reissue(caller, token.id)

    assert again.token.delegation_id == delegation.id
    assert world.state.tokens[token.id].revoked_reason is RevocationReason.REISSUED


async def test_replaying_a_delegated_token_call_after_the_delegation_expired_issues_nothing() -> None:
    world = World()
    caller = world.console()
    _, token = delegated(world, revoked=False, expires_in=dt.timedelta(days=1))
    world.clock.advance(days=1)
    before = set(world.state.tokens)

    with pytest.raises(Unauthorized) as refused:
        await world.token_service.reissue(caller, token.id)

    assert refused.value.slug == ProblemType.TOKEN_REVOKED
    assert set(world.state.tokens) == before


async def test_a_delegated_token_stops_with_its_delegation_even_before_its_own_revocation() -> None:
    world = World()
    world.state.organizations[ORG].surfaces[Surface.API_TOKENS] = True
    delegation, token = delegated(world, revoked=False)
    secret = generate_token(TokenKind.DELEGATED)
    world.state.tokens[token.id] = dataclasses.replace(token, token_hash=secret.token_hash)
    world.state.service_accounts[delegation.service_account_id] = ServiceAccount(
        org_id=ORG, id=delegation.service_account_id, name="ci-bot", active=True, created_by=ANA, created_at=START
    )
    assert (await world.authenticator.authenticate_bearer(secret.plaintext, "r1")).on_behalf_of == ANA

    delegation.revoked_at = world.clock.current
    world.ticks += 10  # past the principal cache

    with pytest.raises(Unauthorized) as refused:
        await world.authenticator.authenticate_bearer(secret.plaintext, "r2")
    assert refused.value.slug == ProblemType.TOKEN_REVOKED
