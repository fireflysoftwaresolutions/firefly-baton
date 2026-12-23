"""The period a compromised token was usable, as ``revokeToken`` journals it in ``token.compromise_reported`` (EC-13).

- The period runs from ``usable_from``, or from the token's issue when it names no start or an earlier one, to the
  report; a ``usable_from`` after the period's end answers 422 at ``/usable_from`` and revokes nothing.
- Whoever holds a copy of a token can report it compromised first, with a period of its own choosing. Its member,
  in a console sign-in under 15 minutes old, or an admin can then report it again: one more
  ``token.compromise_reported`` for the token already revoked, ending at its revocation, instead of 409.
"""

from __future__ import annotations

import datetime as dt

import pytest

from baton_protocol.canonical import format_time
from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import Forbidden, ValidationFailed
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.identity.test_identity_services import World


def windows(world: World) -> list[tuple[object, object]]:
    return [
        (entry.payload["usable_from"], entry.payload["usable_until"])
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type == "token.compromise_reported"
    ]


async def signed_in(world: World) -> Principal:
    return await world.authenticator.authenticate_bearer(await world.login(), "r1")


async def stolen_and_reported_by_the_thief(world: World) -> tuple[Principal, dt.datetime, dt.datetime]:
    """A device token whose copy reports its own compromise a day after its issue, as usable only from then on."""
    thief = await signed_in(world)
    assert thief.token_id is not None
    issued = world.state.tokens[thief.token_id].created_at
    world.clock.advance(days=1)
    revoked = world.clock.current
    await world.token_service.revoke(
        thief, thief.token_id, reason="nothing to see here", compromised=True, usable_from=revoked
    )
    world.clock.advance(hours=2)
    return thief, issued, revoked


async def test_a_usable_from_after_now_answers_422_and_revokes_nothing() -> None:
    world = World()
    principal = await signed_in(world)
    assert principal.token_id is not None

    with pytest.raises(ValidationFailed) as refused:
        await world.token_service.revoke(
            principal,
            principal.token_id,
            reason="the laptop was copied",
            compromised=True,
            usable_from=world.clock.current + dt.timedelta(microseconds=1),
        )

    assert [error["pointer"] for error in refused.value.extensions["errors"]] == ["/usable_from"]
    assert [token.revoked_at for token in world.state.tokens.values()] == [None]
    assert "token.revoked" not in world.journaled()
    assert windows(world) == []


async def test_a_usable_from_before_the_tokens_issue_starts_the_period_at_its_issue() -> None:
    world = World()
    principal = await signed_in(world)
    assert principal.token_id is not None
    issued = world.state.tokens[principal.token_id].created_at
    world.clock.advance(days=1)

    await world.token_service.revoke(
        principal,
        principal.token_id,
        reason="the laptop was copied",
        compromised=True,
        usable_from=dt.datetime(1, 1, 1, tzinfo=dt.UTC),
    )

    assert windows(world) == [(format_time(issued), format_time(world.clock.current))]


async def test_the_member_reports_again_the_period_a_stolen_token_reported_for_itself() -> None:
    world = World()
    thief, issued, revoked = await stolen_and_reported_by_the_thief(world)
    assert thief.token_id is not None
    revocations = world.journaled().count("token.revoked")
    copied = issued + dt.timedelta(hours=3)

    token = await world.token_service.revoke(
        world.console(signed_in_at=world.clock.current),
        thief.token_id,
        reason="it was copied the evening it was issued",
        compromised=True,
        usable_from=copied,
    )

    assert windows(world) == [
        (format_time(revoked), format_time(revoked)),
        (format_time(copied), format_time(revoked)),
    ]
    assert token.revoked_at == revoked
    assert world.journaled().count("token.revoked") == revocations


async def test_reporting_a_revoked_token_again_needs_a_recent_sign_in() -> None:
    world = World()
    thief, _, _ = await stolen_and_reported_by_the_thief(world)
    assert thief.token_id is not None

    with pytest.raises(Forbidden) as refused:
        await world.token_service.revoke(
            world.console(),  # signed in a day and two hours ago
            thief.token_id,
            reason="it was copied the evening it was issued",
            compromised=True,
            usable_from=None,
        )

    assert refused.value.slug == ProblemType.RECENT_SIGN_IN_REQUIRED
    assert len(windows(world)) == 1


async def test_a_second_report_cannot_start_the_period_after_the_revocation() -> None:
    world = World()
    thief, _, revoked = await stolen_and_reported_by_the_thief(world)
    assert thief.token_id is not None

    with pytest.raises(ValidationFailed) as refused:
        await world.token_service.revoke(
            world.console(signed_in_at=world.clock.current),
            thief.token_id,
            reason="it was copied the evening it was issued",
            compromised=True,
            usable_from=revoked + dt.timedelta(hours=1),
        )

    assert [error["pointer"] for error in refused.value.extensions["errors"]] == ["/usable_from"]
    assert len(windows(world)) == 1
