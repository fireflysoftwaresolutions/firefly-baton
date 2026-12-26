"""baton's filters on pyfly's filter chain (ADR 0028; C-BE-01, C-BE-20, C-BE-23).

pyfly's own filters come first in the chain (request context, correlation, tracing, transaction id, request
logging, security headers, metrics). Then, at fixed orders:

1. ``ResponsePolicyFilter`` sets ``Referrer-Policy: no-referrer`` on every answer and ``Cache-Control: no-store``
   on authenticated ones; pyfly's security headers filter adds HSTS and ``nosniff`` and never overwrites these.
2. ``ConsoleCsrfFilter`` refuses a mutating call with the console cookie unless ``X-Baton-CSRF`` echoes the CSRF
   cookie (double submit; the authenticator also checks it against the session).
3. ``BatonAuthenticationFilter`` publishes the checked request id, resolves ``Authorization: Bearer btn_…`` or the
   console cookie into the caller and runs the rest of the chain inside its security context. Only the contract's
   public operations pass without credentials; ``/mcp`` has its own OAuth filter and ``/actuator`` its own port.
4. ``RateLimitFilter`` applies the per-replica token buckets of C-BE-20 with pyfly's ``RateLimiter``.

Every refusal is the contract's problem, rendered by the same function as the problem advice.
"""

from __future__ import annotations

import dataclasses
import hashlib
import hmac
import ipaddress
import math
import os
import re
import secrets
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, cast
from urllib.parse import parse_qsl, quote, urlencode

from pyfly.container import Provider, component
from pyfly.container.ordering import HIGHEST_PRECEDENCE, order
from pyfly.context.request_context import RequestContext
from pyfly.kernel import RateLimitException
from pyfly.logging import get_logger
from pyfly.resilience import RateLimiter
from pyfly.security import SecurityContextHolder
from pyfly.web import OncePerRequestFilter
from pyfly.web.ports.filter import CallNext
from starlette.requests import Request
from starlette.responses import Response

from baton_protocol.canonical import CanonicalValueError, jcs, jcs_parse
from baton_server.configuration import BatonProperties
from baton_server.shared.kernel.confirmations import ConfirmableRequest
from baton_server.shared.kernel.errors import Conflict, Forbidden, RateLimited, Unauthorized
from baton_server.shared.kernel.principal import (
    CallerAuthenticator,
    ConsoleReach,
    Principal,
    RefusedCallRecorder,
    SurfaceRefusals,
    refused_caller_of,
)
from baton_server.shared.observability.metrics import SIGN_IN_ROUTES, BatonMetrics
from baton_server.shared.web.principal import BatonSecurityContext, security_context_for
from baton_server.shared.web.problems import REQUEST_ID_ATTRIBUTE, problem_response

_log = get_logger(__name__)

RESPONSE_POLICY_ORDER = HIGHEST_PRECEDENCE + 400
CSRF_ORDER = HIGHEST_PRECEDENCE + 450
AUTHENTICATION_ORDER = HIGHEST_PRECEDENCE + 500
RATE_LIMIT_ORDER = HIGHEST_PRECEDENCE + 550

MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# Operations whose refusal at sign-in is journaled when the refused credential still names its device: a lost
# device's replay of its outage buffer (EC-15, AB-09).
JOURNALED_REFUSALS: dict[tuple[str, str], str] = {("POST", "/v1/replay"): "replaySession"}

# The contract's operations with roles "public", as the contract writes their paths; the contract test keeps this
# list equal to them. They pass without a baton token or a console session: the two sign-in choice operations check
# the pending sign-in cookie themselves (D160).
PUBLIC_OPERATIONS: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/v1/meta"),
        ("GET", "/auth/login"),
        ("GET", "/auth/callback"),
        ("GET", "/auth/organizations"),
        ("POST", "/auth/organizations/{slug}:choose"),
        ("POST", "/v1/auth/device/code"),
        ("POST", "/v1/auth/device/token"),
        ("POST", "/v1/auth/token"),
        ("GET", "/.well-known/oauth-protected-resource"),
        ("GET", "/.well-known/oauth-protected-resource/mcp"),
        ("GET", "/.well-known/oauth-protected-resource/mcp/all"),
        ("GET", "/auth/broker/.well-known/openid-configuration"),
        ("GET", "/auth/broker/authorize"),
        ("POST", "/auth/broker/token"),
        ("GET", "/auth/broker/jwks"),
        ("POST", "/v1/csp-reports"),
    }
)


