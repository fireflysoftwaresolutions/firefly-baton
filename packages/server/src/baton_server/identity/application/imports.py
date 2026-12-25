"""Identities of a devkit import (ADR 0015, R32.3, ADR 0025, G-2, C-MG-02, D125): each ``user@machine`` string of
the imported history becomes a member and a device of the organization.

A mapped identity names a member (an ``mbr_`` TypeID or a member's handle) and gets a local device of that member,
named as the map says (``imported device <n>`` otherwise). An unmapped one becomes one placeholder member,
``unmapped person <n>``, with the string kept only in ``members.placeholder_identity`` (never in a display name, a
journal payload or a log), and a device of it. Both are idempotent on the identity string: a second import finds
the same member and device (the device by a hash of the string, as an installation id). Mapping an identity to
another member needs an admin with a fresh sign-in (D125); a member who maps only to themself needs none.

Runs inside the importer's open unit; journal entries carry trust ``imported``.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from pyfly.container import service

from baton_protocol.ids import InvalidTypeIdError, decode
from baton_server.identity.application.authentication import require_step_up
from baton_server.identity.application.organization import handle_of
from baton_server.identity.application.ports import DeviceRepository, MemberRepository
from baton_server.identity.domain.devices import Device, DeviceKind
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal

MAX_IDENTITY = 255
PAGE = 500


@dataclass(frozen=True, slots=True)
class IdentityMapping:
    """Where one imported identity goes: ``member`` is an ``mbr_`` TypeID or a member handle."""

    member: str
    device_name: str | None = None


@dataclass(frozen=True, slots=True)
class ImportIdentity:
    member_id: uuid.UUID
    device_id: uuid.UUID
    placeholder: bool


def install_hash(identity: str) -> bytes:
    """The installation id of an imported identity's device: a hash, so the string itself is never stored there."""
    return hashlib.sha256(b"baton-import\x00" + identity.encode("utf-8")).digest()


@service
class ImportIdentities:
    def __init__(
        self, members: MemberRepository, devices: DeviceRepository, journal: Journal, clock: DatabaseClock
    ) -> None:
        self._members = members
        self._devices = devices
        self._journal = journal
        self._clock = clock

    async def resolve(
        self, principal: Principal, identities: Sequence[str], identity_map: Mapping[str, IdentityMapping]
    ) -> dict[str, ImportIdentity]:
        for identity in (*identities, *identity_map):
            if not identity.strip() or len(identity) > MAX_IDENTITY:
                raise ValidationFailed(
                    "An imported identity is 1 to 255 characters.", errors=[("/identity_map", "identity length")]
                )
        now = await self._clock.now()
        everyone = await self._everyone(principal.org_id)
        targets = {identity: self._member_named(everyone, mapping.member) for identity, mapping in identity_map.items()}
        if any(member.id != principal.member_id for member in targets.values()):
            if principal.org_role is not OrgRole.ADMIN:
                raise Forbidden("Only an admin maps imported identities to other members.")
            require_step_up(principal, now)
        placeholders = {
            member.placeholder_identity: member
            for member in everyone
            if member.kind is MemberKind.PLACEHOLDER and member.placeholder_identity is not None
        }
        attribution = Attribution(org_id=principal.org_id, trust=TrustLevel.IMPORTED, member_id=principal.member_id)
        events: list[EntryDraft] = []
        resolved: dict[str, ImportIdentity] = {}
        for identity in dict.fromkeys((*identities, *identity_map)):
            mapping = identity_map.get(identity)
            if mapping is not None:
                member, placeholder = targets[identity], False
            else:
                found = placeholders.get(identity)
                if found is None:
                    found = self._placeholder(principal.org_id, identity, len(placeholders) + 1, now)
                    await self._members.add(found)
                    placeholders[identity] = found
                    events.append(EntryDraft("member.joined", "member", found.id, {"via": "import"}))
                member, placeholder = found, True
            device, registered = await self._device(member, identity, mapping, now)
            events += registered
            resolved[identity] = ImportIdentity(member.id, device.id, placeholder)
        if events:
            await self._journal.record(principal.org_id, ChainRef.organization(principal.org_id), events, attribution)
        return resolved

    async def members_named(self, org_id: uuid.UUID, references: Collection[str]) -> dict[str, uuid.UUID]:
        """The active person each identity map reference names (an ``mbr_`` TypeID or a handle), by the rule
        ``resolve`` maps an entry with, in one read of the organization's members; a reference that names no active
        person is left out."""
        if not references:
            return {}
        everyone = await self._everyone(org_id)
        named: dict[str, uuid.UUID] = {}
        for reference in references:
            try:
                named[reference] = self._member_named(everyone, reference).id
            except NotFound:
                continue
        return named

    async def _everyone(self, org_id: uuid.UUID) -> list[Member]:
        found: list[Member] = []
        page = PageRequest(limit=PAGE)
        while True:
            chunk = await self._members.list(org_id, page)
            found.extend(chunk.items)
            if chunk.next_cursor is None:
                return found
            page = PageRequest.of(PAGE, chunk.next_cursor)

    @staticmethod
    def _member_named(everyone: Sequence[Member], reference: str) -> Member:
        """The active person an ``mbr_`` TypeID or a handle names."""
        member_id: uuid.UUID | None = None
        if reference.startswith("mbr_"):
            try:
                member_id = decode(reference, "mbr")
            except InvalidTypeIdError:
                raise NotFound("member") from None
        for member in everyone:
            if member.kind is not MemberKind.PERSON or not member.active:
                continue
            if member.id == member_id or (member_id is None and handle_of(member.display_name) == reference):
                return member
        raise NotFound("member")

    @staticmethod
    def _placeholder(org_id: uuid.UUID, identity: str, number: int, now: dt.datetime) -> Member:
        return Member(
            org_id=org_id,
            id=uuid7(),
            kind=MemberKind.PLACEHOLDER,
            status=MemberStatus.ACTIVE,
            org_role=OrgRole.MEMBER,
            display_name=f"unmapped person {number}",
            created_at=now,
            placeholder_identity=identity,
        )

    async def _device(
        self, member: Member, identity: str, mapping: IdentityMapping | None, now: dt.datetime
    ) -> tuple[Device, list[EntryDraft]]:
        hashed = install_hash(identity)
        existing = await self._devices.find_by_install(member.org_id, member.id, hashed)
        if existing is not None:
            return existing, []
        number = await self._devices.count_for_member(member.org_id, member.id) + 1
        name = (mapping.device_name if mapping is not None else None) or f"imported device {number}"
        device = Device(
            org_id=member.org_id,
            id=uuid7(),
            kind=DeviceKind.LOCAL,
            name=" ".join(name.split())[:80] or f"imported device {number}",
            created_at=now,
            member_id=member.id,
            install_id_hash=hashed,
        )
        await self._devices.add(device)
        return device, [device.registered_event(reused=False)]
