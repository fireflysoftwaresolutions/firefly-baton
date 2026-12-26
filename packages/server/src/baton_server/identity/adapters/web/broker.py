"""baton's broker over REST, for the MCP authorization server (ADR 0049 decision 13): ``getBrokerConfiguration``,
``authorizeBroker``, ``brokerToken`` and ``getBrokerJwks`` (contracts/openapi.yaml).

``authorizeBroker`` answers a request for any client but ``baton-broker`` or any redirect but the realm's broker
endpoint with a 400 problem page and never redirects. Each authorization parameter counts once; a repeated one is
refused the same way. A browser that has to sign in first gets the broker cookie (``__Host-baton_broker`` on an HTTPS
origin: ``HttpOnly``, ``SameSite=Lax``, ``Path=/``, 10 minutes), which holds only the handle of its broker attempt;
the console sign-in comes back to ``authorizeBroker`` without parameters, which resumes that attempt and clears the
cookie. ``brokerToken`` authenticates ``baton-broker`` with ``client_secret_basic`` only and answers RFC 6749 errors.
Every answer but the two public documents carries ``Cache-Control: no-store``.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl

from pyfly.container import rest_controller
from pyfly.cqrs import CommandBus
from pyfly.cqrs.exceptions import CommandProcessingException
from pyfly.security import pre_authorize
from pyfly.web import get_mapping, post_mapping, request_mapping
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

from baton_server.configuration import BatonProperties
from baton_server.identity.adapters.web.support import PUBLIC
from baton_server.identity.application.broker import (
    AuthorizeBroker,
    BrokerRedirect,
    BrokerService,
    BrokerTokens,
    RedeemBrokerCode,
    ResumeBroker,
)
from baton_server.identity.domain.broker import (
    BROKER_CLIENT,
    DISCOVERY_CACHE_SECONDS,
    JWKS_CACHE_SECONDS,
    BrokerGrantRefused,
    BrokerRequestRefusedError,
)
from baton_server.identity.domain.console import LOGIN_LIFETIME
from baton_server.shared.kernel.errors import Unavailable
from baton_server.shared.web.problems import unwrap
from baton_server.shared.web.security import checked_request_id

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
AUTHORIZATION_PARAMETERS = frozenset(
    {
        "response_type",
        "client_id",
        "redirect_uri",
        "scope",
        "state",
        "nonce",
        "code_challenge",
        "code_challenge_method",
        "login_hint",
    }
)
TOKEN_FIELDS = frozenset({"grant_type", "code", "redirect_uri", "code_verifier", "client_id"})
_MAX_FORM = 4096
_NOT_SET_UP = "Sign-in through chat connectors is not set up on this server."


def _oauth_error(error: str, description: str, status: int = 400) -> JSONResponse:
    headers = dict(NO_STORE)
    if status == 401:
        headers["WWW-Authenticate"] = f'Basic realm="{BROKER_CLIENT}"'
    return JSONResponse({"error": error, "error_description": description}, status_code=status, headers=headers)


async def _send(commands: CommandBus, command: Any) -> Any:
    try:
        return await commands.send(command)
    except CommandProcessingException as wrapped:
        raise unwrap(wrapped) from wrapped


@rest_controller
@request_mapping("/auth/broker")
class BrokerController:
    def __init__(self, buses: CommandBus, broker: BrokerService, properties: BatonProperties) -> None:
        self._buses = buses
        self._broker = broker
        self._properties = properties
        self._cookie = "__Host-baton_broker" if properties.secure_origin else "baton_broker"

    @get_mapping("/.well-known/openid-configuration")
    @pre_authorize(PUBLIC)
    async def get_broker_configuration(self) -> JSONResponse:
        if not self._broker.configured:
            raise Unavailable(_NOT_SET_UP, retry_after_seconds=3600)
        headers = {"Cache-Control": f"public, max-age={DISCOVERY_CACHE_SECONDS}"}
        return JSONResponse(self._broker.discovery(), headers=headers)

    @get_mapping("/jwks")
    @pre_authorize(PUBLIC)
    async def get_broker_jwks(self) -> JSONResponse:
        if not self._broker.configured:
            raise Unavailable(_NOT_SET_UP, retry_after_seconds=3600)
        return JSONResponse(self._broker.jwks(), headers={"Cache-Control": f"public, max-age={JWKS_CACHE_SECONDS}"})

    @get_mapping("/authorize")
    @pre_authorize(PUBLIC)
    async def authorize_broker(self, request: Request) -> Response:
        """Keycloak's authorization request, or, with none of its parameters, the return of a console sign-in."""
        params: dict[str, str | None] = {}
        for name, value in request.query_params.multi_items():
            if name not in AUTHORIZATION_PARAMETERS:
                continue
            if name in params:
                raise BrokerRequestRefusedError(name, "given more than once")
            params[name] = value
        session_cookie = request.cookies.get(self._properties.cookie_name)
        if not params:
            command: AuthorizeBroker | ResumeBroker = ResumeBroker(
                checked_request_id(request), handle=request.cookies.get(self._cookie), session_cookie=session_cookie
            )
        else:
            command = AuthorizeBroker(checked_request_id(request), params, session_cookie=session_cookie)
        redirect: BrokerRedirect = await _send(self._buses, command)
        response = RedirectResponse(redirect.location, status_code=302, headers=NO_STORE)
        secure = self._properties.secure_origin
        if redirect.handle is not None:
            response.set_cookie(
                self._cookie,
                redirect.handle,
                max_age=int(LOGIN_LIFETIME.total_seconds()),
                path="/",
                secure=secure,
                httponly=True,
                samesite="lax",
            )
        elif isinstance(command, ResumeBroker):
            response.delete_cookie(self._cookie, path="/", secure=secure, httponly=True, samesite="lax")
        return response

    @post_mapping("/token")
    @pre_authorize(PUBLIC)
    async def broker_token(self, request: Request) -> Response:
        if not self._broker.client_authenticated(request.headers.get("authorization")):
            return _oauth_error("invalid_client", "Unknown client or wrong secret.", status=401)
        fields = await _form(request)
        if fields is None:
            return _oauth_error("invalid_request", "The token request is not a valid form.")
        if fields.get("grant_type") != "authorization_code":
            return _oauth_error("unsupported_grant_type", "Only the authorization code grant is supported.")
        if fields.get("client_id", BROKER_CLIENT) != BROKER_CLIENT:
            return _oauth_error("invalid_request", "client_id is not the authenticated client.")
        code, redirect_uri, verifier = fields.get("code"), fields.get("redirect_uri"), fields.get("code_verifier")
        if not code or not redirect_uri or not verifier or len(code) > 200 or len(redirect_uri) > 500:
            return _oauth_error("invalid_request", "code, redirect_uri and code_verifier are required.")
        try:
            tokens: BrokerTokens = await _send(
                self._buses, RedeemBrokerCode(checked_request_id(request), code, redirect_uri, verifier)
            )
        except BrokerGrantRefused:
            return _oauth_error("invalid_grant", "The code is unknown, used, expired or does not match.")
        body = {
            "access_token": tokens.access_token,
            "token_type": "Bearer",
            "expires_in": tokens.expires_in,
            "id_token": tokens.id_token,
            "scope": "openid",
        }
        return JSONResponse(body, headers=NO_STORE)


async def _form(request: Request) -> dict[str, str] | None:
    """An ``application/x-www-form-urlencoded`` body: each field once, none outside the token request's."""
    raw = await request.body()
    if len(raw) > _MAX_FORM:
        return None
    try:
        pairs = parse_qsl(raw.decode("utf-8"), keep_blank_values=True, strict_parsing=bool(raw), max_num_fields=10)
    except (ValueError, UnicodeDecodeError):
        return None
    fields: dict[str, str] = {}
    for name, value in pairs:
        if name not in TOKEN_FIELDS or name in fields:
            return None
        fields[name] = value
    return fields
