"""Authentication of ``/mcp``: a pyfly filter in front of ``BatonAuthenticationFilter`` (contracts/mcp-auth.md,
ADR 0010, ADR 0028; C-AI-01, C-SE-02, C-SE-03).

For every request under ``/mcp``, before the MCP transport runs:

1. ``Authorization: Bearer btn_…`` is a baton token, resolved by the same ``CallerAuthenticator`` as the REST API;
   an admin token is refused (ADR 0024). ``Authorization: Bearer <JWT>`` is an access token of the authorization
   server (``ConnectorJwtAuthentication``), mapped to the member and their connector device. Console cookies are
   not credentials here.
2. A missing or refused credential answers 401 with the RFC 9457 problem and the challenge that names the protected
   resource metadata and the scopes; an expired or revoked sign-in adds ``error="invalid_token"`` and the sentence
   a chat app shows. A switched-off surface answers 403 ``surface-disabled``. An ended session's token answers 409
   ``session-ended`` with no challenge.
3. A session token of the person's direct session (host kind ``direct``, ``DirectSessions``) answers 403
   ``forbidden`` with no challenge, on every request: the direct session is the person herself, so no MCP host acts
   in it and is journaled as her (D728). It is deny-only: nothing is journaled and no session is touched, and REST
   keeps answering the same token. A session's host kind never changes once it starts, so the filter reads it once
   per session and keeps the answer (``HOST_KINDS_KEPT`` sessions, the least recently used dropped first).
4. A ``tools/call`` whose tool needs a scope the caller lacks answers 403 ``insufficient-scope`` with the step-up
   challenge. The tool comes from ``Mcp-Name`` (2026-07-28) or from the request body (2025-11-25), which is read
   once, up to the transport's limit, and replayed to the transport. A client that closes the connection while its
   body is read answers 499 and is logged as a disconnect (``problem_response``), so the HTTP server metrics count no
   server error for it.
5. The caller's ``BatonSecurityContext`` is set on the request and its pyfly request context, and the rest of the
   chain runs inside it; ``BatonAuthenticationFilter`` leaves ``/mcp`` alone.

The MCP dispatcher checks the principal and the tool's scopes again on every call.
"""

from __future__ import annotations

import dataclasses
import json
import uuid
from collections import OrderedDict
from typing import Any, cast

from pyfly.container import Provider, component
from pyfly.container.ordering import order
from pyfly.context.request_context import RequestContext
from pyfly.security import SecurityContextHolder
from pyfly.web import OncePerRequestFilter
from pyfly.web.ports.filter import CallNext
from starlette.requests import ClientDisconnect, Request
from starlette.responses import Response

from baton_protocol.problems import ProblemType
from baton_server.configuration import BatonProperties
from baton_server.integration.mcp.catalog import Catalog
from baton_server.integration.mcp.oauth.challenges import scope_required, sign_in_required
from baton_server.integration.mcp.oauth.metadata import metadata_url
from baton_server.integration.mcp.oauth.scopes import oauth_scopes_for
from baton_server.integration.mcp.oauth.tokens import ConnectorJwtAuthentication, TokenRefusedError, looks_like_jwt
from baton_server.integration.mcp.settings import McpProperties
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Conflict, Forbidden, Unauthorized, Unavailable
from baton_server.shared.kernel.principal import (
    DIRECT_SESSION_REFUSED,
    CallerAuthenticator,
    DirectSessions,
    Principal,
    Scope,
    SurfaceRefusals,
)
from baton_server.shared.web.principal import security_context_for
from baton_server.shared.web.problems import problem_response
from baton_server.shared.web.security import AUTHENTICATION_ORDER, checked_request_id, client_address, network_of

MCP_PREFIX = "/mcp"
FULL_SET_PATH = "/mcp/all"


def is_full_set(path: str) -> bool:
    """Whether a request path calls the full tool set's resource (``/mcp/all``)."""
    return path.rstrip("/") == FULL_SET_PATH