# The contract's operations that take X-Baton-Confirmation (ADR 0047): with a device token, a write of theirs that a
# token an agent holds could not make waits for a person confirmation. Keyed by method and path shape (every
# parameter as ``{}``); the contract test keeps this map equal to the operations that declare the header.
CONFIRMABLE_OPERATIONS: dict[tuple[str, str], str] = {
    ("PUT", "/v1/members/{}/work-profile"): "setMemberWork",
    ("POST", "/v1/members/{}/away-periods"): "addAwayPeriod",
    ("DELETE", "/v1/members/{}/away-periods/{}"): "removeAwayPeriod",
    ("PATCH", "/v1/agents/{}"): "updateAgent",
    ("POST", "/v1/delegations"): "createDelegation",
    ("POST", "/v1/delegations/{}:revoke"): "revokeDelegation",
    ("POST", "/v1/tokens/{}:revoke"): "revokeToken",
    ("POST", "/v1/devices/{}:revoke"): "revokeDevice",
    ("POST", "/v1/projects"): "createProject",
    ("PATCH", "/v1/projects/{}"): "updateProject",
    ("POST", "/v1/projects/{}:archive"): "archiveProject",
    ("POST", "/v1/projects/{}:unarchive"): "unarchiveProject",
    ("POST", "/v1/projects/{}/milestones"): "createMilestone",
    ("PUT", "/v1/projects/{}/grants/{}"): "putProjectGrant",
    ("POST", "/v1/projects/{}/grants/{}:revoke"): "revokeProjectGrant",
    ("DELETE", "/v1/projects/{}/grants/{}"): "deleteProjectGrant",
    ("PATCH", "/v1/milestones/{}"): "updateMilestone",
    ("POST", "/v1/milestones/{}/transitions"): "transitionMilestone",
    ("PATCH", "/v1/items/{}"): "updateItem",
    ("POST", "/v1/items/{}:delegate"): "delegateItem",
    ("POST", "/v1/items/{}:assign"): "assignItem",
    ("POST", "/v1/items/{}:take"): "takeItem",
    ("POST", "/v1/items/{}:move"): "moveItem",
    ("PUT", "/v1/board/limits"): "putBoardLimits",
    ("POST", "/v1/plans/{}/work"): "addPlanWork",
    ("POST", "/v1/plans/{}/work:remove"): "removePlanWork",
    ("PATCH", "/v1/plans/{}/settings"): "updatePlanSettings",
    ("POST", "/v1/plans/{}/distribution"): "applyDistribution",
    ("POST", "/v1/plans/{}:approve"): "approvePlan",
    ("POST", "/v1/runs/{}/steps"): "addSteps",
    ("PATCH", "/v1/runs/{}/steps/{}"): "updateStep",
    ("POST", "/v1/runs/{}/steps/{}:assign"): "assignStep",
    ("POST", "/v1/runs/{}/steps/{}:take"): "takeStep",
    ("POST", "/v1/runs/{}/steps/{}:reassign"): "reassignStep",
    ("POST", "/v1/runs/{}/steps/{}:approve"): "approveStep",
    ("POST", "/v1/results/{}:approve"): "approveResult",
    ("POST", "/v1/results/{}:reject"): "rejectResult",
    ("POST", "/v1/requests/{}:answer"): "answerRequest",
    ("POST", "/v1/requests/{}:decline"): "declineRequest",
    ("POST", "/v1/inbox/{}:take"): "takeInboxItem",
}

