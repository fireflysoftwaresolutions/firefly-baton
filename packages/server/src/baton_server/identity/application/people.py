"""Members and invitations: the directory an admin manages (R1.4, R16.12, R32.3, UC-22, C-BE-04, C-BE-08,
C-BE-09).

Privileged changes (roles, deactivation, reactivation, merging a placeholder, invitations that grant admin or
auditor) need an admin with a fresh sign-in or an admin token (``require_step_up``). A member changes their own name
and time zone. Every change is journaled in the organization's chain in the same unit; a role change or a
deactivation also evicts the member's cached principals, so it holds on the next call.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from pyfly.container import service

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.identity.application.authentication import Authenticator, require_step_up
from baton_server.identity.application.ports import (
    ConsoleSessionStore,
    DelegationRepository,
    InvitationRepository,
    MemberRepository,
    MergeCounts,
    OrganizationRepository,
    PlaceholderReferences,
    TeamRepository,
    TokenRevocationNotifier,
    TokenStore,
)
from baton_server.identity.domain.events import MemberDeactivated, MemberDeactivatedWithoutHandoff, MemberReactivating
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus, require_reason
from baton_server.identity.domain.teams import Invitation, TeamMembership, TeamRole
from baton_server.identity.domain.tokens import RevocationReason, TokenKind
from baton_server.journal.application.api import AsOf, Journal
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft, TextField
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, Surface
from baton_server.shared.kernel.text import sanitize_inline
from baton_server.shared.kernel.versions import require_version

TICKET = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/#-]{0,99}")
"""A ticket reference: 1 to 100 letters, digits and ``. _ : / # -``, starting with a letter or digit, no white space, so
it holds a reference and never a sentence that could name a person."""
ADMIN_AFTER_RESTORE_REASON = "the only active admin was erased after the restored moment; ticket {ticket}"
"""The fixed text of ``member.role_changed`` from ``baton-server admins add``: the operator's free text could name the
erased admin, whose name the erasure takes out of every text (D815)."""


def require_ticket(ticket: str) -> str:
    """The operator's ticket reference as given; 422 for anything but one reference (``TICKET``)."""
    if TICKET.fullmatch(ticket) is None:
        raise ValidationFailed(
            "A ticket is one reference of 1 to 100 letters, digits and . _ : / # -, with no spaces.",
            errors=[("/ticket", "not a ticket reference")],
        )
    return ticket


async def record(journal: Journal, principal: Principal, events: Sequence[EntryDraft]) -> None:
    """Journal ``events`` in the organization's chain, attributed to the caller."""
    if events:
        await journal.record(principal.org_id, ChainRef.organization(principal.org_id), events, principal.attribution())


def _profile_events(member: Member, *, display_name: str | None, time_zone: str | None) -> list[EntryDraft]:
    """``member.profile_changed`` naming the changed fields only: the values are personal data (events.md)."""
    before = (member.display_name, member.time_zone)
    if not member.change_profile(display_name=display_name, time_zone=time_zone):
        return []
    changed = [
        name
        for name, old, new in (
            ("display_name", before[0], member.display_name),
            ("time_zone", before[1], member.time_zone),
        )
        if old != new
    ]
    return [EntryDraft("member.profile_changed", "member", member.id, {"changed": changed})]


def require_admin(principal: Principal) -> None:
    if principal.org_role is not OrgRole.ADMIN:
        raise Forbidden("This operation needs an organization admin.")


@dataclass(frozen=True, slots=True)
class MergePreview:
    placeholder: Member
    into: Member
    counts: MergeCounts


def require_own_channel(principal: Principal) -> None:
    """Only the person's own channels find a member by email (D254, the Security engineer's conditions): a console
    session or their device token, never a session, connector, delegated, service, runner or admin token, since an
    agent has no need to turn emails into members. Reads nothing, so a refused call learns nothing."""
    if principal.member_id is None:
        raise Forbidden("Only a person finds a member by email.")
    if principal.console_session_id is not None:
        return
    device = principal.token_kind == TokenKind.DEVICE.value
    if device and principal.session_id is None and principal.on_behalf_of is None:
        return
    raise Forbidden("Find a member by email from the console or your own device, not from an agent's token.")


