"""``GET /v1/meta`` (``getMeta``): public service information, the authentication endpoints and the limits baton
enforces, for the CLI's outage probe, ``baton doctor``, the readiness check of the end-to-end harness and the
console's signed-out pages.

The answer names the deployment's organization only when the deployment holds exactly one (v1's shape; a deployment
bootstrapped with ``--allow-additional`` names none), read in a unit bound to that organization so row-level security
shows its row. ``time`` is the database's clock. The ``journal`` block (the head, the oldest position ``as_of`` can read
and its commit time, the organization's retention and legal hold, R51.5) comes from the same bound unit, for the one
organization only and once it has a journal position.
"""

from __future__ import annotations

import datetime as dt
import re
import secrets
import time
import uuid
from dataclasses import dataclass
from importlib import metadata
from typing import Any, Literal

from pyfly.container import rest_controller, service
from pyfly.core import Config
from pyfly.data.transaction import TransactionTemplate
from pyfly.security import pre_authorize
from pyfly.web import QueryParam, get_mapping, request_mapping
from starlette.responses import JSONResponse

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.configuration import BatonProperties
from baton_server.coordination.application.api import MAX_PATHS_PER_CHECK, MAX_PATTERNS, MAX_WAITERS
from baton_server.identity.application.api import IdentityApi, Organization, SignInProvider
from baton_server.journal.application.api import Journal, JournalExtent
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import BadRequest
from baton_server.shared.kernel.pagination import MAX_LIMIT
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.web.problems import request_id

SERVICE = "firefly-baton"
API_VERSIONS = ("v1",)
MCP_SWITCH = "baton.surfaces.mcp"
DEVICE_AUTHORIZATION_PATH = "/v1/auth/device/code"
CONSOLE_LOGIN_PATH = "/auth/login"
PROTECTED_RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource/mcp"
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
PROVIDERS_ON_SECONDS = 30.0
"""How long a replica keeps whether any organization's provider is on (``Meta.auth.organization_providers``)."""
monotonic = time.monotonic
"""The replica's own clock for that half minute (a test replaces it here, never in ``time``)."""


@dataclass(frozen=True, slots=True)
class Limits:
    """The limits a client can plan for: patterns per claim, paths per check, waiters per resource, page size."""

    patterns_per_claim: int = MAX_PATTERNS
    paths_per_check: int = MAX_PATHS_PER_CHECK
    waiters_per_resource: int = MAX_WAITERS
    page_max: int = MAX_LIMIT

    def body(self) -> dict[str, int]:
        return {
            "patterns_per_claim": self.patterns_per_claim,
            "paths_per_check": self.paths_per_check,
            "waiters_per_resource": self.waiters_per_resource,
            "page_max": self.page_max,
        }


def auth_body(
    properties: BatonProperties,
    *,
    mcp: bool,
    organization_providers: bool = False,
    organization_provider: SignInProvider | Literal["unasked"] | None = "unasked",
) -> dict[str, Any]:
    """``Meta.auth``: absolute URLs on the public origin; the issuer and its name only when OIDC is configured, the
    MCP resource and its metadata only while ``/mcp`` is served; whether any organization's provider is on (the
    sign-in page then asks for the email first, R61.6); and, when the request named an organization, its provider
    while on, else null."""
    origin = properties.public_url
    body: dict[str, Any] = {}
    if properties.oidc.issuer is not None:
        body["oidc_issuer"] = properties.oidc.issuer
    body["device_authorization_endpoint"] = origin + DEVICE_AUTHORIZATION_PATH
    body["console_login"] = origin + CONSOLE_LOGIN_PATH
    body["identity_provider_name"] = properties.oidc.provider_name
    if mcp:
        body["mcp_resource"] = properties.mcp_resource
        body["protected_resource_metadata"] = origin + PROTECTED_RESOURCE_METADATA_PATH
    body["organization_providers"] = organization_providers
    if organization_provider != "unasked":
        provider = organization_provider
        body["organization_provider"] = (
            {"id": encode("idp", provider.id), "kind": provider.kind, "name": provider.name}
            if provider is not None
            else None
        )
    return body


def journal_body(organization: Organization, extent: JournalExtent) -> dict[str, Any] | None:
    """``Meta.journal``: None while the organization has no journal position (nothing for ``as_of`` to read)."""
    if extent.oldest_committed_at is None:
        return None
    return {
        "head_position": extent.head,
        "oldest_position": extent.oldest,
        "oldest_as_of": format_time(extent.oldest_committed_at),
        "retention_months": organization.retention_months,
        "legal_hold": organization.legal_hold,
    }


