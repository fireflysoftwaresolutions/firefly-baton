"""OAuth connectors at ``/mcp``: a verified access token of the authorization server becomes the member's principal
(contracts/mcp-auth.md "Token validation"; R38.6, C-SE-02, C-SE-04, C-BE-06).

The MCP authentication filter verifies the JWT (signature, issuer, audience, times, type, client) and hands over a
``ConnectorSignIn``. This service then:

1. finds the organization (a deployment serves one) and the active member whose issuer and subject the token names;
2. refuses a sign-in older than the revocation watermark of (member, client), so a revoked connector stays revoked
   even while the vendor still refreshes its tokens (TM-13, AB-23);
3. finds the member's ``connector`` device of that client, or registers it at the first call: its host comes from
   the pre-registered client, or from the redirect URIs the authorization server holds for a dynamically registered
   one; a client whose host baton cannot tell is refused, and the new connector is announced to its member
   (``DeviceRegistered``, the inbox's notice with a revoke link);
4. checks that the host's surface family is switched on (D31) and resolves the agent ``mcp:<host>``.

The principal is cached for two seconds per replica (``PrincipalCache``); deactivating the member evicts it.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from urllib.parse import urlsplit

from pyfly.container import service

from baton_protocol.problems import ProblemType
from baton_server.identity.application.authentication import PrincipalCache, _in_unit
from baton_server.identity.application.outbound import ConnectorClientDirectory
from baton_server.identity.application.ports import (
    AgentRepository,
    ConnectorRevocationStore,
    DeviceRepository,
    MemberRepository,
    OrganizationRepository,
)
from baton_server.identity.domain.devices import Agent, Device
from baton_server.identity.domain.events import DeviceRegistered
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Unauthorized
from baton_server.shared.kernel.events import ChainRef
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import Principal, PrincipalKind, Scope, Surface
from baton_server.shared.kernel.transactions import TransactionSettings

# The pre-registered public clients of the realm (deploy/keycloak/realm-baton.json) and the host each one is.
PRE_REGISTERED_HOSTS: dict[str, str] = {
    "baton-claude": "claude-ai",
    "baton-claude-code": "claude-code",
    "baton-codex": "codex",
    "baton-vscode": "vscode",
}
# The redirect hosts dynamic registration accepts (the Trusted Hosts policy) and the vendor each one belongs to.
VENDOR_OF_REDIRECT_HOST: dict[str, str] = {
    "claude.ai": "claude-ai",
    "claude.com": "claude-ai",
    "chatgpt.com": "chatgpt",
    "chat.openai.com": "chatgpt",
}
SURFACE_OF_HOST: dict[str, Surface] = {
    "claude-ai": Surface.CLAUDE_CONNECTORS,
    "claude-desktop": Surface.CLAUDE_CONNECTORS,
    "chatgpt": Surface.CHATGPT_APP,
    "claude-code": Surface.LOCAL,
    "codex": Surface.LOCAL,
    "vscode": Surface.LOCAL,
}
# No token accepted at /mcp carries these (ADR 0024, C-BE-08, C-BE-33), whatever the authorization server granted.
NEVER_AT_MCP: frozenset[Scope] = frozenset({Scope.ADMIN, Scope.IMPORT, Scope.JOURNAL_EXPORT})
TOKEN_KIND = "oauth"  # noqa: S105 - the principal's token kind at /mcp, not a secret
TOUCH_INTERVAL = dt.timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class ConnectorSignIn:
    """What a verified connector access token says: who signed in, where, through which client, when, and the baton
    scopes its OAuth scopes grant."""

    issuer: str
    subject: str
    client_id: str
    auth_time: dt.datetime
    scopes: frozenset[Scope]

    def cache_key(self) -> tuple[str, str, str, str, tuple[str, ...]]:
        return (
            self.issuer,
            self.subject,
            self.client_id,
            self.auth_time.isoformat(),
            tuple(sorted(scope.value for scope in self.scopes)),
        )


def vendor_of(redirect_uris: tuple[str, ...]) -> str | None:
    """The one vendor whose hosts every HTTPS redirect URI names, or None when they name none, several, or another."""
    vendors: set[str] = set()
    for uri in redirect_uris:
        parts = urlsplit(uri)
        vendor = VENDOR_OF_REDIRECT_HOST.get((parts.hostname or "").lower()) if parts.scheme == "https" else None
        if vendor is None:
            return None
        vendors.add(vendor)
    return vendors.pop() if len(vendors) == 1 else None


@service
class ConnectorTokenAuthenticator:
    """Resolves a verified connector sign-in into the member's principal at ``/mcp``."""

    def __init__(
        self,
        organizations: OrganizationRepository,
        members: MemberRepository,
        devices: DeviceRepository,
        agents: AgentRepository,
        watermarks: ConnectorRevocationStore,
        clients: ConnectorClientDirectory,
        journal: Journal,
        facts: FactPublisher,
        clock: DatabaseClock,
        cache: PrincipalCache,
    ) -> None:
        self._organizations = organizations
        self._members = members
        self._devices = devices
        self._agents = agents
        self._watermarks = watermarks
        self._clients = clients
        self._journal = journal
        self._facts = facts
        self._clock = clock
        self._cache = cache

    async def authenticate(self, sign_in: ConnectorSignIn, request_id: str, network: str | None = None) -> Principal:
        key = sign_in.cache_key()
        cached = self._cache.get_connector(key)
        if cached is not None:
            return cached
        organizations = await _in_unit(
            TransactionSettings.resolver(request_id), self._organizations.list_ids, read_only=True
        )
        if len(organizations) != 1:
            raise Unauthorized("This deployment has no single organization to connect to.")
        org_id = organizations[0]

        async def resolve() -> Principal:
            return await self._principal(org_id, sign_in, network)

        principal = await _in_unit(TransactionSettings.system(org_id, request_id), resolve)
        self._cache.put_connector(key, principal)
        return principal

    async def _principal(self, org_id: uuid.UUID, sign_in: ConnectorSignIn, network: str | None) -> Principal:
        member = await self._members.find_by_oidc(org_id, sign_in.issuer, sign_in.subject)
        if member is None:
            raise Unauthorized("No member of this organization signed in with this account.")
        if not member.active:
            raise Unauthorized("The membership is not active.", slug=ProblemType.MEMBERSHIP_INACTIVE)
        organization = await self._organizations.get(org_id)
        if organization is None:
            raise Unauthorized("Unknown organization.")
        not_before = await self._watermarks.not_before(org_id, member.id, sign_in.client_id)
        if not_before is not None and sign_in.auth_time < not_before:
            raise Unauthorized(
                "This connector was revoked; sign in again at the vendor to connect it.", slug=ProblemType.TOKEN_REVOKED
            )
        now = await self._clock.now()
        attribution = Attribution(
            org_id=org_id, trust=TrustLevel.MCP_CONNECTOR, member_id=member.id, device_label=DeviceLabel.CONNECTOR
        )
        device = await self._devices.find_connector(org_id, member.id, sign_in.client_id)
        if device is None or not device.active:
            vendor = await self._host_of(sign_in.client_id)
            if vendor is None:
                raise Unauthorized("The connector's client is not one baton knows.")
            organization.require_surface(SURFACE_OF_HOST[vendor])
            device = await self._register(org_id, member.id, sign_in.client_id, vendor, now, attribution, network)
        elif device.last_seen_at is None or now - device.last_seen_at >= TOUCH_INTERVAL:
            await self._devices.touch(org_id, device.id, now)
        device_host = device.connector_host or "other"
        surface = SURFACE_OF_HOST.get(device_host)
        if surface is None:
            raise Unauthorized("The connector's client is not one baton knows.")
        organization.require_surface(surface)
        agent = await self._agent(org_id, member.id, device_host, now, attribution, device.id)
        return Principal(
            org_id=org_id,
            kind=PrincipalKind.MEMBER,
            scopes=sign_in.scopes - NEVER_AT_MCP,
            trust=TrustLevel.MCP_CONNECTOR,
            surface=surface,
            member_id=member.id,
            agent_id=agent.id,
            device_id=device.id,
            device_label=DeviceLabel.CONNECTOR,
            token_kind=TOKEN_KIND,
            org_role=member.org_role,
        )

    async def _host_of(self, client_id: str) -> str | None:
        """A pre-registered client's host, else the vendor of the redirect URIs the authorization server holds for a
        dynamically registered one (looked up only when its connector device is created)."""
        known = PRE_REGISTERED_HOSTS.get(client_id)
        if known is not None:
            return known
        return vendor_of(await self._clients.redirect_uris(client_id) or ())

    async def _register(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        client_id: str,
        host: str,
        now: dt.datetime,
        attribution: Attribution,
        network: str | None,
    ) -> Device:
        """The member's connector device of this client, at its first call (R38.6), announced to its member."""
        device, events = Device.register_connector(
            org_id=org_id, device_id=uuid7(), member_id=member_id, host=host, now=now, client_id=client_id
        )
        await self._devices.add(device)
        await self._journal.record(org_id, ChainRef.organization(org_id), events, _with_device(attribution, device.id))
        await self._facts.publish(
            DeviceRegistered(
                org_id=org_id,
                member_id=member_id,
                device_id=device.id,
                kind=device.kind.value,
                host=host,
                network=network,
            )
        )
        return device

    async def _agent(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        host: str,
        now: dt.datetime,
        attribution: Attribution,
        device_id: uuid.UUID,
    ) -> Agent:
        host_kind = f"mcp:{host}"
        agent = await self._agents.find(
            org_id, member_id=member_id, service_account_id=None, host_kind=host_kind, label=""
        )
        if agent is not None:
            return agent
        agent, events = Agent.register(
            org_id=org_id, agent_id=uuid7(), host_kind=host_kind, label="", now=now, member_id=member_id
        )
        await self._agents.add(agent)
        await self._journal.record(org_id, ChainRef.organization(org_id), events, _with_device(attribution, device_id))
        return agent

    def evict_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> None:
        self._cache.evict_member(org_id, member_id)


def _with_device(attribution: Attribution, device_id: uuid.UUID) -> Attribution:
    return Attribution(
        org_id=attribution.org_id,
        trust=attribution.trust,
        member_id=attribution.member_id,
        device_id=device_id,
    )


__all__ = [
    "NEVER_AT_MCP",
    "PRE_REGISTERED_HOSTS",
    "SURFACE_OF_HOST",
    "ConnectorSignIn",
    "ConnectorTokenAuthenticator",
    "vendor_of",
]
