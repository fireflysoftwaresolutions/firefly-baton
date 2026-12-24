"""A revoked connector loses its sign-ins at the authorization server too (contracts/mcp-auth.md "Revocation
watermark"; C-SE-04, TM-13, AB-23).

baton's own control is the watermark per (member, client): a JWT signed in before it is refused at ``/mcp``. On top
of it, once a revocation has committed, baton asks the authorization server to revoke the member's consent and
sessions for that client, so the vendor's refresh tokens stop working there as well:

- revoking an OAuth connector device (``DeviceRevoked``, its watermark set by ``DeviceService.revoke``);
- deactivating a member (``MemberDeactivated``, or ``MemberDeactivatedWithoutHandoff`` for a member deactivated again
  after a restore with no successor): in the deactivation's own unit every OAuth connector client of the member gets
  its watermark, so a later reactivation does not bring back a sign-in from before it; after the commit each of those
  clients is revoked at the authorization server.

The authorization server's user is the realm user the broker's first sign-in made for the member: its username and
its ``baton_member`` attribute are the member's ``mbr_`` id. The member's subject at the console's provider names no
realm user and is never used. A realm with no user for the member revokes nothing, and that is journaled as not
revoked.

The call runs after the commit, outside the unit, so a slow or unreachable authorization server never holds or
undoes the revocation. It is tried up to three times, 1 and then 4 seconds apart, while the authorization server
cannot be reached or asks to come back; a refusal for good is not retried. Each outcome is journaled as
``operation.reported`` (kind ``connector_sessions_revoked`` or ``connector_sessions_not_revoked``, target the client
id) on the organization's chain, so an admin sees a revocation the authorization server did not take, which the
watermark still holds.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable

from pyfly.container import service
from pyfly.context.events import app_event_listener
from pyfly.data.transaction import TransactionPhase
from pyfly.logging import get_logger

from baton_server.identity.application.authentication import _in_unit
from baton_server.identity.application.outbound import (
    AuthorizationServerRefusal,
    ConnectorSessionRevoker,
    RevocationOutcome,
)
from baton_server.identity.application.ports import ConnectorRevocationStore, DeviceRepository
from baton_server.identity.domain.devices import ConnectorAuth, Device, DeviceKind
from baton_server.identity.domain.events import DeviceRevoked, MemberDeactivated, MemberDeactivatedWithoutHandoff
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Unavailable
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings

ATTEMPTS = 3
BACKOFF_SECONDS = (1.0, 4.0)
PAGE = 200
REQUEST_ID = "connector-session-revocation"
REVOKED_KIND = "connector_sessions_revoked"
NOT_REVOKED_KIND = "connector_sessions_not_revoked"

_log = get_logger(__name__)


def oauth_client_of(device: Device) -> str | None:
    """The OAuth client of a member's connector device, or None for any other device."""
    if (
        device.kind is DeviceKind.CONNECTOR
        and device.connector_auth is ConnectorAuth.OAUTH
        and device.member_id is not None
        and device.mcp_client_id
    ):
        return device.mcp_client_id
    return None