@service
class MemberService:
    def __init__(
        self,
        members: MemberRepository,
        teams: TeamRepository,
        organizations: OrganizationRepository,
        tokens: TokenStore,
        notifier: TokenRevocationNotifier,
        console_sessions: ConsoleSessionStore,
        delegations: DelegationRepository,
        references: PlaceholderReferences,
        authenticator: Authenticator,
        journal: Journal,
        facts: FactPublisher,
        clock: DatabaseClock,
    ) -> None:
        self._members = members
        self._teams = teams
        self._organizations = organizations
        self._tokens = tokens
        self._notifier = notifier
        self._console_sessions = console_sessions
        self._delegations = delegations
        self._references = references
        self._authenticator = authenticator
        self._journal = journal
        self._facts = facts
        self._clock = clock

    async def list(
        self,
        principal: Principal,
        page: PageRequest,
        *,
        status: str | None = None,
        team_id: uuid.UUID | None = None,
        name_prefix: str | None = None,
        moment: AsOf | None = None,
    ) -> Page[Member]:
        return await self._members.list(
            principal.org_id, page, status=status, team_id=team_id, name_prefix=name_prefix, moment=moment
        )

    async def find_by_email(self, principal: Principal, email: str) -> list[Member]:
        """``findMemberByEmail`` (D254): the active member whose email is the whole address sent, compared as the
        stored digest compares it (NFC, trimmed, lowercased, then SHA-256 in the database), never a prefix; [] on a
        miss. Call :func:`require_own_channel` and the caller's read limit first."""
        normalized = unicodedata.normalize("NFC", email).strip().lower()
        digest = hashlib.sha256(normalized.encode("utf-8")).digest()
        found = await self._members.find_by_email_sha256(principal.org_id, digest)
        return [found] if found is not None else []

    async def get(self, principal: Principal, member_id: uuid.UUID, *, moment: AsOf | None = None) -> Member:
        member = await self._members.get(principal.org_id, member_id, moment=moment)
        if member is None:
            raise NotFound("member")
        return member

    async def update(
        self,
        principal: Principal,
        member_id: uuid.UUID,
        *,
        based_on: int | None,
        org_role: OrgRole | None = None,
        display_name: str | None = None,
        time_zone: str | None = None,
    ) -> Member:
        """An admin with a fresh sign-in changes anyone's role, name and time zone (updateMember); members change their
        own name and time zone with ``update_me``, in the console (ADR 0042)."""
        require_admin(principal)
        require_step_up(principal, await self._clock.now())
        member = await self.get(principal, member_id)
        previous = member.version
        require_version(previous, based_on)
        events: list[EntryDraft] = []
        if org_role is not None:
            events += member.change_role(org_role, active_admins=await self._members.count_active_admins(member.org_id))
        role_changed = bool(events)
        events += _profile_events(member, display_name=display_name, time_zone=time_zone)
        if events:
            await self._members.save(member, previous)
            await record(self._journal, principal, events)
            if role_changed:
                self._authenticator.evict_member(member.org_id, member.id)
        return member

    async def update_me(
        self, principal: Principal, *, based_on: int | None, display_name: str | None, time_zone: str | None
    ) -> Member:
        """updateMe: the member's own name and time zone, from the console only, so an agent never renames its
        member (ADR 0042); a placeholder or an inactive member cannot (409)."""
        if principal.member_id is None or principal.surface is not Surface.CONSOLE:
            raise Forbidden("Change your own name and time zone in the console.")
        member = await self._members.get(principal.org_id, principal.member_id)
        if member is None:
            raise NotFound("member")
        if not member.active or member.kind is not MemberKind.PERSON:
            raise TransitionNotAllowed("member", member.status.value, "updateMe", [])
        previous = member.version
        require_version(previous, based_on)
        events = _profile_events(member, display_name=display_name, time_zone=time_zone)
        if events:
            await self._members.save(member, previous)
            await record(self._journal, principal, events)
        return member

    async def deactivate(
        self, principal: Principal, member_id: uuid.UUID, *, successor_id: uuid.UUID | None, reason: str
    ) -> Member:
        """UC-22: the member's tokens, console sessions and delegations end; their work goes to the successor (the
        lead of their first team by default) as one handoff the handoffs context builds from ``MemberDeactivated``."""
        require_admin(principal)
        now = await self._clock.now()
        require_step_up(principal, now)
        text = require_reason(reason)
        member = await self.get(principal, member_id)
        successor = await self._successor(principal, member, successor_id)
        previous = member.version
        handoff_id = uuid7()
        reason_field = TextField("reason", text, principal.member_id)
        events = [
            EntryDraft(event.type, event.subject_type, event.subject_id, event.payload, (reason_field,))
            for event in member.deactivate(
                now=now,
                successor_id=successor.id,
                handoff_id=handoff_id,
                active_admins=await self._members.count_active_admins(member.org_id),
            )
        ]
        await self._members.save(member, previous)
        # The delegations before the tokens, as a replay of a delegated token locks them: a replay racing this
        # removal waits on the delegation's row instead of holding it while this waits on its tokens (a deadlock).
        await self._delegations.revoke_for_member(member.org_id, member.id, now)
        revoked = await self._tokens.revoke_where(
            member.org_id, now, RevocationReason.MEMBER_REMOVED, member_id=member.id
        )
        if revoked:
            await self._notifier.token_revoked(member.org_id, [token.id for token in revoked])
            events += [
                EntryDraft("token.revoked", "token", token.id, {"reason": RevocationReason.MEMBER_REMOVED.value})
                for token in revoked
            ]
        await self._console_sessions.end_for_member(member.org_id, member.id, now)
        await record(self._journal, principal, events)
        self._authenticator.evict_member(member.org_id, member.id)
        await self._facts.publish(
            MemberDeactivated(
                org_id=member.org_id, member_id=member.id, successor_id=successor.id, handoff_id=handoff_id
            )
        )
        return member

    async def deactivate_after_restore(
        self, org_id: uuid.UUID, member_id: uuid.UUID, successor_id: uuid.UUID | None
    ) -> uuid.UUID | None:
        """A deactivation a restore lost, applied again by the system before the member's erasure is (ADR 0037;
        ``baton-server erasures reapply``): as ``deactivate`` does, the member's delegations, tokens and console
        sessions end, and their work goes as one handoff to ``successor_id``, the successor the original
        deactivation named, when the restored database holds that member as another active person. Otherwise nothing
        is handed over and ``member.deactivated`` names no successor; the caller tells the admins, and
        ``MemberDeactivatedWithoutHandoff`` cuts off the member's chat connectors, as ``MemberDeactivated`` does for
        any other deactivation. Attributed to ``system``, with no reason text: the reason the admin gave went with
        the replaced database. Answers the successor the work went to, or None."""
        now = await self._clock.now()
        member = await self._members.lock(org_id, member_id)
        if member is None:
            raise NotFound("member")
        successor = await self._members.get(org_id, successor_id) if successor_id is not None else None
        if successor is not None and (
            not successor.active or successor.kind is not MemberKind.PERSON or successor.id == member.id
        ):
            successor = None
        handoff_id = uuid7() if successor is not None else None
        previous = member.version
        events = member.deactivate(
            now=now,
            successor_id=successor.id if successor is not None else None,
            handoff_id=handoff_id,
            active_admins=await self._members.count_active_admins(org_id),
        )
        await self._members.save(member, previous)
        await self._delegations.revoke_for_member(org_id, member.id, now)
        revoked = await self._tokens.revoke_where(org_id, now, RevocationReason.MEMBER_REMOVED, member_id=member.id)
        if revoked:
            await self._notifier.token_revoked(org_id, [token.id for token in revoked])
            events += [
                EntryDraft("token.revoked", "token", token.id, {"reason": RevocationReason.MEMBER_REMOVED.value})
                for token in revoked
            ]
        await self._console_sessions.end_for_member(org_id, member.id, now)
        await self._journal.record(org_id, ChainRef.organization(org_id), events, Attribution.system(org_id))
        self._authenticator.evict_member(org_id, member.id)
        if successor is None or handoff_id is None:
            await self._facts.publish(MemberDeactivatedWithoutHandoff(org_id=org_id, member_id=member.id))
            return None
        await self._facts.publish(
            MemberDeactivated(org_id=org_id, member_id=member.id, successor_id=successor.id, handoff_id=handoff_id)
        )
        return successor.id

    async def add_admin_after_restore(self, org_id: uuid.UUID, member_id: uuid.UUID, ticket: str) -> bool:
        """``baton-server admins add``, run by the operator on the server host: the member becomes an admin of an
        organization that has at most one active admin, so that ``baton-server erasures reapply`` can deactivate and
        erase an only admin a restore brought back, which the last-admin rule refuses otherwise. Never while another
        admin could do it in the console: an organization with two active admins or more is refused (409). Only an
        active person can be one (422). Attributed to ``system``, with ``ADMIN_AFTER_RESTORE_REASON`` and the
        operator's ticket reference as the entry's text and no author: the operator is not a member, and the host's
        own audit names who ran the command. Answers False, changing nothing, when the member is an admin
        already."""
        text = ADMIN_AFTER_RESTORE_REASON.format(ticket=require_ticket(ticket))
        member = await self._members.lock(org_id, member_id)
        if member is None:
            raise NotFound("member")
        if not member.active or member.kind is not MemberKind.PERSON:
            raise ValidationFailed("An admin is an active person.", errors=[("/member", "not an active person")])
        if member.org_role is OrgRole.ADMIN:
            return False
        active_admins = await self._members.count_active_admins(org_id)
        if active_admins > 1:
            raise Conflict(
                ProblemType.TRANSITION_NOT_ALLOWED,
                "The organization has another active admin: an admin makes a new one in the console.",
            )
        previous = member.version
        events = [
            EntryDraft(event.type, event.subject_type, event.subject_id, event.payload, (TextField("reason", text),))
            for event in member.change_role(OrgRole.ADMIN, active_admins=active_admins)
        ]
        await self._members.save(member, previous)
        await self._journal.record(org_id, ChainRef.organization(org_id), events, Attribution.system(org_id))
        self._authenticator.evict_member(org_id, member.id)
        return True

    async def _successor(self, principal: Principal, member: Member, successor_id: uuid.UUID | None) -> Member:
        if successor_id is not None:
            successor = await self._members.get(principal.org_id, successor_id)
            if successor is None:
                raise NotFound("member")
        else:
            successor = await self._lead_of_first_team(principal, member)
        if not successor.active or successor.kind is not MemberKind.PERSON or successor.id == member.id:
            raise ValidationFailed("A successor is another active person.", errors=[("/successor", "not active")])
        return successor

    async def _lead_of_first_team(self, principal: Principal, member: Member) -> Member:
        memberships = sorted(await self._teams.memberships_of(principal.org_id, member.id), key=_joined_order)
        for membership in memberships:
            for other in sorted(await self._teams.members(principal.org_id, membership.team_id), key=_joined_order):
                if other.role is TeamRole.LEAD and other.member_id != member.id:
                    lead = await self._members.get(principal.org_id, other.member_id)
                    if lead is not None and lead.active:
                        return lead
        raise ValidationFailed(
            "The member's teams have no other active lead: name a successor.", errors=[("/successor", "required")]
        )

    async def reactivate(self, principal: Principal, member_id: uuid.UUID) -> Member:
        require_admin(principal)
        require_step_up(principal, await self._clock.now())
        # The member's row first: an erasure's approval locks it after its request and reads the status under it,
        # so the two queue on the row and the second sees the first's answer (D584).
        member = await self._members.lock(principal.org_id, member_id)
        if member is None:
            raise NotFound("member")
        if member.merged_into_member_id is not None:
            raise Conflict(ProblemType.TRANSITION_NOT_ALLOWED, "A merged placeholder is not reactivated.")
        previous = member.version
        events = member.reactivate()
        # before the row changes: privacy refuses while the member's erasure is approved (D584)
        await self._facts.publish(MemberReactivating(org_id=principal.org_id, member_id=member.id))
        await self._members.save(member, previous)
        await record(self._journal, principal, events)
        return member

    async def preview_merge(self, principal: Principal, placeholder_id: uuid.UUID, into_id: uuid.UUID) -> MergePreview:
        require_admin(principal)
        placeholder, into = await self._merge_pair(principal, placeholder_id, into_id)
        return MergePreview(placeholder, into, await self._references.count(principal.org_id, placeholder.id))

    async def merge(
        self, principal: Principal, placeholder_id: uuid.UUID, *, into_id: uuid.UUID, reason: str
    ) -> Member:
        """R32.3: cannot be undone. Journal entries keep naming the placeholder; readers follow the merge."""
        require_admin(principal)
        require_step_up(principal, await self._clock.now())
        text = require_reason(reason)
        placeholder, into = await self._merge_pair(principal, placeholder_id, into_id)
        previous = placeholder.version
        events = [
            EntryDraft(
                event.type,
                event.subject_type,
                event.subject_id,
                event.payload,
                (TextField("reason", text, principal.member_id),),
            )
            for event in placeholder.merge_into(into)
        ]
        await self._references.move(principal.org_id, placeholder.id, into.id)
        await self._members.save(placeholder, previous)
        await record(self._journal, principal, events)
        return placeholder

    async def _merge_pair(
        self, principal: Principal, placeholder_id: uuid.UUID, into_id: uuid.UUID
    ) -> tuple[Member, Member]:
        placeholder = await self.get(principal, placeholder_id)
        into = await self.get(principal, into_id)
        if placeholder.kind is not MemberKind.PLACEHOLDER or placeholder.merged_into_member_id is not None:
            raise Conflict(ProblemType.TRANSITION_NOT_ALLOWED, "Only an unmerged import placeholder is merged.")
        if into.kind is not MemberKind.PERSON or not into.active:
            raise Conflict(ProblemType.TRANSITION_NOT_ALLOWED, "A placeholder is merged into an active person.")
        return placeholder, into


