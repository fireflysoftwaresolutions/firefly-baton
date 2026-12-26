"""What a short console session reaches, through the authentication filter (ADR 0049 decisions 3 and 9).

A break-glass session reaches the organization's reads, the sign-in settings and the members; a link-only session
reaches the caller and its identity link. Every other route answers 403 before any controller runs; a console
principal built without a reach is an ordinary session's; device, agent and MCP tokens are unaffected.
The slice has no controllers, so a route the filter lets through answers 404.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from pyfly.testing import PyFlyTestClient
from pyfly.testing.client import TestResponse

from baton_server.identity.application.authentication import console_principal
from baton_server.identity.domain.console import ConsoleSession, SessionPurpose
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import (
    ConsoleReach,
    OrgRole,
    Principal,
    PrincipalKind,
    Scope,
    Surface,
)
from baton_server.shared.web.security import reaches
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.web.support import bearer, web_client

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
REFUSED = "This console session reaches only its own pages; sign in again for the rest."
LINK = "lnk_01jfb0q4z6x8n2m4k6h8g0f2d4"


def console(purpose: SessionPurpose) -> Principal:
    session, _, _ = ConsoleSession.open(
        org_id=ORG,
        session_id=uuid.uuid4(),
        member_id=ANA,
        baton_session_id=uuid.uuid4(),
        now=START,
        auth_time=START,
        purpose=purpose,
    )
    return console_principal(session, OrgRole.ADMIN)


def device_token() -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.WORK}),
        trust=TrustLevel.DEVICE_CLI,
        surface=Surface.LOCAL,
        member_id=ANA,
        token_kind="device",  # noqa: S106 - a token kind, not a secret
    )


@pytest.fixture
async def client() -> AsyncIterator[PyFlyTestClient]:
    callers = {
        "break-glass": console(SessionPurpose.BREAK_GLASS),
        "link-only": console(SessionPurpose.LINK_ONLY),
        "full": console(SessionPurpose.FULL),
        "device": device_token(),
    }
    async with web_client(callers=callers) as started:
        yield started


def refused(response: TestResponse) -> bool:
    return response.status_code == 403 and response.json()["detail"] == REFUSED


@pytest.mark.parametrize(
    ("caller", "method", "path", "allowed"),
    [
        ("break-glass", "GET", "/v1/projects", True),
        ("break-glass", "PUT", "/v1/organization/sign-in/policy", True),
        ("break-glass", "POST", "/v1/members/mbr_01jfb0q4z6x8n2m4k6h8g0f2d4:deactivate", True),
        ("break-glass", "POST", "/v1/projects", False),
        ("break-glass", "POST", "/v1/membership-requests", False),
        ("break-glass", "PATCH", "/v1/organization", False),
        ("link-only", "GET", "/v1/me", True),
        ("link-only", "GET", f"/v1/me/identity-links/{LINK}", True),
        ("link-only", "POST", f"/v1/me/identity-links/{LINK}:start", True),
        ("link-only", "GET", "/v1/me/tokens", False),
        ("link-only", "GET", "/v1/projects", False),
        ("link-only", "PATCH", "/v1/me", False),
        ("full", "POST", "/v1/projects", True),
        ("device", "POST", "/v1/projects", True),
    ],
)
async def test_a_short_console_session_reaches_only_its_routes(
    client: PyFlyTestClient, caller: str, method: str, path: str, allowed: bool
) -> None:
    send = getattr(client, method.lower())
    response = send(path, headers=bearer(caller))

    assert refused(response) is not allowed, response.status_code


def test_a_console_principal_built_without_a_reach_is_an_ordinary_session() -> None:
    plain = Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=ANA,
        console_session_id=uuid.uuid4(),
    )

    assert reaches(plain, "POST", "/v1/projects") is True


@pytest.mark.parametrize(
    ("purpose", "reach"),
    [
        (SessionPurpose.FULL, ConsoleReach.FULL),
        (SessionPurpose.BREAK_GLASS, ConsoleReach.BREAK_GLASS),
        (SessionPurpose.LINK_ONLY, ConsoleReach.LINK_ONLY),
    ],
)
def test_every_console_session_carries_the_reach_of_its_purpose(purpose: SessionPurpose, reach: ConsoleReach) -> None:
    assert console(purpose).console_reach is reach