# The contract's operations whose x-baton-authorization.viewer is "refused" (ADR 0048): a member who only views the
# project, and their agents, get 403 forbidden from them, whatever role the handler asks for. The contract test keeps
# this set equal to the contract's.
VIEWER_REFUSED_OPERATIONS: frozenset[tuple[str, str]] = frozenset(
    {
        ("DELETE", "/v1/comments/{commentId}"),
        ("DELETE", "/v1/initiatives/{initiativeId}/projects/{projectId}"),
        ("DELETE", "/v1/items/{itemId}/dependencies/{blockerId}"),
        ("DELETE", "/v1/projects/{projectId}/grants/{memberId}"),
        ("DELETE", "/v1/projects/{projectId}/sources/{bindingId}"),
        ("DELETE", "/v1/sources/{sourceId}/corpus-entries/{corpusEntryId}"),
        ("GET", "/v1/projects/{projectId}/grants/{memberId}:revoke-preview"),
        ("PATCH", "/v1/comments/{commentId}"),
        ("PATCH", "/v1/initiatives/{initiativeId}"),
        ("PATCH", "/v1/items/{itemId}"),
        ("PATCH", "/v1/lessons/{lessonId}"),
        ("PATCH", "/v1/milestones/{milestoneId}"),
        ("PATCH", "/v1/plans/{planId}/settings"),
        ("PATCH", "/v1/projects/{projectId}"),
        ("PATCH", "/v1/runs/{runId}/steps/{stepId}"),
        ("POST", "/v1/activities"),
        ("POST", "/v1/activities/{activityId}/checkpoints"),
        ("POST", "/v1/activities/{activityId}/transitions"),
        ("POST", "/v1/claims"),
        ("POST", "/v1/claims/{claimId}:break"),
        ("POST", "/v1/claims/{claimId}:renew"),
        ("POST", "/v1/decisions"),
        ("POST", "/v1/decisions/{decisionId}:decide"),
        ("POST", "/v1/decisions/{decisionId}:withdraw"),
        ("POST", "/v1/findings"),
        ("POST", "/v1/git-events"),
        ("POST", "/v1/handoffs"),
        ("POST", "/v1/handoffs/{handoffId}:accept"),
        ("POST", "/v1/handoffs/{handoffId}:acknowledge"),
        ("POST", "/v1/imports/{importId}/batches"),
        ("POST", "/v1/inbox/{inboxItemId}:take"),
        ("POST", "/v1/initiatives"),
        ("POST", "/v1/initiatives/{initiativeId}/contracts"),
        ("POST", "/v1/initiatives/{initiativeId}/projects"),
        ("POST", "/v1/initiatives/{initiativeId}/risks"),
        ("POST", "/v1/items"),
        ("POST", "/v1/items/{itemId}:assign"),
        ("POST", "/v1/items/{itemId}:delegate"),
        ("POST", "/v1/items/{itemId}:move-template"),
        ("POST", "/v1/items/{itemId}:move"),
        ("POST", "/v1/items/{itemId}:take"),
        ("POST", "/v1/items/{itemId}/comments"),
        ("POST", "/v1/items/{itemId}/dependencies"),
        ("POST", "/v1/items/{itemId}/lock:renew"),
        ("POST", "/v1/items/{itemId}/transitions"),
        ("POST", "/v1/labels"),
        ("POST", "/v1/lessons:confirm"),
        ("POST", "/v1/lessons:merge"),
        ("POST", "/v1/lessons"),
        ("POST", "/v1/lessons/{lessonId}:confirm"),
        ("POST", "/v1/lessons/{lessonId}:recur"),
        ("POST", "/v1/lessons/{lessonId}:retire"),
        ("POST", "/v1/lessons/{lessonId}:supersede"),
        ("POST", "/v1/merges"),
        ("POST", "/v1/messages/{messageId}:ack"),
        ("POST", "/v1/milestones/{milestoneId}/transitions"),
        ("POST", "/v1/operations"),
        ("POST", "/v1/plans"),
        ("POST", "/v1/plans/{planId}:approve"),
        ("POST", "/v1/plans/{planId}:supersede"),
        ("POST", "/v1/plans/{planId}/distribution"),
        ("POST", "/v1/plans/{planId}/revisions"),
        ("POST", "/v1/plans/{planId}/work:remove"),
        ("POST", "/v1/plans/{planId}/work"),
        ("POST", "/v1/playbooks/{namespace}/{name}:start"),
        ("POST", "/v1/projects/{projectId}:archive"),
        ("POST", "/v1/projects/{projectId}:unarchive"),
        ("POST", "/v1/projects/{projectId}/grants/{memberId}:revoke"),
        ("POST", "/v1/projects/{projectId}/milestones"),
        ("POST", "/v1/projects/{projectId}/reconcile"),
        ("POST", "/v1/projects/{projectId}/sources"),
        ("POST", "/v1/requests"),
        ("POST", "/v1/requests/{requestId}:answer"),
        ("POST", "/v1/results"),
        ("POST", "/v1/results/{resultId}:approve"),
        ("POST", "/v1/results/{resultId}:reject"),
        ("POST", "/v1/results/{resultId}/checks"),
        ("POST", "/v1/runs"),
        ("POST", "/v1/runs/{runId}:carry"),
        ("POST", "/v1/runs/{runId}:end"),
        ("POST", "/v1/runs/{runId}/messages"),
        ("POST", "/v1/runs/{runId}/notes"),
        ("POST", "/v1/runs/{runId}/steps"),
        ("POST", "/v1/runs/{runId}/steps/{stepId}:approve"),
        ("POST", "/v1/runs/{runId}/steps/{stepId}:assign"),
        ("POST", "/v1/runs/{runId}/steps/{stepId}:reassign"),
        ("POST", "/v1/runs/{runId}/steps/{stepId}:resume"),
        ("POST", "/v1/runs/{runId}/steps/{stepId}:take"),
        ("POST", "/v1/runs/{runId}/steps/{stepId}/checkpoints"),
        ("POST", "/v1/runs/{runId}/steps/{stepId}/transitions"),
        ("POST", "/v1/schemas/{kind}/{name}/versions"),
        ("POST", "/v1/schemas/{kind}/{name}/versions/{version}:withdraw"),
        ("POST", "/v1/session-log"),
        ("POST", "/v1/sessions/{sessionId}/lanes"),
        ("POST", "/v1/sessions/{sessionId}/lanes/{laneId}:end"),
        ("POST", "/v1/sessions/{sessionId}/status"),
        ("POST", "/v1/sources/{sourceId}/corpus-entries"),
        ("POST", "/v1/sources/{sourceId}/document-aliases"),
        ("POST", "/v1/trace/links"),
        ("POST", "/v1/watch/events"),
        ("PUT", "/v1/board/limits"),
        ("PUT", "/v1/initiatives/{initiativeId}/contracts/{contractId}"),
        ("PUT", "/v1/initiatives/{initiativeId}/delivery-policy"),
        ("PUT", "/v1/initiatives/{initiativeId}/risks/{riskId}"),
        ("PUT", "/v1/initiatives/{initiativeId}/sections/{section}"),
        ("PUT", "/v1/initiatives/{initiativeId}/workstreams/{projectId}"),
        ("PUT", "/v1/projects/{projectId}/delivery-policy"),
        ("PUT", "/v1/projects/{projectId}/grants/{memberId}"),
        ("PUT", "/v1/projects/{projectId}/note/sections/{section}"),
        ("PUT", "/v1/projects/{projectId}/policy"),
    }
)

