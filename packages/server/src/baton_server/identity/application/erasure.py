"""Erasing a member's personal data from identity (ADR 0016, ADR 0036; data-model.md, "Retention, partitions and
erasure"), in the caller's unit: an approved data request runs it once.

In one transaction: the member's name becomes ``former member <n>`` (``n`` from the organization's counter) and their
email and sign-in identities go (each identity unlinked as ``erased``, journaled as ``member.identity_unlinked``,
its subject hash replaced by random bytes, D382), so do the subjects cloud runners carry for them, their break-glass
naming and the provider tests they started; their devices become ``former device <k>``; their away periods,
capabilities, connector revocation watermarks and invitations (theirs by ``joining.email_key``) are deleted; every
text they wrote loses its body and salt, and so does the reason an admin wrote on each link that moves them, which
names them (the commitments, and so every hash, stay); then ``baton_erase_member_history(member)`` gives the member's
and devices' past versions the same pseudonyms, erases the notes of every away period they had and removes those
periods' past versions. ``member.erased`` is journaled with the pseudonym and the count of texts they wrote,
attributed to ``system``. Journal entries are never rewritten: they hold ids.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from pyfly.container import service

from baton_server.identity.application.ports import (
    AwayPeriodRepository,
    ConnectorRevocationStore,
    DeviceRepository,
    IdentityLinkRepository,
    InvitationRepository,
    MemberIdentityRepository,
    MemberRepository,
    OrganizationRepository,
    ProviderTestStore,
    RunnerSubjectStore,
    SignInPolicyRepository,
    UnlinkReason,
)
from baton_server.identity.domain.organization import Member, MemberStatus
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
        identities: MemberIdentityRepository,
        policies: SignInPolicyRepository,
        provider_tests: ProviderTestStore,
        links: IdentityLinkRepository,
        revocations: ConnectorRevocationStore,
        runner_subjects: RunnerSubjectStore,
    ) -> None:
        self._links = links
        self._revocations = revocations
        self._runner_subjects = runner_subjects
        self._identities = identities
        self._policies = policies
        self._provider_tests = provider_tests
        self._members = members
        self._organizations = organizations
        self._devices = devices
        self._invitations = invitations
        self._away = away
        self._journal = journal
        self._clock = clock

    async def erase(self, org_id: uuid.UUID, member_id: uuid.UUID) -> ErasedMember:
        """Refused (409) for a member already erased, and for one still active, whom the admin deactivates first
        (R9.10, D579); 404 for an unknown one."""
        member = await self._members.lock(org_id, member_id)
        if member is None:
            raise NotFound("member")
        if member.status is MemberStatus.ERASED:
            raise TransitionNotAllowed("member", member.status.value, "erase", [])
        if member.status is MemberStatus.ACTIVE:
            raise TransitionNotAllowed("member", member.status.value, "erase", ["deactivate"])
        email = member.email
        previous = member.version
        number = await self._organizations.next_pseudonym(org_id)
        member.erase(pseudonym_no=number, now=await self._clock.now())
        await self._members.save(member, previous)
        await self._devices.pseudonymize_for_member(org_id, member.id)
        await self._away.delete_for_member(org_id, member.id)
        await self._members.set_capabilities(org_id, member.id, ())
        await self._invitations.delete_for_member(org_id, member.id, email)
        await self._revocations.delete_for_member(org_id, member.id)
        texts = await self._journal.erase_member_texts(org_id, member.id)
        await self._links.erase_reasons_for_member(org_id, member.id)
        # The sign-in identities lose their issuer and subject before the history function, which refuses while one
        # still names the member (ADR 0049 decision 3); the runner subjects that name the member, the break-glass
        # naming and the provider tests the member started (their own sign-in claims) go with them.
        identities = await self._identities.erase_for_member(org_id, member.id)
        await self._runner_subjects.delete_for_member(org_id, member.id)
        await self._policies.forget_break_glass_admin(org_id, member.id)
        await self._provider_tests.delete_started_by(org_id, member.id)
        await self._members.erase_history(org_id, member.id)
        # each import placeholder merged into her is part of her (R32.3), and its identity is her user@machine
        placeholders = [await self._erased_placeholder(org_id, merged) for merged in await self._merged_into(member)]
        unlinked = [
            EntryDraft(
                "member.identity_unlinked",
                "member",
                member.id,
                {
                    "identity": str(identity_id),
                    "provider": str(provider_id) if provider_id is not None else None,
                    "reason": UnlinkReason.ERASED.value,
                },
            )
            for identity_id, provider_id in identities
        ]
        await self._journal.record(
            org_id,
            ChainRef.organization(org_id),
            [
                *unlinked,
                EntryDraft("member.erased", "member", member.id, {"pseudonym_no": number, "texts_erased": texts}),
                *placeholders,
            ],
            Attribution.system(org_id),
        )
        return ErasedMember(member.id, number, texts)

    async def _merged_into(self, member: Member) -> list[Member]:
        merged = await self._members.lock_merged_into(member.org_id, member.id)
        return [placeholder for placeholder in merged if placeholder.status is not MemberStatus.ERASED]

    async def _erased_placeholder(self, org_id: uuid.UUID, placeholder: Member) -> EntryDraft:
        """A merged placeholder erased as its person is: its own pseudonym (``erased:<n>`` its identity), its devices
        renamed, the texts its imported records carried and its history; journaled ``member.erased``."""
        previous = placeholder.version
        number = await self._organizations.next_pseudonym(org_id)
        placeholder.erase(pseudonym_no=number, now=await self._clock.now())
        await self._members.save(placeholder, previous)
        await self._devices.pseudonymize_for_member(org_id, placeholder.id)
        texts = await self._journal.erase_member_texts(org_id, placeholder.id)
        await self._members.erase_history(org_id, placeholder.id)
        return EntryDraft("member.erased", "member", placeholder.id, {"pseudonym_no": number, "texts_erased": texts})