@service
class ConnectorSessionRevocations:
    def __init__(
        self,
        devices: DeviceRepository,
        watermarks: ConnectorRevocationStore,
        revoker: ConnectorSessionRevoker,
        journal: Journal,
        clock: DatabaseClock,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._devices = devices
        self._watermarks = watermarks
        self._revoker = revoker
        self._journal = journal
        self._clock = clock
        self._sleep = sleep

    @app_event_listener
    async def on_member_deactivated(self, fact: MemberDeactivated) -> None:
        """In the deactivation's unit: the watermark of each of the member's OAuth connector clients."""
        await self._watermark_clients(fact.org_id, fact.member_id)

    @app_event_listener(phase=TransactionPhase.AFTER_COMMIT)
    async def after_member_deactivated(self, fact: MemberDeactivated) -> None:
        await self._revoke_clients(fact.org_id, fact.member_id)

    @app_event_listener
    async def on_member_deactivated_without_handoff(self, fact: MemberDeactivatedWithoutHandoff) -> None:
        """A member deactivated again after a restore with no successor: as ``on_member_deactivated``."""
        await self._watermark_clients(fact.org_id, fact.member_id)

    @app_event_listener(phase=TransactionPhase.AFTER_COMMIT)
    async def after_member_deactivated_without_handoff(self, fact: MemberDeactivatedWithoutHandoff) -> None:
        await self._revoke_clients(fact.org_id, fact.member_id)

    async def _watermark_clients(self, org_id: uuid.UUID, member_id: uuid.UUID) -> None:
        now = await self._clock.now()
        for client_id in await self._oauth_clients(org_id, member_id):
            await self._watermarks.put(org_id, member_id, client_id, now)

    async def _revoke_clients(self, org_id: uuid.UUID, member_id: uuid.UUID) -> None:
        clients = await _in_unit(
            TransactionSettings.system(org_id, REQUEST_ID),
            lambda: self._oauth_clients(org_id, member_id),
            read_only=True,
        )
        for client_id in clients:
            await self.revoke(org_id, member_id, client_id)

    @app_event_listener(phase=TransactionPhase.AFTER_COMMIT)
    async def after_device_revoked(self, fact: DeviceRevoked) -> None:
        async def read() -> Device | None:
            return await self._devices.get(fact.org_id, fact.device_id)

        device = await _in_unit(TransactionSettings.system(fact.org_id, REQUEST_ID), read, read_only=True)
        client_id = oauth_client_of(device) if device is not None else None
        if device is None or client_id is None or device.member_id is None:
            return
        await self.revoke(fact.org_id, device.member_id, client_id)

    async def revoke(self, org_id: uuid.UUID, member_id: uuid.UUID, client_id: str) -> RevocationOutcome | None:
        """Revoke the member's sessions for one client at the authorization server, retried while it may pass, and
        journal the outcome. None when the authorization server did not take it; ``NO_ACCOUNT`` when it holds no
        user for the member. Only ``REVOKED`` and ``NOTHING_TO_REVOKE`` (the member's realm user holds nothing for
        the client) are journaled as revoked."""
        outcome = await self._attempt(member_id, client_id)
        if outcome is RevocationOutcome.NOT_CONFIGURED:
            return outcome
        revoked = outcome in (RevocationOutcome.REVOKED, RevocationOutcome.NOTHING_TO_REVOKE)
        if not revoked:
            _log.warning(
                "connector sessions not revoked at the authorization server",
                client_id=client_id,
                outcome=outcome.value if outcome is not None else "failed",
            )
        await self._journal_outcome(org_id, client_id, REVOKED_KIND if revoked else NOT_REVOKED_KIND)
        return outcome

    async def _attempt(self, member_id: uuid.UUID, client_id: str) -> RevocationOutcome | None:
        for attempt in range(ATTEMPTS):
            try:
                return await self._revoker.revoke_offline_sessions(member_id, client_id)
            except AuthorizationServerRefusal:
                return None
            except Unavailable:
                if attempt + 1 < ATTEMPTS:
                    await self._sleep(BACKOFF_SECONDS[attempt])
        return None

    async def _journal_outcome(self, org_id: uuid.UUID, client_id: str, kind: str) -> None:
        async def work() -> None:
            event = EntryDraft("operation.reported", "org", org_id, {"kind": kind, "target": client_id})
            await self._journal.record(org_id, ChainRef.organization(org_id), [event], Attribution.system(org_id))

        await _in_unit(TransactionSettings.system(org_id, REQUEST_ID), work)

    async def _oauth_clients(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[str]:
        """The clients of the member's active OAuth connector devices, each once, in device order."""
        clients: dict[str, None] = {}
        page = PageRequest(limit=PAGE)
        while True:
            chunk = await self._devices.list(org_id, page, member_id=member_id, status="active")
            for device in chunk.items:
                client_id = oauth_client_of(device)
                if client_id is not None:
                    clients[client_id] = None
            if chunk.next_cursor is None:
                return list(clients)
            page = PageRequest.of(PAGE, chunk.next_cursor)
