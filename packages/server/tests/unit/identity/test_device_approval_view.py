"""What the device approval page shows of a request that is no longer pending (ADR 0046 decision 9): its state, when
the device took its token, and whether failed approvals locked the code."""

from __future__ import annotations

import datetime as dt

import pytest

from baton_server.identity.application.outbound import ClientNetwork
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.identity.test_identity_access import BEA, Directory


async def _code(world: Directory) -> str:
    code = await world.device_login.request_code(
        device_name="build-box",
        platform="linux",
        install_id_hash_hex="cd" * 32,
        network=ClientNetwork("192.0.2.7", "192.0.2.0/24", "PT"),
    )
    return code.user_code


async def test_the_approver_sees_their_request_used_with_the_time_the_device_took_its_token() -> None:
    world = Directory()
    await world.login()
    (authorization,) = world.state.authorizations.values()

    view = await world.device_login.approval_view(world.console(), authorization.user_code)

    assert view.state == "used"
    assert view.authorization.used_at is not None
    assert view.authorization.used_at > authorization.created_at
    assert not view.authorization.locked


async def test_anyone_else_finds_a_closed_request_unknown() -> None:
    world = Directory()
    await world.login()
    (authorization,) = world.state.authorizations.values()
    other = world.as_member(BEA, OrgRole.MEMBER, signed_in=dt.timedelta(minutes=1))

    with pytest.raises(NotFound):
        await world.device_login.approval_view(other, authorization.user_code)


async def test_a_code_locked_by_failed_approvals_says_so_to_whoever_enters_it() -> None:
    world = Directory()
    user_code = await _code(world)
    (authorization,) = world.state.authorizations.values()
    for _ in range(5):
        authorization.record_failed_approval()
    other = world.as_member(BEA, OrgRole.MEMBER, signed_in=dt.timedelta(minutes=1))

    view = await world.device_login.approval_view(other, user_code)

    assert (view.state, view.authorization.locked) == ("denied", True)


async def test_a_pending_request_is_pending_until_it_expires() -> None:
    world = Directory()
    user_code = await _code(world)

    view = await world.device_login.approval_view(world.console(), user_code)
    world.clock.advance(minutes=11)

    assert view.state == "pending"
    with pytest.raises(NotFound):
        await world.device_login.approval_view(world.console(), user_code)