CONFIRMATION_HEADER = "x-baton-confirmation"
_DEVICE_TOKEN_KIND = "device"  # noqa: S105 - a token kind, not a secret


def path_shape(template: str) -> str:
    """A route or contract path with every parameter as ``{}`` (``/v1/items/{item_id}:take`` and
    ``/v1/items/{itemId}:take`` are one shape)."""
    return re.sub(r"\{[^}]*\}", "{}", template)


def confirmable_operation(method: str, template: str) -> str | None:
    """The operationId of a confirmable operation, from its method and route template; None for any other."""
    return CONFIRMABLE_OPERATIONS.get((method, path_shape(template)))


def query_digest(query: str) -> bytes:
    """SHA-256 of the query string with its parameters sorted by name, then value (of the empty string when there
    is none), so the same parameters in another order are one request and another target is another."""
    pairs = sorted(parse_qsl(query, keep_blank_values=True))
    return hashlib.sha256(urlencode(pairs, quote_via=quote).encode()).digest()


def canonical_body(body: bytes) -> tuple[bytes | None, Any]:
    """The SHA-256 of the full RFC 8785 form of a JSON body and the parsed body (ADR 0055); ``(None, None)`` when the
    body has no such form, a request baton cannot bind exactly, which is not confirmable. An empty body is JSON
    ``null``."""
    try:
        parsed, form = jcs_parse(body) if body else (None, jcs(None))
        return hashlib.sha256(form).digest(), parsed
    except CanonicalValueError:
        return None, None


async def confirmable_request(
    request: Request, template: str, *, body: tuple[bytes | None, Any] | None = None
) -> ConfirmableRequest:
    """The request as a person confirmation binds it: operation, method, path, sorted query and body digests.
    ``body`` is the request body's ``canonical_body`` when the caller has worked it out already."""
    digest, parsed = body if body is not None else canonical_body(await request.body())
    presented = request.headers.get(CONFIRMATION_HEADER)
    return ConfirmableRequest(
        operation=confirmable_operation(request.method, template),
        method=request.method,
        path=request.url.path,
        query=request.url.query,
        query_sha256=query_digest(request.url.query),
        body_sha256=digest,
        body=parsed,
        presented=presented.strip() if presented is not None else None,
    )


def refuses_viewers(method: str, path: str) -> bool:
    """Whether ``method path`` is an operation that refuses a viewer of the project (ADR 0048)."""
    return any(method == refused and pattern.match(path) is not None for refused, pattern in _VIEWER_REFUSED_PATTERNS)


_READS = frozenset({"GET", "HEAD"})
_EVERY_METHOD = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"})

