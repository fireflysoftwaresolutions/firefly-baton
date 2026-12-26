"""The admins' ask to merge an import's placeholder (D511): while a placeholder from an import is not merged, each
active admin has one standing Inbox ask about it, **A placeholder from an import waits to be merged**, dated when the
import created it, with no project; the console links it to the placeholder's row on People.

The inbox reads it from identity's own journal entries, in the unit that wrote them: ``member.joined`` with ``via``
``import`` is a new placeholder (its subject), asked about only while identity still has it waiting, so a replayed
entry after a merge brings no ask back; ``member.merged`` and ``member.erased`` end their subject's ask; and
``member.role_changed``, ``member.reactivated``, ``member.erased``, any other ``member.joined`` (a person who joins
by an invitation or a sign-in may be an admin) or a member's deactivation (``MemberDeactivated``) give every open
placeholder ask to the admins as they are now. Keeping an ask with the same facts changes nothing, so a replayed
entry leaves one item per admin.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from typing import Final, Protocol

from pyfly.container import Provider, component, service
from pyfly.context.events import app_event_listener

from baton_protocol.ids import encode
from baton_server.identity.application.api import IdentityApi
from baton_server.identity.domain.events import MemberDeactivated, MemberDeactivatedWithoutHandoff
from baton_server.inbox.application.asks import StandingAsks
from baton_server.inbox.application.ports import InboxRepository
from baton_server.journal.application.api import Entry, EntryObserver
from baton_server.shared.kernel.principal import OrgRole

PLACEHOLDER: Final = "placeholder"
"""The inbox ref type of the ask; its ref is ``placeholder:<mbr_ id>``."""
GROUP: Final = "placeholder-asks"
"""The group key of every placeholder ask's items, so an admin change finds them all."""
WAITS: Final = "A placeholder from an import waits to be merged"
JOINED, MERGED, ERASED = "member.joined", "member.merged", "member.erased"
_ADMINS_CHANGED: Final = frozenset({"member.role_changed", "member.reactivated", ERASED})
_ENDS: Final = frozenset({MERGED, ERASED})
_OBSERVED: Final = frozenset({JOINED}) | _ENDS | _ADMINS_CHANGED


def ask_ref(placeholder_id: uuid.UUID) -> str:
    return f"{PLACEHOLDER}:{encode('mbr', placeholder_id)}"


class OrganizationPeople(Protocol):
    """The identity context's people and their organization roles (``IdentityApi``)."""

    async def people_roles(self, org_id: uuid.UUID) -> Mapping[uuid.UUID, OrgRole]:
        """Each active person's organization role; placeholders and former members left out."""
        ...

    async def waiting(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> frozenset[uuid.UUID]:
        """Those of ``member_ids`` identity still has: not merged, deactivated or erased."""
        ...


@component
class IdentityPeople(OrganizationPeople):
    """Identity's people, looked up when an ask is first kept."""

    def __init__(self, identity: Provider[IdentityApi]) -> None:
        self._identity = identity

    async def people_roles(self, org_id: uuid.UUID) -> Mapping[uuid.UUID, OrgRole]:
        return await self._identity.get().people_roles(org_id)

    async def waiting(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> frozenset[uuid.UUID]:
        found = await self._identity.get().members(org_id, member_ids)
        return frozenset(member_id for member_id, member in found.items() if not member.former)


@service
class PlaceholderAsks(EntryObserver):
    def __init__(self, asks: StandingAsks, items: InboxRepository, people: OrganizationPeople) -> None:
        self._asks = asks
        self._items = items
        self._people = people

    async def observe(self, entries: Sequence[Entry]) -> None:
        """Every journal batch passes here: only identity's member entries about placeholders and admins act."""
        by_org: defaultdict[uuid.UUID, list[Entry]] = defaultdict(list)
        for entry in entries:
            if entry.subject_type == "member" and entry.type in _OBSERVED:
                by_org[entry.org_id].append(entry)
        for org_id, found in by_org.items():
            imported = [entry for entry in found if entry.type == JOINED and entry.payload.get("via") == "import"]
            still = await self._people.waiting(org_id, [uuid.UUID(e.subject_id) for e in imported]) if imported else ()
            admins: frozenset[uuid.UUID] | None = None
            restaff = False
            for entry in found:
                subject = uuid.UUID(entry.subject_id)
                if entry in imported:
                    if subject in still:
                        admins = admins if admins is not None else await self._admins(org_id)
                        await self._keep(org_id, subject, admins, entry)
                    continue
                if entry.type in _ENDS:
                    await self._asks.end(org_id, ref_type=PLACEHOLDER, ref_id=ask_ref(subject))
                restaff = restaff or entry.type in _ADMINS_CHANGED or entry.type == JOINED
            if restaff:
                await self._restaff(org_id, await self._admins(org_id))

    @app_event_listener
    async def on_member_deactivated(self, fact: MemberDeactivated) -> None:
        """A deactivated admin is asked nothing."""
        await self._restaff(fact.org_id, await self._admins(fact.org_id))

    @app_event_listener
    async def on_member_deactivated_without_handoff(self, fact: MemberDeactivatedWithoutHandoff) -> None:
        """Deactivated again after a restore with no successor: asked nothing either."""
        await self._restaff(fact.org_id, await self._admins(fact.org_id))

    async def _admins(self, org_id: uuid.UUID) -> frozenset[uuid.UUID]:
        roles = await self._people.people_roles(org_id)
        return frozenset(member_id for member_id, role in roles.items() if role is OrgRole.ADMIN)

    async def _keep(
        self, org_id: uuid.UUID, placeholder_id: uuid.UUID, admins: frozenset[uuid.UUID], entry: Entry
    ) -> None:
        await self._asks.keep(
            org_id,
            ref_type=PLACEHOLDER,
            ref_id=ask_ref(placeholder_id),
            project_id=None,
            member_ids=admins,
            summary=WAITS,
            since=entry.recorded_at,
            group_key=GROUP,
        )

    async def _restaff(self, org_id: uuid.UUID, admins: frozenset[uuid.UUID]) -> None:
        """Every open placeholder ask, for the admins as they are now, still dated when its import made it."""
        open_asks = {
            item.ref_id: item for item in await self._items.group(org_id, GROUP) if item.ref_type == PLACEHOLDER
        }
        for ref_id, item in sorted(open_asks.items()):
            await self._asks.keep(
                org_id,
                ref_type=PLACEHOLDER,
                ref_id=ref_id,
                project_id=None,
                member_ids=admins,
                summary=item.summary,
                since=item.created_at,
                group_key=GROUP,
            )
