"""The log context of a request (R18.1, NFR-14): the two filters bind the correlation id and the caller's ids for the
lines written while the request runs, and nothing they bound outlives the request, so a line of the next request
handled in the same context never names this caller."""

from __future__ import annotations

import uuid
from typing import Any

import structlog
from starlette.requests import Request
from starlette.responses import Response

from baton_protocol.ids import encode
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.observability.log_context import CallerLogContextFilter, RequestLogContextFilter
from baton_server.shared.web.principal import security_context_for

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ACCOUNT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000000c")
CI = Principal(
    org_id=ORG,
    kind=PrincipalKind.SERVICE_ACCOUNT,
    scopes=frozenset({Scope.READ, Scope.CLAIMS}),
    trust=TrustLevel.SERVICE,
    surface=Surface.API_TOKENS,
    service_account_id=ACCOUNT,
    org_role=OrgRole.MEMBER,
)


def request_of(principal: Principal) -> Request:
    """A request as pyfly's correlation filter and the authentication filter leave it."""
    request = Request({"type": "http", "method": "POST", "path": "/v1/claims", "headers": [], "state": {}})
    request.state.correlation_id = "corr-7f3a"
    request.state.security_context = security_context_for(principal)
    return request


async def served(principal: Principal) -> dict[str, Any]:
    """The log context a controller of the request sees, through both filters as pyfly chains them."""
    seen: dict[str, Any] = {}

    async def controller(_: Any) -> Response:
        seen.update(structlog.contextvars.get_contextvars())
        return Response(status_code=200)

    async def authenticated(request: Any) -> Response:
        return await CallerLogContextFilter().do_filter(request, controller)

    await RequestLogContextFilter().do_filter(request_of(principal), authenticated)
    return seen


async def test_a_service_accounts_own_call_is_logged_with_the_account_and_no_member() -> None:
    assert await served(CI) == {"correlation_id": "corr-7f3a", "service_account_id": encode("sva", ACCOUNT)}


async def test_nothing_the_filters_bound_stays_bound_once_the_request_ends() -> None:
    before = structlog.contextvars.get_contextvars()
    await served(CI)
    assert structlog.contextvars.get_contextvars() == before
