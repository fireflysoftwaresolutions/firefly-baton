"""Registration abuse: the hourly cleanup of connector clients nobody uses, and the notice before the registration
cap is reached (contracts/mcp-auth.md "Client registration per host"; C-SE-06, TM-26, AB-22).

claude.ai and ChatGPT register a client of their own at the authorization server through anonymous dynamic
registration, one per member who adds the connector. Anyone who passes the registration policies can register one,
and the realm's Max Clients limit, which counts every client of the realm, then refuses new registrations for
everyone. Every hour, on one replica (pyfly's cluster lock), this job:

1. reads the realm's clients and picks the registered connector clients: a random client id (the authorization
   server's own id), public, consent required, the MCP audience scope, every redirect URI on one vendor's hosts, and
   none of baton's pre-registered clients;
2. counts a client as used while a member has an active OAuth connector device for it in baton, or anyone holds an
   online or offline session of it at the authorization server;
3. marks an unused client with the moment it was first found unused (a client attribute, so every replica and every
   restart sees it), clears the mark when the client is used again, and deletes a client unused for 24 hours,
   journaled as ``operation.reported`` (kind ``registered_client_deleted``, target the client id);
4. when the realm holds 80 percent of its cap or more, puts a notice in every active admin's inbox, at most once a
   day while it stays there, and again at once when it falls below and comes back.
"""

from __future__ import annotations

import datetime as dt
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from pyfly.container import service
from pyfly.logging import get_logger
from pyfly.scheduling import scheduled

from baton_protocol.ids import encode
from baton_server.identity.application.authentication import _in_unit
from baton_server.identity.application.connector_revocations import oauth_client_of
from baton_server.identity.application.connectors import PRE_REGISTERED_HOSTS, vendor_of
from baton_server.identity.application.outbound import RealmClients, RegisteredClient, RegisteredClients
from baton_server.identity.application.ports import DeviceRepository, MemberRepository, OrganizationRepository
from baton_server.inbox.application.api import InboxApi, InboxKind
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole
from baton_server.shared.kernel.transactions import TransactionSettings

UNUSED_FOR = dt.timedelta(hours=24)
NOTICE_NUMERATOR, NOTICE_DENOMINATOR = 4, 5
NOTICE_EVERY_SECONDS = 24 * 3600.0
PAGE = 500
REQUEST_ID = "job-registered-client-cleanup"
DELETED_KIND = "registered_client_deleted"

_log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class CleanupRun:
    """What one run did: the client ids it deleted and marked unused, the realm's count against its cap, and whether
    it put the notice in the admins' inboxes."""

    deleted: tuple[str, ...]
    marked: tuple[str, ...]
    total: int
    cap: int
    noticed: bool


def near_cap(total: int, cap: int) -> bool:
    """80 percent of the cap or more, in whole numbers."""
    return total * NOTICE_DENOMINATOR >= cap * NOTICE_NUMERATOR


def is_connector_registration(client: RegisteredClient) -> bool:
    """A client a vendor registered for a connector: none of baton's own clients, every redirect on one vendor."""
    return client.client_id not in PRE_REGISTERED_HOSTS and vendor_of(client.redirect_uris) is not None