CONSOLE_REACH: dict[ConsoleReach, tuple[tuple[frozenset[str], str, bool], ...]] = {
    ConsoleReach.BREAK_GLASS: (
        (_READS, "/v1", True),
        (_EVERY_METHOD, "/v1/organization/sign-in", True),
        (_EVERY_METHOD, "/v1/organization/identity-providers", True),
        (_EVERY_METHOD, "/v1/organization/domains", True),
        (_EVERY_METHOD, "/v1/organization/identity-links", True),
        (_EVERY_METHOD, "/v1/members", True),
        (_EVERY_METHOD, "/auth", True),
    ),
    ConsoleReach.LINK_ONLY: (
        (_READS, "/v1/me", False),
        (_EVERY_METHOD, "/v1/me/identity-links", True),
        (_EVERY_METHOD, "/auth", True),
    ),
}
"""The routes a short console session reaches (ADR 0049 decisions 3 and 9): the methods, a path, and whether
everything below the path matches too (``/v1/members`` then matches ``/v1/members/…`` and ``/v1/members:…``, never
``/v1/membersx``). A public operation is reached by every session."""


def _matches(path: str, prefix: str, below: bool) -> bool:
    return path == prefix or (below and path.startswith((prefix + "/", prefix + ":")))


def reaches(principal: Principal, method: str, path: str) -> bool:
    """Whether a console session's principal may call ``method path``; every other credential reaches it (its
    scopes and the operation's rules decide)."""
    if principal.console_session_id is None:
        return True
    if principal.console_reach is ConsoleReach.FULL or is_public(method, path):
        return True
    allowed = CONSOLE_REACH[principal.console_reach]
    return any(method in methods and _matches(path, prefix, below) for methods, prefix, below in allowed)


def marked(principal: Principal, method: str, path: str) -> Principal:
    """The caller as this request's operation sees it: a device token's write waits for a person confirmation
    (``marked_for_confirmation``), and an operation that refuses viewers says so (``Principal.viewer_refused``)."""
    principal = marked_for_confirmation(principal, method)
    if refuses_viewers(method, path):
        principal = dataclasses.replace(principal, viewer_refused=True)
    return principal


def marked_for_confirmation(principal: Principal, method: str) -> Principal:
    """A device token on a mutating REST request counts as the person only with a used person confirmation (ADR
    0047): the principal says so, and ``channel_of`` answers ``AGENT`` for it until one is used."""
    if method in MUTATING and principal.token_kind == _DEVICE_TOKEN_KIND and principal.console_session_id is None:
        return dataclasses.replace(principal, confirmation_required=True)
    return principal


def _path_pattern(template: str) -> re.Pattern[str]:
    """A contract path as a pattern: each ``{parameter}`` matches one segment's text up to a ``/`` or ``:``."""
    return re.compile("^" + "[^/:]+".join(re.escape(part) for part in re.split(r"\{[^}]+\}", template)) + "$")


_PUBLIC_PATTERNS = tuple((method, _path_pattern(path)) for method, path in sorted(PUBLIC_OPERATIONS))
_VIEWER_REFUSED_PATTERNS = tuple((method, _path_pattern(path)) for method, path in sorted(VIEWER_REFUSED_OPERATIONS))


def is_public(method: str, path: str) -> bool:
    """Whether ``method path`` is one of the contract's public operations."""
    return any(method == public and pattern.match(path) is not None for public, pattern in _PUBLIC_PATTERNS)


# Authenticated elsewhere: the actuator on its own port, and /mcp by its OAuth resource server filter
# (integration/mcp/oauth), which runs before this one and accepts Keycloak access tokens and baton tokens.
OWN_AUTHENTICATION_PREFIXES = ("/actuator", "/mcp")

# Public operations that authenticate their own client: the broker's token endpoint, where Keycloak sends
# client_secret_basic, which its handler checks in constant time before it reads the body (ADR 0049 decision 13).
# Exact method and path: every other operation keeps refusing an Authorization header that is not Bearer.
SELF_AUTHENTICATING_OPERATIONS: frozenset[tuple[str, str]] = frozenset({("POST", "/auth/broker/token")})

_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def checked_request_id(request: Request) -> str:
    """The caller's ``X-Request-Id`` when it is 1 to 64 safe characters, else a new one; kept on the request."""
    context = RequestContext.current()
    known = context.get(REQUEST_ID_ATTRIBUTE) if context is not None else None
    if isinstance(known, str):
        return known
    given = request.headers.get("x-request-id", "")
    value = given if _REQUEST_ID.match(given) else f"req-{secrets.token_hex(8)}"
    if context is not None:
        context.set(REQUEST_ID_ATTRIBUTE, value)
    return value


def client_address(request: Request, trusted_proxies: frozenset[str] = frozenset()) -> str | None:
    """The caller's address; ``X-Forwarded-For`` counts only when the direct peer is a trusted proxy.

    The header is read from the right: each trusted proxy appends the address it received from, so the first entry
    from the right that is not a trusted proxy is the caller. The entries left of it are whatever the caller sent,
    and the leftmost one is never believed (a client sets it to any address to dodge a rate limit or to blame
    another network). A malformed entry stops the walk at the last address a trusted hop vouched for."""
    peer = request.client.host if request.client else None
    if peer is None or peer not in trusted_proxies:
        return peer
    hops = [hop.strip() for header in request.headers.getlist("x-forwarded-for") for hop in header.split(",")]
    caller = peer
    for hop in reversed([hop for hop in hops if hop]):
        try:
            address = str(ipaddress.ip_address(hop))
        except ValueError:
            return caller
        caller = address
        if address not in trusted_proxies:
            return address
    return caller


