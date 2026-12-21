"""Erasing a member's personal data from identity (ADR 0016, ADR 0036; data-model.md, "Retention, partitions and
erasure"), in the caller's unit: an approved data request runs it once.

In one transaction: the member's name becomes ``former member <n>`` (``n`` from the organization's counter) and their
email and sign-in identity go; their devices become ``former device <k>``; their away periods, capabilities and
invitations are deleted; every text they wrote loses its body and salt (the commitments, and so every hash, stay);
then ``baton_erase_member_history(member)`` gives the member's and devices' past versions the same pseudonyms, erases
the notes of every away period they had and removes those periods' past versions. ``member.erased`` is journaled with
the pseudonym and the count of texts, attributed to ``system``. Journal entries are never rewritten: they hold ids.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from pyfly.container import service

from baton_server.identity.application.ports import (
    AwayPeriodRepository,
    DeviceRepository,
    InvitationRepository,
    MemberRepository,
    OrganizationRepository,
)
from baton_server.identity.domain.organization import MemberStatus
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound, TransitionNotAllowed
from baton_server.shared.kernel.events import ChainRef, EntryDraft


@dataclass(frozen=True, slots=True)
class ErasedMember:
    member_id: uuid.UUID
    pseudonym_no: int
    texts_erased: int


@service
class MemberErasure:
    def __init__(
        self,
        members: MemberRepository,
        organizations: OrganizationRepository,
        devices: DeviceRepository,
        invitations: InvitationRepository,
        away: AwayPeriodRepository,
        journal: Journal,
        clock: DatabaseClock,
    ) -> None:
        self._members = members
        self._organizations = organizations
        self._devices = devices
        self._invitations = invitations
        self._away = away
        self._journal = journal
        self._clock = clock

    async def erase(self, org_id: uuid.UUID, member_id: uuid.UUID) -> ErasedMember:
        """Refused (409) for a member already erased; 404 for an unknown one."""
        member = await self._members.lock(org_id, member_id)
        if member is None:
            raise NotFound("member")
        if member.status is MemberStatus.ERASED:
            raise TransitionNotAllowed("member", member.status.value, "erase", [])
        email = member.email
        previous = member.version
        number = await self._organizations.next_pseudonym(org_id)
        member.erase(pseudonym_no=number, now=await self._clock.now())
        await self._members.save(member, previous)
        await self._devices.pseudonymize_for_member(org_id, member.id)
        await self._away.delete_for_member(org_id, member.id)
        await self._members.set_capabilities(org_id, member.id, ())
        await self._invitations.delete_for_member(org_id, member.id, email)
        texts = await self._journal.erase_member_texts(org_id, member.id)
        await self._members.erase_history(org_id, member.id)
        await self._journal.record(
            org_id,
            ChainRef.organization(org_id),
            [EntryDraft("member.erased", "member", member.id, {"pseudonym_no": number, "texts_erased": texts})],
            Attribution.system(org_id),
        )
        return ErasedMember(member.id, number, texts)
