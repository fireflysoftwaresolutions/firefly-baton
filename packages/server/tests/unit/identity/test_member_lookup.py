"""``findMemberByEmail`` (D254): only the person's own channels may call it, and its read limit is the member's,
whatever channel or console session the call comes through."""

from __future__ import annotations

import dataclasses
import uuid

import pytest

from baton_server.identity.application.handlers import EMAIL_LOOKUPS_PER_MINUTE, FindMemberByEmailHandler
from baton_server.identity.application.messages import FindMemberByEmail
from baton_server.identity.application.people import require_own_channel
from baton_server.identity.domain.tokens import AGENT_SCOPES, TokenKind
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden, RateLimited
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Surface
from packages.server.tests.unit.identity.fakes import OpenLimiter
from packages.server.tests.unit.identity.test_identity_access import BEA
from packages.server.tests.unit.identity.test_identity_services import ORG
from packages.server.tests.unit.identity.test_work_profiles import CARL, Profiles

NOBODY = "nobody@example.test"
SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000005e5")
ACCOUNT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000acc0")


BEAS_DEVICE = Principal(
    ORG,
    PrincipalKind.MEMBER,
    AGENT_SCOPES,
    TrustLevel.DEVICE_CLI,
    Surface.LOCAL,
    member_id=BEA,
    token_kind=TokenKind.DEVICE.value,
    org_role=OrgRole.MEMBER,
)


def _token(kind: TokenKind, trust: TrustLevel, surface: Surface = Surface.LOCAL, **fields: object) -> Principal:
    """A principal as the authenticator builds it from a token of ``kind`` held for Bea."""
    principal = dataclasses.replace(BEAS_DEVICE, token_kind=kind.value, trust=trust, surface=surface, **fields)
    if principal.member_id is None:
        return dataclasses.replace(principal, kind=PrincipalKind.SERVICE_ACCOUNT)
    return principal


CONSOLE = Principal(
    ORG,
    PrincipalKind.MEMBER,
    AGENT_SCOPES,
    TrustLevel.CONSOLE,
    Surface.CONSOLE,
    member_id=BEA,
    session_id=SESSION,  # a console session carries its own baton session
    console_session_id=uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000c5"),
    org_role=OrgRole.MEMBER,
)

OWN_CHANNELS = {"console": CONSOLE, "device": BEAS_DEVICE}

AGENT_CHANNELS = {
    "device with a session": _token(TokenKind.DEVICE, TrustLevel.DEVICE_CLI, session_id=SESSION),
    "device on behalf of someone": _token(TokenKind.DEVICE, TrustLevel.DEVICE_CLI, on_behalf_of=CARL),
    "session": _token(TokenKind.SESSION, TrustLevel.DEVICE_HOOK, session_id=SESSION),
    "delegated": _token(
        TokenKind.DELEGATED, TrustLevel.SERVICE, Surface.API_TOKENS, service_account_id=ACCOUNT, on_behalf_of=BEA
    ),
    "service": _token(
        TokenKind.SERVICE, TrustLevel.SERVICE, Surface.API_TOKENS, member_id=None, service_account_id=ACCOUNT
    ),
    "connector": _token(TokenKind.CONNECTOR, TrustLevel.MCP_CONNECTOR, Surface.CLAUDE_CONNECTORS),
    "admin": _token(TokenKind.ADMIN, TrustLevel.DEVICE_CLI, org_role=OrgRole.ADMIN),
    "no member": _token(TokenKind.DEVICE, TrustLevel.DEVICE_CLI, member_id=None),
}


@pytest.mark.parametrize("principal", OWN_CHANNELS.values(), ids=OWN_CHANNELS.keys())
def test_the_persons_own_channels_may_find_a_member_by_email(principal: Principal) -> None:
    require_own_channel(principal)


@pytest.mark.parametrize("principal", AGENT_CHANNELS.values(), ids=AGENT_CHANNELS.keys())
def test_every_token_an_agent_could_hold_is_refused(principal: Principal) -> None:
    with pytest.raises(Forbidden):
        require_own_channel(principal)


async def test_two_console_sessions_of_one_member_share_the_thirty_lookups_a_minute() -> None:
    world = Profiles()
    handler = FindMemberByEmailHandler(world.member_service, world.profiles, OpenLimiter())
    morning, afternoon = world.person(BEA), world.person(BEA)
    assert morning.console_session_id != afternoon.console_session_id
    for _ in range(EMAIL_LOOKUPS_PER_MINUTE):
        await handler.do_handle(FindMemberByEmail(morning, NOBODY))

    with pytest.raises(RateLimited):
        await handler.do_handle(FindMemberByEmail(afternoon, NOBODY))
    carl = await handler.do_handle(FindMemberByEmail(world.person(CARL), NOBODY))
    assert carl.items == []  # another member keeps their own limit