MCP_AUTHENTICATION_ORDER = AUTHENTICATION_ORDER - 20
ADMIN_KIND = "admin"
SESSION_KIND = "session"
MCP_DEVICE_KINDS = frozenset({"device", SESSION_KIND})
ADMIN_REFUSED = "Admin tokens are not accepted at /mcp."
DEFAULT_BODY_LIMIT = 65536
HOST_KINDS_KEPT = 4096
"""How many sessions' answers the direct-session guard keeps: a read per session, not per request, while one server
holds at most this many sessions' answers in memory."""
ENDED = frozenset({ProblemType.TOKEN_EXPIRED, ProblemType.TOKEN_REVOKED, ProblemType.DEVICE_REVOKED})


class BodyTooLargeError(Exception):
    """A request body without a declared length grew past the transport's limit while it was read."""


def tool_called(method: str | None, name: str | None, body: bytes | None) -> str | None:
    """The tool a request calls: from the 2026-07-28 routing headers, else from a JSON-RPC ``tools/call`` body."""
    if method is not None:
        return name if method == "tools/call" and name else None
    if not body:
        return None
    try:
        message = json.loads(body)
    except ValueError:
        return None
    if not isinstance(message, dict) or cast("dict[str, Any]", message).get("method") != "tools/call":
        return None
    params = cast("dict[str, Any]", message).get("params")
    tool = cast("dict[str, Any]", params).get("name") if isinstance(params, dict) else None
    return tool if isinstance(tool, str) and tool else None