def _joined_order(membership: TeamMembership) -> tuple[str, str]:
    added = membership.added_at.isoformat() if membership.added_at is not None else ""
    return added, str(membership.member_id)


@service
class InvitationService:
    def __init__(
        self,
        invitations: InvitationRepository,
        teams: TeamRepository,
        journal: Journal,
        clock: DatabaseClock,
        members: MemberRepository,
        organizations: OrganizationRepository | None = None,
    ) -> None:
        self._invitations = invitations
        self._teams = teams
        self._members = members
        self._organizations = organizations
        self._journal = journal
        self._clock = clock

    async def list(self, principal: Principal, page: PageRequest) -> Page[Invitation]:
        require_admin(principal)
        return await self._invitations.list_open(principal.org_id, page)

    async def _held_by(self, org_id: uuid.UUID, member: Member) -> str:
        """The refusal's words, naming the member who holds the email (admins see members' emails already)."""
        organization = await self._organizations.get(org_id) if self._organizations is not None else None
        where = sanitize_inline(organization.name) if organization is not None else "this organization"
        who = sanitize_inline(member.display_name)
        if member.status is MemberStatus.DEACTIVATED:
            return (
                f"{who} is a deactivated member of {where}. Reactivate them in People, then send them a link from "
                "Organization > Sign-in."
            )
        return (
            f"{who} is already a member of {where}. Send them a link from Organization > Sign-in to move their sign-in."
        )

    async def create(
        self,
        principal: Principal,
        *,
        email: str,
        org_role: OrgRole,
        team_id: uuid.UUID | None,
        team_role: TeamRole | None,
    ) -> Invitation:
        """An invitation that grants admin or auditor is a role change: it needs a fresh sign-in (C-BE-08)."""
        require_admin(principal)
        now = await self._clock.now()
        if org_role is not OrgRole.MEMBER:
            require_step_up(principal, now)
        if principal.member_id is None:
            raise Forbidden("A member invites.")
        if team_id is not None:
            team = await self._teams.get(principal.org_id, team_id)
            if team is None or team.archived:
                raise NotFound("team")
        holders = await self._members.holding_email(principal.org_id, email)
        if holders:
            # D342, D355, D357: that person moves to another identity by a link, never by a second member; a
            # deactivated member is reactivated first.
            raise Conflict(ProblemType.ALREADY_MEMBER, await self._held_by(principal.org_id, holders[0]))
        invitation, event = Invitation.invite(
            org_id=principal.org_id,
            invitation_id=uuid7(),
            email=email,
            org_role=org_role,
            invited_by=principal.member_id,
            now=now,
            team_id=team_id,
            team_role=team_role,
        )
        events: list[EntryDraft] = []
        found = await self._invitations.unaccepted_for(principal.org_id, email)
        if found is not None:
            if found.open(now):
                raise invitation_open(found.id)
            # D437: the expired one goes in this unit (the open-invitation index keys it until then), journaled
            # before the new one's member.invited; a replacement that lost a race to another admin's deletes nothing.
            if await self._invitations.delete(principal.org_id, found.id):
                events.append(
                    EntryDraft(
                        "member.invitation_replaced", "invitation", found.id, {"replaced_by": str(invitation.id)}
                    )
                )
        await self._invitations.add(invitation)
        await record(self._journal, principal, [*events, event])
        return invitation

    async def delete(self, principal: Principal, invitation_id: uuid.UUID) -> None:
        """deleteInvitation: an unaccepted invitation goes, journaled ``member.invitation_withdrawn`` with its role
        and never its email (D455)."""
        require_admin(principal)
        invitation = await self._invitations.get(principal.org_id, invitation_id)
        if invitation is None or invitation.accepted_at is not None:
            raise NotFound("invitation")
        if not await self._invitations.delete(principal.org_id, invitation_id):
            raise NotFound("invitation")
        await record(
            self._journal,
            principal,
            [
                EntryDraft(
                    "member.invitation_withdrawn",
                    "invitation",
                    invitation_id,
                    {"org_role": invitation.org_role.value},
                )
            ],
        )


def invitation_open(invitation_id: uuid.UUID) -> Conflict:
    """409 ``invitation-open`` naming the open invitation by its id only (D437): the caller is an admin, who reads the
    rest with listInvitations."""
    return Conflict(
        ProblemType.INVITATION_OPEN,
        "That email has an open invitation. Withdraw it before you send a new one.",
        extensions={"invitation": encode("inv", invitation_id)},
    )