@service
class RegisteredClientCleanup:
    def __init__(
        self,
        organizations: OrganizationRepository,
        devices: DeviceRepository,
        members: MemberRepository,
        clients: RegisteredClients,
        inbox: InboxApi,
        journal: Journal,
        clock: DatabaseClock,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._organizations = organizations
        self._devices = devices
        self._members = members
        self._clients = clients
        self._inbox = inbox
        self._journal = journal
        self._clock = clock
        self._monotonic = monotonic
        self._noticed_at: float | None = None

    @scheduled(cron="23 * * * *", lock="baton.registered-client-cleanup", lock_ttl=dt.timedelta(minutes=50))
    async def run(self) -> CleanupRun | None:
        """One cleanup of the realm's registered connector clients; None when no admin client is configured."""
        realm = await self._clients.inventory()
        if realm is None:
            return None
        organizations = await _in_unit(
            TransactionSettings.resolver(REQUEST_ID), self._organizations.list_ids, read_only=True
        )
        now = await _in_unit(TransactionSettings.resolver(REQUEST_ID), self._clock.now, read_only=True)
        in_use: set[str] = set()
        for org_id in organizations:
            in_use |= await _in_unit(
                TransactionSettings.system(org_id, REQUEST_ID),
                lambda org_id=org_id: self._connector_clients(org_id),
                read_only=True,
            )
        deleted: list[str] = []
        marked: list[str] = []
        try:
            for client in sorted(realm.registered, key=lambda found: found.client_id):
                if not is_connector_registration(client):
                    continue
                used = client.client_id in in_use or await self._clients.has_sessions(client)
                if used:
                    if client.unused_since is not None:
                        await self._clients.mark_used(client)
                elif client.unused_since is None or client.unused_since > now:
                    await self._clients.mark_unused(client, now)
                    marked.append(client.client_id)
                elif now - client.unused_since >= UNUSED_FOR:
                    await self._clients.delete(client)
                    deleted.append(client.client_id)
        finally:
            # A run the authorization server stops halfway still journals what it deleted.
            for org_id in organizations:
                await self._journal_deleted(org_id, deleted)
        remaining = realm.total - len(deleted)
        noticed = await self._notice(organizations, RealmClients(remaining, realm.cap, ()))
        return CleanupRun(tuple(deleted), tuple(marked), remaining, realm.cap, noticed)

    async def _connector_clients(self, org_id: uuid.UUID) -> set[str]:
        """The clients of every active OAuth connector device in the organization."""
        clients: set[str] = set()
        page = PageRequest(limit=PAGE)
        while True:
            chunk = await self._devices.list(org_id, page, status="active")
            clients.update(client for client in map(oauth_client_of, chunk.items) if client is not None)
            if chunk.next_cursor is None:
                return clients
            page = PageRequest.of(PAGE, chunk.next_cursor)

    async def _journal_deleted(self, org_id: uuid.UUID, deleted: list[str]) -> None:
        if not deleted:
            return

        async def work() -> None:
            events = [
                EntryDraft("operation.reported", "org", org_id, {"kind": DELETED_KIND, "target": client_id})
                for client_id in deleted
            ]
            await self._journal.record(org_id, ChainRef.organization(org_id), events, Attribution.system(org_id))

        await _in_unit(TransactionSettings.system(org_id, REQUEST_ID), work)

    async def _notice(self, organizations: Sequence[uuid.UUID], realm: RealmClients) -> bool:
        if not near_cap(realm.total, realm.cap):
            self._noticed_at = None
            return False
        if self._noticed_at is not None and self._monotonic() - self._noticed_at < NOTICE_EVERY_SECONDS:
            return False
        summary = (
            f"The sign-in service holds {realm.total} of its {realm.cap} clients. Connector sign-ins stop for "
            "everyone at the cap: raise Max Clients in the realm and baton.keycloak.max-clients, or revoke unused "
            "connectors."
        )
        for org_id in organizations:

            async def work(org_id: uuid.UUID = org_id) -> None:
                admins = await self._admins(org_id)
                if admins:
                    await self._inbox.notify(
                        org_id,
                        member_ids=admins,
                        kind=InboxKind.NOTICE.value,
                        ref_type="org",
                        ref_id=encode("org", org_id),
                        summary=summary,
                        project_id=None,
                    )

            await _in_unit(TransactionSettings.system(org_id, REQUEST_ID), work)
        _log.warning("registered clients near the cap", total=realm.total, cap=realm.cap)
        self._noticed_at = self._monotonic()
        return True

    async def _admins(self, org_id: uuid.UUID) -> list[uuid.UUID]:
        admins: list[uuid.UUID] = []
        page = PageRequest(limit=PAGE)
        while True:
            chunk = await self._members.list(org_id, page, status="active")
            admins += [member.id for member in chunk.items if member.org_role is OrgRole.ADMIN]
            if chunk.next_cursor is None:
                return admins
            page = PageRequest.of(PAGE, chunk.next_cursor)