@component
@order(MCP_AUTHENTICATION_ORDER)
class McpAuthenticationFilter(OncePerRequestFilter):
    """Resolves the caller of every ``/mcp`` request and answers the contract's challenges."""

    def __init__(
        self,
        authenticator: CallerAuthenticator,
        properties: BatonProperties,
        jwts: Provider[ConnectorJwtAuthentication | None],
        catalog: Provider[Catalog | None],
        mcp: Provider[McpProperties | None],
        surface_refusals: Provider[SurfaceRefusals | None] | None = None,
        direct_sessions: Provider[DirectSessions | None] | None = None,
    ) -> None:
        """``direct_sessions`` tells the person's direct sessions (execution's); an application without execution
        has no sessions, so no session token to refuse."""
        self._authenticator = authenticator
        self._metadata_url = metadata_url(properties)
        self._full_set_metadata_url = metadata_url(properties, full=True)
        self._trusted = properties.trusted_proxy_addresses
        # Resolved now, so a switched-on but incomplete configuration stops the server at start.
        self._jwts = jwts.get()
        self._catalog = catalog
        self._mcp = mcp
        self._surface_refusals = surface_refusals
        self._direct_sessions = direct_sessions
        self._direct: OrderedDict[tuple[uuid.UUID, uuid.UUID], bool] = OrderedDict()

    def _metadata_of(self, request: Request) -> str:
        """The protected resource metadata of the resource the request calls: ``/mcp`` or ``/mcp/all``."""
        return self._full_set_metadata_url if is_full_set(str(request.url.path)) else self._metadata_url

    def should_not_filter(self, request: Any) -> bool:
        return not str(request.url.path).startswith(MCP_PREFIX)

    async def do_filter(self, request: Request, call_next: CallNext) -> Response:
        request_id = checked_request_id(request)
        try:
            principal = await self._authenticate(request, request_id)
            await self._refuse_direct_session(principal, request_id)
            needed = await self._scopes_needed(request, principal)
        except Unauthorized as refused:
            response = problem_response(refused)
            response.headers["WWW-Authenticate"] = sign_in_required(
                self._metadata_of(request), ended=refused.slug in ENDED
            )
            return response
        except Forbidden as refused:
            if refused.slug is ProblemType.SURFACE_DISABLED:
                refused = await self._with_contacts(refused, request_id)
            return problem_response(refused)
        except (Unavailable, Conflict) as refused:  # Conflict: an ended session's token, no challenge
            return problem_response(refused)
        except BodyTooLargeError:
            return Response(status_code=413)
        except ClientDisconnect as gone:  # the client left while the body was read: 499, never a 500
            return problem_response(gone)
        context = security_context_for(principal)
        request.state.security_context = context
        request_context = RequestContext.current()
        if request_context is not None:
            request_context.security_context = context
        if needed:
            response = problem_response(
                Forbidden(
                    f"This tool needs the {' and '.join(scope.value for scope in needed)} scope.",
                    slug=ProblemType.INSUFFICIENT_SCOPE,
                )
            )
            response.headers["WWW-Authenticate"] = scope_required(self._metadata_of(request), oauth_scopes_for(needed))
            return response
        with SecurityContextHolder.using(context):
            return cast("Response", await call_next(request))

    async def _refuse_direct_session(self, principal: Principal, request_id: str) -> None:
        """403 ``forbidden`` for a session token of the person's direct session; any other caller passes."""
        if principal.token_kind != SESSION_KIND or principal.session_id is None:
            return
        if await self._is_direct(principal.org_id, principal.session_id, request_id):
            raise Forbidden(DIRECT_SESSION_REFUSED)

    async def _is_direct(self, org_id: uuid.UUID, session_id: uuid.UUID, request_id: str) -> bool:
        """Whether the session is its person's direct session, read once per session: its host kind never changes."""
        key = (org_id, session_id)
        known = self._direct.get(key)
        if known is not None:
            self._direct.move_to_end(key)
            return known
        sessions = self._direct_sessions.get() if self._direct_sessions is not None else None
        if sessions is None:
            return False
        direct = await sessions.is_direct(org_id, session_id, request_id)
        self._direct[key] = direct
        if len(self._direct) > HOST_KINDS_KEPT:
            self._direct.popitem(last=False)
        return direct

    async def _with_contacts(self, refused: Forbidden, request_id: str) -> Forbidden:
        """``surface-disabled`` naming whom to ask, as identity says (``SurfaceRefusals``); the refusal as it was when
        identity is not part of the application."""
        namer = self._surface_refusals.get() if self._surface_refusals is not None else None
        return await namer.name_contacts(refused, request_id) if namer is not None else refused

    async def _authenticate(self, request: Request, request_id: str) -> Principal:
        authorization = request.headers.get("authorization")
        if authorization is None:
            raise Unauthorized("Connect with OAuth, or send a baton token as Authorization: Bearer.")
        scheme, _, value = authorization.partition(" ")
        presented = value.strip()
        if scheme.lower() != "bearer" or not presented:
            raise Unauthorized("Send the token as Authorization: Bearer.")
        if presented.startswith("btn_"):
            principal = await self._authenticator.authenticate_bearer(presented, request_id)
            if principal.token_kind == ADMIN_KIND:
                raise Forbidden(ADMIN_REFUSED)
            if principal.token_kind in MCP_DEVICE_KINDS:
                # An MCP call with a device or session credential is the trust level mcp_device (events.md): whoever
                # calls at /mcp is an agent, so a device credential never counts as its person here (D169).
                return dataclasses.replace(principal, trust=TrustLevel.MCP_DEVICE)
            return principal
        jwts = self._jwts
        if not looks_like_jwt(presented) or jwts is None or not jwts.configured:
            raise Unauthorized("The bearer token is neither a baton token nor an access token baton accepts.")
        network = network_of(client_address(request, self._trusted))
        try:
            return await jwts.authenticate(presented, request_id, network)
        except TokenRefusedError as refused:
            slug = ProblemType.TOKEN_EXPIRED if refused.ended else None
            raise Unauthorized("The access token is not valid for baton.", slug=slug) from None

    async def _scopes_needed(self, request: Request, principal: Principal) -> tuple[Scope, ...]:
        """The scopes of the called tool that the caller lacks (none for anything but ``tools/call``)."""
        if request.method != "POST":
            return ()
        catalog = self._catalog.get()
        if catalog is None:
            return ()
        method = request.headers.get("mcp-method")
        body = None if method is not None else await self._body(request)
        tool = tool_called(method, request.headers.get("mcp-name"), body)
        spec = catalog.tool(tool) if tool is not None else None
        if spec is None:
            return ()
        return tuple(scope for scope in spec.scopes if not principal.has_scope(scope))

    async def _body(self, request: Request) -> bytes | None:
        """The request body, read once up to the transport's limit and kept for the transport to read again.

        None when its declared length is over the limit (the transport answers 413); ``BodyTooLargeError`` when it
        grows past the limit while it is read."""
        mcp = self._mcp.get()
        limit = mcp.max_request_body if mcp is not None else DEFAULT_BODY_LIMIT
        declared = request.headers.get("content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > limit):
            return None
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > limit:
                raise BodyTooLargeError
        request.scope["pyfly.request_body"] = bytes(body)
        return bytes(body)