def meta_body(
    properties: BatonProperties,
    *,
    version: str,
    now: dt.datetime,
    organization: Organization | None,
    mcp: bool,
    limits: Limits = Limits(),
    journal: dict[str, Any] | None = None,
    organization_providers: bool = False,
    organization_provider: SignInProvider | Literal["unasked"] | None = "unasked",
) -> dict[str, Any]:
    """The contract's ``Meta``; ``journal`` is left out when None."""
    body: dict[str, Any] = {
        "service": SERVICE,
        "version": version,
        "api_versions": list(API_VERSIONS),
        "time": format_time(now),
        "organization": {"name": organization.name, "slug": organization.slug} if organization is not None else None,
        "auth": auth_body(
            properties,
            mcp=mcp,
            organization_providers=organization_providers,
            organization_provider=organization_provider,
        ),
        "limits": limits.body(),
    }
    if journal is not None:
        body["journal"] = journal
    return body


def _mcp_served(config: Config) -> bool:
    return str(config.get(MCP_SWITCH, "true")).strip().lower() != "false"


def _unit_request_id() -> str:
    """The request's id for the units' settings, or a fresh one where it has none a unit accepts."""
    found = request_id()
    return found if found != "req-none" and _REQUEST_ID.match(found) else f"req-{secrets.token_hex(8)}"


@service
class ServiceInformation:
    """What ``getMeta`` answers, read in two read-only units: the deployment's organizations and the database time
    in a resolver unit, then the one organization and its journal extent in a unit bound to it."""

    def __init__(
        self, properties: BatonProperties, identity: IdentityApi, journal: Journal, clock: DatabaseClock, config: Config
    ) -> None:
        self._properties = properties
        self._identity = identity
        self._journal = journal
        self._clock = clock
        self._mcp = _mcp_served(config)
        self._version = metadata.version("firefly-baton-server")
        self._providers_on: tuple[float, bool] | None = None

    async def describe(self, organization_slug: str | None = None) -> dict[str, Any]:
        unit = _unit_request_id()
        named: uuid.UUID | None = None
        with bind_transaction_settings(TransactionSettings.resolver(unit)):
            async with TransactionTemplate().transaction(read_only=True):
                organization_ids = await self._identity.organization_ids()
                now = await self._clock.now()
                if organization_slug is not None:
                    named = await self._identity.organization_id_by_slug(organization_slug)
        organization, journal = await self._only_organization(organization_ids, unit)
        provider: SignInProvider | Literal["unasked"] | None = "unasked"
        if organization_slug is not None:
            provider = await self._provider_of(named, unit) if named is not None else None
        return meta_body(
            self._properties,
            version=self._version,
            now=now,
            organization=organization,
            mcp=self._mcp,
            journal=journal,
            organization_providers=await self._any_provider_on(organization_ids, unit),
            organization_provider=provider,
        )

    async def _provider_of(self, org_id: uuid.UUID, unit: str) -> SignInProvider | None:
        with bind_transaction_settings(TransactionSettings.system(org_id, unit)):
            async with TransactionTemplate().transaction(read_only=True):
                return await self._identity.sign_in_provider(org_id)

    async def _any_provider_on(self, organization_ids: list[uuid.UUID], unit: str) -> bool:
        """Whether any organization's provider is on, each read in a read-only unit bound to it (row-level security
        hides the others' from a resolver unit). A v1 deployment holds one organization (``Meta.organization``), so
        the pass is one read; it is kept ``PROVIDERS_ON_SECONDS`` per replica, so this public answer costs at most
        one pass a half minute however often it is asked."""
        kept = self._providers_on
        moment = monotonic()
        if kept is not None and moment - kept[0] < PROVIDERS_ON_SECONDS:
            return kept[1]
        found = False
        for org_id in organization_ids:
            if await self._provider_of(org_id, unit) is not None:
                found = True
                break
        self._providers_on = (moment, found)
        return found

    async def _only_organization(
        self, organization_ids: list[uuid.UUID], unit: str
    ) -> tuple[Organization | None, dict[str, Any] | None]:
        if len(organization_ids) != 1:
            return None, None
        with bind_transaction_settings(TransactionSettings.system(organization_ids[0], unit)):
            async with TransactionTemplate().transaction(read_only=True):
                organization = await self._identity.organization(organization_ids[0])
                extent = await self._journal.extent(organization_ids[0])
        return organization, journal_body(organization, extent)


@rest_controller
@request_mapping("/v1")
class MetaController:
    def __init__(self, information: ServiceInformation) -> None:
        self._information = information

    @get_mapping("/meta")
    @pre_authorize("permitAll")
    async def get_meta(self, organization: QueryParam[str | None] = None) -> JSONResponse:
        """``organization`` is the slug of ``/sign-in?org=``: its provider is named while on, else null; an unknown
        slug answers null too, so a slug cannot be probed."""
        if organization is not None and not _SLUG.fullmatch(organization):
            raise BadRequest("organization is an organization's slug.")
        return JSONResponse(await self._information.describe(organization))