def network_of(address: str | None) -> str | None:
    """The /24 of an IPv4 address or the /48 of an IPv6 address (C-BE-06)."""
    if address is None:
        return None
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return None
    prefix = 24 if ip.version == 4 else 48
    return str(ipaddress.ip_network(f"{ip}/{prefix}", strict=False))


def _principal_of(request: Request) -> Principal | None:
    context = getattr(request.state, "security_context", None)
    return context.principal if isinstance(context, BatonSecurityContext) else None


@component
@order(RESPONSE_POLICY_ORDER)
class ResponsePolicyFilter(OncePerRequestFilter):
    async def do_filter(self, request: Request, call_next: CallNext) -> Response:
        response = cast("Response", await call_next(request))
        response.headers["Referrer-Policy"] = "no-referrer"
        if _principal_of(request) is not None and "cache-control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        return response


@component
@order(CSRF_ORDER)
class ConsoleCsrfFilter(OncePerRequestFilter):
    """The console's double submit: the contract names ``X-Baton-CSRF`` and the ``__Host-baton_csrf`` cookie, which
    pyfly's ``CsrfFilter`` cannot (its names are fixed). A bearer token is not a cookie session: no check."""

    def __init__(self, properties: BatonProperties) -> None:
        self._session_cookie = properties.cookie_name
        self._csrf_cookie = properties.csrf_cookie_name

    async def do_filter(self, request: Request, call_next: CallNext) -> Response:
        if (
            request.method in MUTATING
            and "authorization" not in request.headers
            and self._session_cookie in request.cookies
        ):
            header = request.headers.get("x-baton-csrf", "")
            cookie = request.cookies.get(self._csrf_cookie, "")
            if not header or not cookie or not hmac.compare_digest(header.encode(), cookie.encode()):
                checked_request_id(request)
                return problem_response(Forbidden("The X-Baton-CSRF header is missing or wrong."))
        return cast("Response", await call_next(request))


@component
@order(AUTHENTICATION_ORDER)
class BatonAuthenticationFilter(OncePerRequestFilter):
    """Resolves the caller before any controller runs and sets pyfly's security context for the rest of the chain."""

    def __init__(
        self,
        authenticator: CallerAuthenticator,
        properties: BatonProperties,
        refusals: RefusedCallRecorder | None = None,
        buckets: RateLimitBuckets | None = None,
        surface_refusals: Provider[SurfaceRefusals | None] | None = None,
    ) -> None:
        """``surface_refusals`` names whom to ask on a ``surface-disabled`` refusal (R38.25); without it the
        refusal names the surface only."""
        self._authenticator = authenticator
        self._cookie = properties.cookie_name
        self._refusals = refusals
        self._buckets = buckets if buckets is not None else RateLimitBuckets()
        self._surface_refusals = surface_refusals

    async def do_filter(self, request: Request, call_next: CallNext) -> Response:
        request_id = checked_request_id(request)
        if request.url.path.startswith(OWN_AUTHENTICATION_PREFIXES):
            return cast("Response", await call_next(request))
        try:
            principal = (
                None
                if (request.method, request.url.path) in SELF_AUTHENTICATING_OPERATIONS
                else await self._authenticate(request, request_id)
            )
        except (Unauthorized, Forbidden) as refused:
            await self._journal_refusal(request, refused, request_id)
            if isinstance(refused, Forbidden):
                namer = self._surface_refusals.get() if self._surface_refusals is not None else None
                if namer is not None:
                    refused = await namer.name_contacts(refused, request_id)
            return problem_response(refused)
        except Conflict as ended:  # an ended session's token (409 session-ended): no refusal to journal
            return problem_response(ended)
        if principal is not None:
            if not reaches(principal, request.method, request.url.path):
                return problem_response(
                    Forbidden("This console session reaches only its own pages; sign in again for the rest.")
                )
            principal = marked(principal, request.method, request.url.path)
        context = security_context_for(principal) if principal is not None else BatonSecurityContext()
        request.state.security_context = context
        request_context = RequestContext.current()
        if request_context is not None:
            request_context.security_context = context
        with SecurityContextHolder.using(context):
            return cast("Response", await call_next(request))

    async def _journal_refusal(self, request: Request, refused: Unauthorized | Forbidden, request_id: str) -> None:
        """``access.refused`` for an operation whose refusal the journal must show, when the refused credential
        still names its caller; the refusal answers either way. These refusals come before the rate limits, so each
        device's are journaled at most ``JOURNALED_REFUSALS_PER_DEVICE``: a stolen device's token replayed in a loop
        cannot grow the organization's chain or hold its head lock without bound."""
        operation = JOURNALED_REFUSALS.get((request.method, request.url.path))
        caller = refused_caller_of(refused)
        if operation is None or caller is None or self._refusals is None:
            return
        who = caller.device_id or caller.member_id or caller.org_id
        if await self._buckets.take(f"refused:{operation}:{caller.org_id}:{who}", JOURNALED_REFUSALS_PER_DEVICE):
            return
        try:
            await self._refusals.refused(caller, operation, str(refused.code), request_id)
        except Exception as error:  # the refusal answers even when its journal entry cannot be written
            _log.error(
                "refusal_journal_failed", operation=operation, request_id=request_id, error_type=type(error).__name__
            )

    async def _authenticate(self, request: Request, request_id: str) -> Principal | None:
        authorization = request.headers.get("authorization")
        if authorization is not None:
            scheme, _, value = authorization.partition(" ")
            if scheme.lower() != "bearer" or not value.strip():
                raise Unauthorized("Send the token as Authorization: Bearer btn_….")
            return await self._authenticator.authenticate_bearer(value.strip(), request_id)
        public = is_public(request.method, request.url.path)
        cookie = request.cookies.get(self._cookie)
        if cookie is not None:
            try:
                return await self._authenticator.authenticate_console_cookie(
                    cookie,
                    csrf=request.headers.get("x-baton-csrf"),
                    mutating=request.method in MUTATING,
                    request_id=request_id,
                )
            except Unauthorized:
                # A session that ended or idled out must not keep its browser from signing in again: on a public
                # operation (the sign-in steps read the cookie themselves) it counts as no caller.
                if public:
                    return None
                raise
        if public:
            return None
        raise Unauthorized


