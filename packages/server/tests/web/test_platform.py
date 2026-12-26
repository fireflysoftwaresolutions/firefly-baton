"""The platform over HTTP, through pyfly's own app factory and filter chain: authentication, the console CSRF check,
``@pre_authorize`` with baton's evaluator, the problem advice, rate limits and response headers.

The slice holds the platform beans and a probe controller; a fake authenticator stands for identity (the port the
filter depends on), so these run without a database.
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict
from pyfly.container import rest_controller
from pyfly.core import Config
from pyfly.security import pre_authorize
from pyfly.testing import PyFlyTestClient
from pyfly.testing.slice_context import slice_context
from pyfly.web import Body, Valid, get_mapping, post_mapping, request_mapping

from baton_protocol.problems import ProblemType
from baton_server.app import web_application
from baton_server.configuration import BatonProperties
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Conflict, Unauthorized
from baton_server.shared.kernel.principal import CallerAuthenticator, OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.web.principal import BatonPermissionEvaluator, current_principal
from baton_server.shared.web.problems import ProblemAdvice
from baton_server.shared.web.security import (
    BatonAuthenticationFilter,
    ConsoleCsrfFilter,
    RateLimitFilter,
    ResponsePolicyFilter,
)

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
DEVICE_TOKEN = "btn_dev_" + "A" * 43 + "_AAAAAA"
READER_TOKEN = "btn_dev_" + "R" * 43 + "_RRRRRR"
CONSOLE_COOKIE = "c" * 43
CSRF = "csrf-value-of-this-session"


def principal(*scopes: Scope, role: OrgRole = OrgRole.MEMBER, console: bool = False) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset(scopes),
        trust=TrustLevel.CONSOLE if console else TrustLevel.DEVICE_CLI,
        surface=Surface.CONSOLE if console else Surface.LOCAL,
        member_id=uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000000a"),
        token_id=None if console else uuid.uuid4(),
        console_session_id=uuid.uuid4() if console else None,
        org_role=role,
    )


class FakeAuthenticator(CallerAuthenticator):
    async def authenticate_bearer(self, presented: str, request_id: str) -> Principal:
        if presented == DEVICE_TOKEN:
            return principal(Scope.READ, Scope.CLAIMS)
        if presented == READER_TOKEN:
            return principal(Scope.READ)
        raise Unauthorized("The bearer token is not a baton token.")

    async def authenticate_console_cookie(
        self, cookie: str, *, csrf: str | None, mutating: bool, request_id: str
    ) -> Principal:
        if cookie != CONSOLE_COOKIE:
            raise Unauthorized("No console session.")
        return principal(*Scope, role=OrgRole.ADMIN, console=True)


class ClaimBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    patterns: list[str]


@rest_controller
@request_mapping("/v1")
class ProbeController:
    @get_mapping("/meta")
    @pre_authorize("permitAll")
    async def meta(self) -> dict[str, str]:
        return {"product": "firefly baton"}

    @get_mapping("/me")
    @pre_authorize("hasPermission('scope:read')")
    async def me(self) -> dict[str, str]:
        return {"member": str(current_principal().member_id)}

    @post_mapping("/claims", status_code=201)
    @pre_authorize("hasPermission('scope:claims')")
    async def claim(self, body: Valid[Body[ClaimBody]]) -> dict[str, object]:
        if "src/held/**" in body.patterns:
            raise Conflict(ProblemType.CLAIM_CONFLICT, "Held by another session.", extensions={"conflicts": []})
        return {"patterns": body.patterns}

    @post_mapping("/auth/device/code")
    @pre_authorize("permitAll")
    async def device_code(self) -> dict[str, str]:
        return {"user_code": "WDJB-MJHT"}

    @post_mapping("/organization:purge")
    @pre_authorize("hasPermission('role:admin')")
    async def admin_only(self) -> dict[str, bool]:
        return {"done": True}


CONFIG = Config(
    {
        "pyfly": {
            "web": {"request-logging": {"enabled": False}},
            "data": {"enabled": False},
            "security": {"csrf": {"enabled": False}},
        },
        "baton": {"profile": "test", "public-url": "http://127.0.0.1:8080"},
    }
)


@asynccontextmanager
async def _started(_: FastAPI) -> AsyncIterator[None]:
    yield


@pytest.fixture
async def client() -> AsyncIterator[PyFlyTestClient]:
    async with await slice_context(
        BatonProperties,
        ProblemAdvice,
        BatonPermissionEvaluator,
        ResponsePolicyFilter,
        ConsoleCsrfFilter,
        BatonAuthenticationFilter,
        RateLimitFilter,
        ProbeController,
        config=CONFIG,
        overrides={CallerAuthenticator: FakeAuthenticator()},
    ) as context:
        yield PyFlyTestClient(web_application(context, _started))


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_a_public_operation_answers_without_credentials_with_baton_headers(client: PyFlyTestClient) -> None:
    response = client.get("/v1/meta")
    assert response.status_code == 200
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "strict-transport-security" in response.headers
    assert "cache-control" not in response.headers


def test_a_protected_operation_without_credentials_is_refused_before_the_controller(client: PyFlyTestClient) -> None:
    response = client.get("/v1/me", headers={"X-Request-Id": "req-abc"})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    body = response.json()
    assert body["slug"] == "unauthorized"
    assert body["instance"] == "req-abc"


def test_an_unsafe_request_id_is_replaced(client: PyFlyTestClient) -> None:
    body = client.get("/v1/me", headers={"X-Request-Id": "x" * 65}).json()
    assert body["instance"].startswith("req-")
    assert len(body["instance"]) == 20


def test_a_valid_token_reaches_the_controller_as_the_caller(client: PyFlyTestClient) -> None:
    response = client.get("/v1/me", headers=bearer(DEVICE_TOKEN))
    assert response.status_code == 200
    assert response.json() == {"member": "0193e2a4-5b1c-7d2e-8f00-00000000000a"}
    assert response.headers["cache-control"] == "no-store"


def test_a_token_without_the_operations_scope_gets_insufficient_scope(client: PyFlyTestClient) -> None:
    response = client.post("/v1/claims", headers=bearer(READER_TOKEN), json={"patterns": ["src/**"]})
    assert response.status_code == 403
    assert response.json()["slug"] == "insufficient-scope"


def test_an_organization_role_rule_refuses_a_member(client: PyFlyTestClient) -> None:
    response = client.post("/v1/organization:purge", headers=bearer(DEVICE_TOKEN))
    assert response.status_code == 403
    assert response.json()["slug"] == "forbidden"


def test_a_refusal_in_the_controller_renders_the_contracts_problem(client: PyFlyTestClient) -> None:
    """AC-71 (in part: a 409, not an invalid pattern's 422): Errors are problem details."""
    response = client.post("/v1/claims", headers=bearer(DEVICE_TOKEN), json={"patterns": ["src/held/**"]})
    assert response.status_code == 409
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["type"] == "https://baton.firefly.dev/problems/claim-conflict"


def test_an_invalid_body_answers_validation_with_pointers(client: PyFlyTestClient) -> None:
    response = client.post("/v1/claims", headers=bearer(DEVICE_TOKEN), json={"patterns": "src/**", "x": 1})
    assert response.status_code == 422
    body = response.json()
    assert body["slug"] == "validation"
    assert sorted(error["pointer"] for error in body["errors"]) == ["/patterns", "/x"]


def test_a_malformed_authorization_header_is_refused(client: PyFlyTestClient) -> None:
    response = client.get("/v1/me", headers={"Authorization": "Basic YW5hOnB3"})
    assert response.status_code == 401


def test_a_console_mutation_needs_the_csrf_echo(client: PyFlyTestClient) -> None:
    cookies = {"baton_session": CONSOLE_COOKIE, "baton_csrf": CSRF}
    refused = client.post("/v1/organization:purge", headers={"Cookie": _cookie_header(cookies)})
    assert refused.status_code == 403
    assert refused.json()["slug"] == "forbidden"
    wrong = client.post(
        "/v1/organization:purge", headers={"Cookie": _cookie_header(cookies), "X-Baton-CSRF": "another-value"}
    )
    assert wrong.status_code == 403
    allowed = client.post("/v1/organization:purge", headers={"Cookie": _cookie_header(cookies), "X-Baton-CSRF": CSRF})
    assert allowed.status_code == 200


def test_a_console_read_needs_no_csrf(client: PyFlyTestClient) -> None:
    response = client.get("/v1/me", headers={"Cookie": _cookie_header({"baton_session": CONSOLE_COOKIE})})
    assert response.status_code == 200


def test_an_unknown_route_answers_a_problem(client: PyFlyTestClient) -> None:
    response = client.get("/v1/nothing-here", headers=bearer(DEVICE_TOKEN))
    assert response.status_code == 404
    assert response.json()["slug"] == "not-found"


def test_device_code_requests_past_ten_per_address_get_429_with_retry_after(client: PyFlyTestClient) -> None:
    statuses = [client.post("/v1/auth/device/code").status_code for _ in range(10)]
    assert statuses == [200] * 10
    limited = client.post("/v1/auth/device/code")
    assert limited.status_code == 429
    assert 1 <= int(limited.headers["retry-after"]) <= 60
    assert limited.json()["slug"] == "rate-limited"
    assert limited.json()["retry_after"] == int(limited.headers["retry-after"])


def _cookie_header(cookies: dict[str, str]) -> str:
    return "; ".join(f"{name}={value}" for name, value in cookies.items())


@pytest.fixture(autouse=True)
def _no_profile_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYFLY_BATON_PUBLIC_URL", raising=False)
