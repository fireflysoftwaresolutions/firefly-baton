"""Sign-in over REST: the console's backend for frontend (``/auth/login``, ``/auth/callback``, ``/auth/logout``), the
choice of an organization (``/auth/organizations``, D160), the device authorization grant hosted by baton (RFC 8628)
and ``getMe`` (ADR 0009, ADR 0024, C-BE-03, C-BE-05).

Every ``/auth/*`` answer carries ``Cache-Control: no-store``. The callback sets the session and CSRF cookies
(``HttpOnly``, ``SameSite=Lax``, ``Path=/``, ``Secure`` with the ``__Host-`` names on an HTTPS origin) or, when the
sign-in fails, sets none and redirects to ``/sign-in?problem=<slug>``. For a person of several organizations it sets
the pending sign-in cookie (``HttpOnly``, ``SameSite=Strict``, 5 minutes) and a CSRF cookie the console reads to echo
(not ``HttpOnly``, D180), clears the session cookie and redirects to ``/choose-organization``; the choice sets the
session's cookies and clears the pending one. The device token endpoint answers RFC 8628 errors as ``{"error": …}``
with 400. No answer of the device flow carries ``verification_uri_complete`` (C-BE-05).
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, urlencode

from pyfly.container import rest_controller
from pyfly.cqrs import CommandBus, QueryBus
from pyfly.cqrs.exceptions import CommandProcessingException
from pyfly.kernel import PyFlyException
from pyfly.security import pre_authorize
from pyfly.web import (
    Body,
    Header,
    PathVar,
    QueryParam,
    Valid,
    get_mapping,
    patch_mapping,
    post_mapping,
    request_mapping,
)
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.configuration import BatonProperties
from baton_server.identity.adapters.web.bodies import (
    DeviceApprovalBody,
    MeUpdateBody,
    approval_body,
    device_body,
    me_body,
)
from baton_server.identity.adapters.web.support import AUTHENTICATED, PUBLIC, READ, ask
from baton_server.identity.application.device_login import DeviceCode, IssuedDeviceToken, OAuthDeviceError
from baton_server.identity.application.messages import (
    ApproveDevice,
    ChooseSignInOrganization,
    CompleteConsoleLogin,
    EndConsoleSession,
    GetDeviceApproval,
    GetMe,
    ListSignInOrganizations,
    PollDeviceToken,
    RequestDeviceCode,
    StartConsoleLogin,
    UpdateMe,
)
from baton_server.identity.application.outbound import ClientNetwork
from baton_server.identity.application.views import ChosenView, MeView, PendingSignInView, SignedInView
from baton_server.identity.domain.console import PENDING_LIFETIME, organization_slug
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.versions import etag, parse_if_match
from baton_server.shared.web.commands import Answer, CommandGateway
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.problems import unwrap
from baton_server.shared.web.security import checked_request_id, client_address, network_of

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
CLI_CLIENT = "baton-cli"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
_SIGN_IN_PROBLEM_OF = {
    ProblemType.MEMBERSHIP_INACTIVE.value: ProblemType.MEMBERSHIP_INACTIVE.value,
    ProblemType.UNAUTHORIZED.value: ProblemType.EXPIRED_TOKEN.value,
    ProblemType.VALIDATION.value: ProblemType.BAD_REQUEST.value,
    ProblemType.BAD_REQUEST.value: ProblemType.BAD_REQUEST.value,
}
"""The slug a refused sign-in redirects with; anything else, a missing invitation included, is ``access-denied``."""
SESSION_LIFETIME = 12 * 3600
_INSTALL_HASH = re.compile(r"^[0-9a-f]{64}$")
_COUNTRY = re.compile(r"^[A-Z]{2}$")
_MAX_FORM = 4096


async def _form(request: Request, allowed: frozenset[str]) -> dict[str, str]:
    """An ``application/x-www-form-urlencoded`` body: each field once, none outside ``allowed``."""
    raw = await request.body()
    if len(raw) > _MAX_FORM:
        raise ValidationFailed("The form is too large.", errors=[("", "too large")])
    fields: dict[str, str] = {}
    try:
        pairs = parse_qsl(raw.decode("utf-8"), keep_blank_values=True, strict_parsing=bool(raw), max_num_fields=20)
    except (ValueError, UnicodeDecodeError):
        raise ValidationFailed("The body is not a form.", errors=[("", "not form-encoded")]) from None
    for name, value in pairs:
        if name not in allowed:
            raise ValidationFailed(f"Unknown field {name}.", errors=[(f"/{name}", "unknown")])
        if name in fields:
            raise ValidationFailed(f"{name} is given twice.", errors=[(f"/{name}", "repeated")])
        fields[name] = value
    return fields


async def _send(commands: CommandBus, command: Any) -> Any:
    try:
        return await commands.send(command)
    except CommandProcessingException as wrapped:
        raise unwrap(wrapped) from wrapped


def _oauth_error(error: str, description: str) -> JSONResponse:
    return JSONResponse({"error": error, "error_description": description}, status_code=400, headers=NO_STORE)


def _me_answer(view: MeView) -> Answer:
    version = view.member.version if view.member is not None else 0
    return Answer(me_body(view), 200, {"ETag": etag(version), "Cache-Control": "no-store"})


@rest_controller
@request_mapping("")
class AuthController:
    def __init__(
        self, commands: CommandGateway, buses: CommandBus, queries: QueryBus, properties: BatonProperties
    ) -> None:
        self._commands = commands
        self._buses = buses
        self._queries = queries
        self._properties = properties
        self._sign_in_cookie = "__Host-baton_signin" if properties.secure_origin else "baton_signin"

    # -- the console's backend for frontend --------------------------------------------------------------------------

    @get_mapping("/auth/login")
    @pre_authorize(PUBLIC)
    async def console_login(
        self,
        request: Request,
        return_to: QueryParam[str | None] = None,
        step_up: QueryParam[str | None] = None,
        organization: QueryParam[str | None] = None,
    ) -> Response:
        if step_up not in (None, "true", "false"):
            raise ValidationFailed("step_up is true or false.", errors=[("/step_up", "not a boolean")])
        command = StartConsoleLogin(
            checked_request_id(request), return_to=return_to, step_up=step_up == "true", organization=organization
        )
        location: str = await _send(self._buses, command)
        return RedirectResponse(location, status_code=302, headers=NO_STORE)

    @get_mapping("/auth/callback")
    @pre_authorize(PUBLIC)
    async def console_callback(
        self,
        request: Request,
        code: QueryParam[str | None] = None,
        state: QueryParam[str | None] = None,
        error: QueryParam[str | None] = None,
    ) -> Response:
        if error is not None:
            return self._sign_in_failed(ProblemType.ACCESS_DENIED.value)
        command = CompleteConsoleLogin(
            checked_request_id(request),
            code or "",
            state or "",
            replaces_cookie=request.cookies.get(self._properties.cookie_name),
        )
        try:
            signed: SignedInView | PendingSignInView = await _send(self._buses, command)
        except PyFlyException as refused:
            return self._sign_in_failed(refused.code)
        if isinstance(signed, PendingSignInView):
            return self._pending_sign_in(signed)
        response = RedirectResponse(signed.return_to, status_code=302, headers=NO_STORE)
        self._set_session_cookies(response, signed)
        return response

    def _set_session_cookies(self, response: Response, signed: SignedInView) -> None:
        secure = self._properties.secure_origin
        for name, value in (
            (self._properties.cookie_name, signed.cookie),
            (self._properties.csrf_cookie_name, signed.csrf),
        ):
            response.set_cookie(
                name, value, max_age=SESSION_LIFETIME, path="/", secure=secure, httponly=True, samesite="lax"
            )

    def _pending_sign_in(self, pending: PendingSignInView) -> Response:
        """The chooser's cookies (D160, D180): the pending secret, which only the server reads, and its CSRF token,
        which the console reads to echo in ``X-Baton-CSRF``; a session cookie left from before goes."""
        location = "/choose-organization?" + urlencode({"return_to": pending.return_to})
        response = RedirectResponse(location, status_code=302, headers=NO_STORE)
        secure = self._properties.secure_origin
        lifetime = int(PENDING_LIFETIME.total_seconds())
        response.set_cookie(
            self._sign_in_cookie,
            pending.cookie,
            max_age=lifetime,
            path="/",
            secure=secure,
            httponly=True,
            samesite="strict",
        )
        response.set_cookie(
            self._properties.csrf_cookie_name,
            pending.csrf,
            max_age=lifetime,
            path="/",
            secure=secure,
            httponly=False,
            samesite="strict",
        )
        response.delete_cookie(self._properties.cookie_name, path="/", secure=secure, httponly=True, samesite="lax")
        return response

    @get_mapping("/auth/organizations")
    @pre_authorize(PUBLIC)
    async def list_sign_in_organizations(self, request: Request) -> JSONResponse:
        query = ListSignInOrganizations(checked_request_id(request), request.cookies.get(self._sign_in_cookie))
        view = await ask(self._queries, query)
        body: dict[str, Any] = {
            "items": [{"slug": organization.slug, "name": organization.name} for organization in view.organizations]
        }
        if view.email is not None:
            body["email"] = view.email
        return JSONResponse(body, headers=NO_STORE)

    @post_mapping("/auth/organizations/{slug}:choose")
    @pre_authorize(PUBLIC)
    async def choose_sign_in_organization(self, request: Request, slug: PathVar[str]) -> Response:
        command = ChooseSignInOrganization(
            checked_request_id(request),
            request.cookies.get(self._sign_in_cookie),
            request.headers.get("x-baton-csrf"),
            organization_slug(slug, field_name="slug") or slug,
        )
        chosen: ChosenView = await _send(self._buses, command)
        body = {
            "organization": {"slug": chosen.organization.slug, "name": chosen.organization.name},
            "return_to": chosen.signed.return_to,
        }
        response = JSONResponse(body, headers=NO_STORE)
        self._set_session_cookies(response, chosen.signed)
        secure = self._properties.secure_origin
        response.delete_cookie(self._sign_in_cookie, path="/", secure=secure, httponly=True, samesite="strict")
        return response

    @staticmethod
    def _sign_in_failed(slug: str | None) -> Response:
        """No cookie; the console shows the text of the slug (openapi ``consoleCallback``)."""
        problem = _SIGN_IN_PROBLEM_OF.get(slug or "", ProblemType.ACCESS_DENIED.value)
        return RedirectResponse("/sign-in?" + urlencode({"problem": problem}), status_code=302, headers=NO_STORE)

    @post_mapping("/auth/logout")
    @pre_authorize(AUTHENTICATED)
    async def console_logout(self, request: Request) -> Response:
        response = await self._commands.send(
            request, EndConsoleSession(current_principal()), lambda _: Answer(None, 204, NO_STORE)
        )
        secure = self._properties.secure_origin
        for name in (self._properties.cookie_name, self._properties.csrf_cookie_name):
            response.delete_cookie(name, path="/", secure=secure, httponly=True, samesite="lax")
        return response

    # -- the device authorization grant (RFC 8628) -------------------------------------------------------------------

    @post_mapping("/v1/auth/device/code")
    @pre_authorize(PUBLIC)
    async def request_device_code(self, request: Request) -> Response:
        fields = await _form(
            request,
            frozenset(
                {"client_id", "device_name", "platform", "os_version", "install_id_hash", "organization", "purpose"}
            ),
        )
        problems: list[tuple[str, str]] = []
        if fields.get("client_id") != CLI_CLIENT:
            problems.append(("/client_id", "not baton-cli"))
        name = fields.get("device_name", "")
        if not 1 <= len(name) <= 80:
            problems.append(("/device_name", "1 to 80 characters"))
        if fields.get("platform") not in ("macos", "windows", "linux"):
            problems.append(("/platform", "macos, windows or linux"))
        if not _INSTALL_HASH.match(fields.get("install_id_hash", "")):
            problems.append(("/install_id_hash", "64 lowercase hex characters"))
        os_version = fields.get("os_version")
        if os_version is not None and not 1 <= len(os_version) <= 60:
            problems.append(("/os_version", "1 to 60 characters"))
        organization = fields.get("organization")
        if organization is not None and not 2 <= len(organization) <= 63:
            problems.append(("/organization", "2 to 63 characters"))
        if fields.get("purpose", "device") not in ("device", "admin"):
            problems.append(("/purpose", "device or admin"))
        if problems:
            raise ValidationFailed("The device code request is not valid.", errors=problems)
        command = RequestDeviceCode(
            checked_request_id(request),
            device_name=name,
            platform=fields["platform"],
            install_id_hash=fields["install_id_hash"],
            network=self._network(request),
            os_version=os_version,
            organization=organization,
            purpose=fields.get("purpose", "device"),
        )
        code: DeviceCode = await _send(self._buses, command)
        body = {
            "device_code": code.device_code,
            "user_code": code.user_code,
            "verification_uri": code.verification_uri,
            "expires_in": code.expires_in,
            "interval": code.interval,
        }
        return JSONResponse(body, headers=NO_STORE)

    def _network(self, request: Request) -> ClientNetwork:
        """The caller's address, its /24 or /48, and a country only from a trusted proxy's header (C-BE-05)."""
        address = client_address(request, self._properties.trusted_proxy_addresses)
        country = None
        header = self._properties.geo.country_header
        peer = request.client.host if request.client else None
        if header is not None and peer in self._properties.trusted_proxy_addresses:
            value = request.headers.get(header, "").strip().upper()
            country = value if _COUNTRY.match(value) else None
        return ClientNetwork(address, network_of(address), country)

    @post_mapping("/v1/auth/device/token")
    @pre_authorize(PUBLIC)
    async def poll_device_token(self, request: Request) -> Response:
        try:
            fields = await _form(request, frozenset({"grant_type", "device_code", "client_id"}))
        except ValidationFailed:
            return _oauth_error("invalid_request", "The token request is not a valid form.")
        if fields.get("grant_type") != DEVICE_GRANT:
            return _oauth_error("unsupported_grant_type", "Only the device code grant is supported.")
        if fields.get("client_id") != CLI_CLIENT:
            return _oauth_error("invalid_client", "Unknown client.")
        device_code = fields.get("device_code", "")
        if not 1 <= len(device_code) <= 200:
            return _oauth_error("invalid_request", "device_code is required.")
        try:
            issued: IssuedDeviceToken = await _send(
                self._buses, PollDeviceToken(checked_request_id(request), device_code)
            )
        except OAuthDeviceError as refused:
            return _oauth_error(refused.error, refused.description)
        organization = issued.organization
        body = {
            "access_token": issued.access_token,
            "token_type": "Bearer",
            "expires_in": issued.expires_in,
            "token_kind": issued.token_kind.value,
            "device": device_body(issued.device),
            "organization": {
                "id": encode("org", organization.id),
                "slug": organization.slug,
                "name": organization.name,
            },
        }
        return JSONResponse(body, headers=NO_STORE)

    @get_mapping("/v1/auth/device/requests/{user_code}")
    @pre_authorize(READ)
    async def get_device_approval(self, user_code: PathVar[str]) -> JSONResponse:
        view = await ask(self._queries, GetDeviceApproval(current_principal(), user_code))
        return JSONResponse(approval_body(view), headers=NO_STORE)

    @post_mapping("/v1/auth/device/approve")
    @pre_authorize(READ)
    async def approve_device(self, request: Request, body: Valid[Body[DeviceApprovalBody]]) -> Response:
        command = ApproveDevice(current_principal(), body.user_code, body.approve, body.device_name)
        return await self._commands.send(request, command, lambda _: Answer(None, 204))

    # -- the caller --------------------------------------------------------------------------------------------------

    @get_mapping("/v1/me")
    @pre_authorize(READ)
    async def get_me(self, request: Request) -> JSONResponse:
        csrf = request.cookies.get(self._properties.csrf_cookie_name)
        view = await ask(self._queries, GetMe(current_principal(), csrf))
        return JSONResponse(me_body(view), headers={"Cache-Control": "no-store"})

    @patch_mapping("/v1/me")
    @pre_authorize(READ)
    async def update_me(
        self, request: Request, body: Valid[Body[MeUpdateBody]], if_match: Header[str | None] = None
    ) -> Response:
        """Console only (the service refuses every other surface), so an agent never renames its member."""
        command = UpdateMe(
            current_principal(), parse_if_match(if_match), display_name=body.display_name, time_zone=body.time_zone
        )
        return await self._commands.send(request, command, _me_answer)
