"""Members and invitations: the directory an admin manages (R1.4, R16.12, R32.3, UC-22, C-BE-04, C-BE-08,
C-BE-09).

Privileged changes (roles, deactivation, reactivation, merging a placeholder, invitations that grant admin or
auditor) need an admin with a fresh sign-in or an admin token (``require_step_up``). A member changes their own name
and time zone. Every change is journaled in the organization's chain in the same unit; a role change or a
deactivation also evicts the member's cached principals, so it holds on the next call.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from pyfly.container import service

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
from baton_server.identity.domain.events import MemberDeactivated
from baton_server.identity.domain.organization import Member, MemberKind, require_reason
from baton_server.identity.domain.teams import Invitation, TeamMembership, TeamRole
from baton_server.identity.domain.tokens import RevocationReason
from baton_server.journal.application.api import AsOf, Journal
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft, TextField
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, Surface
from baton_server.shared.kernel.versions import require_version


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
        await self._delegations.revoke_for_member(member.org_id, member.id, now)
        await record(self._journal, principal, events)
        self._authenticator.evict_member(member.org_id, member.id)
        await self._facts.publish(
            MemberDeactivated(
                org_id=member.org_id, member_id=member.id, successor_id=successor.id, handoff_id=handoff_id
            )
        )
        return member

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
        member = await self.get(principal, member_id)
        if member.merged_into_member_id is not None:
            raise Conflict(ProblemType.TRANSITION_NOT_ALLOWED, "A merged placeholder is not reactivated.")
        previous = member.version
        events = member.reactivate()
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
        self, invitations: InvitationRepository, teams: TeamRepository, journal: Journal, clock: DatabaseClock
    ) -> None:
        self._invitations = invitations
        self._teams = teams
        self._journal = journal
        self._clock = clock

    async def list(self, principal: Principal, page: PageRequest) -> Page[Invitation]:
        require_admin(principal)
        return await self._invitations.list_open(principal.org_id, page)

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
        await self._invitations.add(invitation)
        await record(self._journal, principal, [event])
        return invitation

    async def delete(self, principal: Principal, invitation_id: uuid.UUID) -> None:
        require_admin(principal)
        invitation = await self._invitations.get(principal.org_id, invitation_id)
        if invitation is None or invitation.accepted_at is not None:
            raise NotFound("invitation")
        await self._invitations.delete(principal.org_id, invitation_id)