WORKERS: Final = "_PYFLY_WORKERS"
"""Where ``pyfly run`` and ``baton-server serve`` tell each worker how many workers the replica runs."""


def replica_workers() -> int:
    """How many workers this replica runs (``WORKERS``); 1 when it is unset or not a whole number above 0."""
    try:
        return max(1, int(os.environ.get(WORKERS, "1")))
    except ValueError:
        return 1


@dataclass(frozen=True, slots=True)
class Limit:
    """``tokens`` requests per ``seconds``, per key, on one replica. Each of the replica's workers keeps its own
    buckets, so each takes its share of the budget (:meth:`share`) and the replica never gives a key more than
    ``tokens``; a budget ``per_worker`` is each worker's whole instead."""

    tokens: int
    seconds: float
    per_worker: bool = False

    @property
    def rate(self) -> float:
        return self.tokens / self.seconds

    def share(self, workers: int) -> Limit:
        """One worker's part of the budget when the replica runs ``workers``: the budget over the worker count, at
        least 1, refilled at that part's pace."""
        if self.per_worker or workers <= 1:
            return self
        return dataclasses.replace(self, tokens=max(1, self.tokens // workers))


def refuse_workers_above(budgets: Mapping[str, Limit], workers: int) -> None:
    """Refuse a replica of more workers than a shared budget of ``budgets`` has tokens, naming the smallest: each worker
    takes at least 1 token (:meth:`Limit.share`), so such a replica would give a key more than its budget."""
    over = sorted(
        (limit.tokens, name) for name, limit in budgets.items() if not limit.per_worker and limit.tokens < workers
    )
    if over:
        tokens, name = over[0]
        raise ValueError(
            f"pyfly.server.workers asks for {workers} workers, but the shared rate budget {name} has {tokens} "
            f"tokens and each worker takes at least 1: run at most {tokens} workers a replica"
        )


MUTATIONS = Limit(50, 1, per_worker=True)
"""Throughput of a signed-in caller, whose token can be revoked: each worker's whole, so a device whose keep-alive
connection reaches one worker keeps it."""
CLAIMS_AND_CHECKS = Limit(20, 1, per_worker=True)
DEVICE_CODES = Limit(10, 600)
SIGN_IN_STARTS = Limit(20, 600)
"""Sign-in starts per client address, the console's and the broker's together: each may write a 10-minute login
attempt, and the deployment holds at most 1,000 (``console_login_attempts_cap``), so one address cannot fill them.
Shared by the replica's workers: an address reaching one worker gets that worker's share at once, then one every 600
seconds over the share (5, then one every 120 seconds, with 4 workers), and the replica as a whole stays within 20 at
once, then one every 30 seconds. Each refusal counts in ``baton_sign_in_starts_rate_limited_total`` by route."""
SIGN_IN_START_PATHS = SIGN_IN_ROUTES
"""The console's and the broker's sign-in starts: the routes that label the refusals' counter."""
CODE_ENTRY = Limit(5, 600, per_worker=True)
"""Device approvals per console session: each worker's whole, since the session is signed in, its keep-alive
connection reaches one worker, and a user code locks after 5 failed approvals; a share of 1 would hold a second
approval, or a retry after a typo, for 10 minutes."""
DISCOVERY = Limit(60, 60)
JOURNALED_REFUSALS_PER_DEVICE = Limit(5, 600)
"""Refusals at sign-in journaled per device and operation: 5 at once, then one every two minutes (EC-15)."""


class BucketMap:
    """One pyfly ``RateLimiter`` per key, at most ``capacity`` keys (the least recently used go first), each holding
    this worker's share of its limit among the replica's ``workers`` (the running replica's count by default)."""

    def __init__(self, capacity: int = 50_000, workers: int | None = None) -> None:
        self._capacity = capacity
        self._workers = workers if workers is not None else replica_workers()
        self._buckets: OrderedDict[str, RateLimiter] = OrderedDict()

    async def take(self, key: str, limit: Limit) -> int | None:
        """Take one token; ``None`` when allowed, else the seconds until one is available."""
        limit = limit.share(self._workers)
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = RateLimiter(max_tokens=limit.tokens, refill_rate=limit.rate)
            self._buckets[key] = bucket
            if len(self._buckets) > self._capacity:
                self._buckets.popitem(last=False)
        else:
            self._buckets.move_to_end(key)
        try:
            await bucket.acquire()
        except RateLimitException:
            return max(1, math.ceil((1.0 - bucket.available_tokens) / limit.rate))
        return None


@component
class RateLimitBuckets(BucketMap):
    """The replica's buckets as a bean, shared by the REST filter and the MCP tools (one budget per caller)."""


@component
@order(RATE_LIMIT_ORDER)
class RateLimitFilter(OncePerRequestFilter):
    """The REST limits; ``/mcp`` takes its tokens per tool call in the MCP dispatcher, from the same buckets (every
    MCP message is a POST, and only a tool call knows whether it reads, writes or claims)."""

    def __init__(
        self,
        properties: BatonProperties,
        buckets: RateLimitBuckets | None = None,
        metrics: BatonMetrics | None = None,
    ) -> None:
        self.exclude_patterns = ["/actuator/*", "/mcp"]
        self._trusted = properties.trusted_proxy_addresses
        self._buckets = buckets if buckets is not None else RateLimitBuckets()
        self._metrics = metrics

    def keys(self, request: Request) -> list[tuple[str, Limit]]:
        method, path = request.method, request.url.path
        principal = _principal_of(request)
        address = client_address(request, self._trusted) or "unknown"
        keys: list[tuple[str, Limit]] = []
        if method == "GET" and (path == "/v1/meta" or path.startswith("/.well-known/")):
            keys.append((f"discovery:{address}", DISCOVERY))
        if method == "POST" and path == "/v1/auth/device/code":
            keys.append((f"device-code:{address}", DEVICE_CODES))
        if method == "GET" and path in SIGN_IN_START_PATHS:
            keys.append((f"sign-in:{address}", SIGN_IN_STARTS))
        if principal is None:
            return keys
        actor = principal.token_id or principal.console_session_id or principal.member_id or principal.org_id
        if method == "POST" and path == "/v1/auth/device/approve" and principal.console_session_id is not None:
            keys.append((f"code-entry:{principal.org_id}:{principal.console_session_id}", CODE_ENTRY))
        if method == "POST" and path in ("/v1/claims", "/v1/checks"):
            session = principal.session_id or actor
            keys.append((f"claims:{principal.org_id}:{session}", CLAIMS_AND_CHECKS))
        if method in MUTATING:
            keys.append((f"mutations:{principal.org_id}:{actor}", MUTATIONS))
        return keys

    async def do_filter(self, request: Request, call_next: CallNext) -> Response:
        for key, limit in self.keys(request):
            wait = await self._buckets.take(key, limit)
            if wait is not None:
                if limit is SIGN_IN_STARTS and self._metrics is not None:
                    # keys() gives this limit only to a path of SIGN_IN_START_PATHS, so the label is one of the two.
                    self._metrics.sign_in_start_rate_limited(request.url.path)
                return problem_response(RateLimited(wait))
        return cast("Response", await call_next(request))
