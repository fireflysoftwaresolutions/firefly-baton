"""Teams, their leads and their members (R59.1, R59.2, R59.4, D143, D146; ADR 0045 decision 7).

Who may do what:

- **Create** a team: an admin with the admin scope (a console sign-in under 15 minutes old, or an admin token). It
  names 1 to 20 leads, the creating admin by default.
- **Rename**: an admin with the admin scope, or a lead of the team from the console session. **Archive**: an admin
  with the admin scope; refused with 409 ``work-in-flight`` naming the projects while the team owns one that is not
  archived.
- **Membership** (add, promote, demote, remove): an admin with the admin scope, or a lead of the team from the
  console with a sign-in under 15 minutes old. The team keeps at least one lead (409 ``last-lead``). A removal says
  why (10 to 500 characters) and names who takes the member's open work, the caller by default; it is journaled with
  the handoff, and ``TeamMemberRemoved`` lets the handoffs context move that work as one handoff in the same unit.
  Making a lead or member a viewer (D200) moves their work the same way through ``TeamMemberLowered``: the change
  names who takes it and says why when any work moves (422 ``reason-required`` from the handover otherwise).

A token an agent holds never changes a team: every write answers 403 ``person-required`` (renames and archives) or
403 (membership) for it. Every change is journaled in the organization's chain and the member it concerns is told.
Every membership change publishes the portfolio's ``ProjectAccessChanged`` for each of the team's projects
(``team_roles_changed``), whose roles follow the team's: the changes here and a restore's applied again, a group
mapping's at sign-in, and a person's first sign-in into a team through an invitation, a verified domain, the bootstrap
or the provider's group.
Membership changes run under the team row's lock, so two concurrent demotions cannot leave a team without a lead.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from pyfly.container import service

from baton_protocol.ids import encode
from baton_server.identity.application.authentication import require_recent_sign_in, require_step_up
from baton_server.identity.application.people import record, require_admin
from baton_server.identity.application.ports import (
    AccessRestored,
    MemberNotices,
    MemberRepository,
    OrganizationRepository,
    ProjectDirectory,
    RestoredGrants,
    TeamHandover,
    TeamRepository,
)
from baton_server.identity.domain.events import TeamMemberLowered, TeamMemberRemoved
from baton_server.identity.domain.organization import Member, MemberKind, Organization
from baton_server.identity.domain.teams import (
    Team,
    TeamMembership,
    TeamRole,
    lowering_reason,
    lowers_to_viewer,
    membership_events,
    removal_reason,
    require_a_lead_remains,
)
from baton_server.journal.application.api import AsOf, Journal
from baton_server.portfolio.domain.events import ProjectAccessChanged
from baton_server.shared.kernel.assignment import Channel, channel_of
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import (
    Forbidden,
    LastLead,
    NotFound,
    PersonRequired,
    TransitionNotAllowed,
    ValidationFailed,
    WorkInFlight,
)
from baton_server.shared.kernel.events import ChainRef, TextField
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal
from baton_server.shared.kernel.text import sanitize_inline
from baton_server.shared.kernel.versions import require_version


@dataclass(frozen=True, slots=True)
class TeamView:
    team: Team
    members: tuple[TeamMembership, ...] = ()


def _console_path(team_id: uuid.UUID) -> str:
    """The team's page in the console (``org/teams/:team``)."""
    return f"/org/teams/{encode('team', team_id)}"


def _person_moves_work(team_id: uuid.UUID) -> None:
    """A team change that can move a member's open work (a removal, a lowering to viewer) is never made through a
    token an agent holds (ADR 0048 decision 4): 403 ``person-required`` before anything is read."""
    raise PersonRequired(
        "Only a person moves a member's work out of a team; your person makes this change in the console.",
        console_path=_console_path(team_id),
    )


def _by_agent(principal: Principal) -> bool:
    """A session, connector, delegated or service token: one an agent holds (R46.7)."""
    return channel_of(principal) is Channel.AGENT


TEAM_RANK = {TeamRole.VIEWER: 0, TeamRole.MEMBER: 1, TeamRole.LEAD: 2}
"""A lead does more than a member, who does more than a viewer: a restore lowers a role, never raises it."""
RESTORED_TEAM_REASON = (
    "the member left the team or became its viewer after the restored moment, and again after the restore"
)
"""The fixed reason of a team handoff a restore applied again: the one given went with the replaced database."""


async def team_roles_changed(facts: FactPublisher, org_id: uuid.UUID, project_ids: Iterable[uuid.UUID]) -> None:
    """A member joined or left a team or got another role in it, so who holds a role in each of the team's projects
    changed too (a lead of the owning team maintains them and gives lead, R2.12, D881): the portfolio's
    ``ProjectAccessChanged`` for each lets the contexts that ask a project's role holders ask again, so a step
    approval request whose approver lost the role is withdrawn and who holds it now is asked (R37.13, OQ-83)."""
    for project_id in project_ids:
        await facts.publish(ProjectAccessChanged(org_id, project_id))


@service
class TeamService:
    def __init__(
        self,
        teams: TeamRepository,
        members: MemberRepository,
        organizations: OrganizationRepository,
        projects: ProjectDirectory,
        notices: MemberNotices,
        journal: Journal,
        facts: FactPublisher,
        clock: DatabaseClock,
        handover: TeamHandover | None = None,
        grants: RestoredGrants | None = None,
    ) -> None:
        self._teams = teams
        self._members = members
        self._organizations = organizations
        self._projects = projects
        self._notices = notices
        self._journal = journal
        self._facts = facts
        self._clock = clock
        self._handover = handover
        self._grants = grants

    async def removal_preview(
        self, principal: Principal, team_id: uuid.UUID, member_id: uuid.UUID
    ) -> Mapping[str, object]:
        """previewTeamMemberRemoval (R59.4, D200): the member's open work that moves if they leave the team or become
        one of its viewers, in the team's projects where no grant of their own keeps them working (the projects the
        handover moves). An admin, or a lead of the team, reads it; anyone else 403, an unknown team or a member
        outside it 404."""
        if self._handover is None:
            raise LookupError("TeamService was built without the portfolio's work to hand over")
        team = await self._teams.get(principal.org_id, team_id)
        if team is None:
            raise NotFound("team")
        if principal.org_role is not OrgRole.ADMIN and not await self._leads(principal, team.id):
            raise Forbidden("An admin, or a lead of this team, previews what a member hands over.")
        if await self._teams.membership(principal.org_id, team.id, member_id) is None:
            raise NotFound("team member")
        projects = [project.id for project in await self._projects.team_projects(principal.org_id, team.id)]
        kept = await self._handover.projects_kept_by_grant(principal.org_id, member_id, projects)
        moving = [project for project in projects if project not in kept]
        return await self._handover.work_to_hand_over(principal.org_id, [member_id], moving)

    async def list(self, principal: Principal, page: PageRequest, *, moment: AsOf | None = None) -> Page[TeamView]:
        """listTeams: a page of teams by name, each with every membership (D726), the page's memberships read at
        once from the same snapshot, so as of ``moment`` they are the memberships of that moment; a team with none
        carries an empty list."""
        teams = await self._teams.list(principal.org_id, page, moment=moment)
        wanted = [team.id for team in teams.items]
        found = await self._teams.members_of_teams(principal.org_id, wanted, moment=moment) if wanted else {}
        return Page([TeamView(team, tuple(found.get(team.id, ()))) for team in teams.items], teams.next_cursor)

    async def get(self, principal: Principal, team_id: uuid.UUID, *, moment: AsOf | None = None) -> TeamView:
        team = await self._teams.get(principal.org_id, team_id, moment=moment)
        if team is None:
            raise NotFound("team")
        return TeamView(team, tuple(await self._teams.members(principal.org_id, team_id, moment=moment)))

    async def create(self, principal: Principal, *, name: str, leads: Sequence[uuid.UUID] | None = None) -> TeamView:
        """createTeam: the leads, the creating admin by default, are active people (R59.1)."""
        require_admin(principal)
        now = await self._clock.now()
        require_step_up(principal, now)
        if leads is None:
            if principal.member_id is None:
                raise ValidationFailed("Name the team's leads.", errors=[("/leads", "required")])
            leads = [principal.member_id]
        chosen = list(dict.fromkeys(leads))
        people = await self._members.get_many(principal.org_id, chosen) if chosen else {}
        for index, lead in enumerate(chosen):
            if not _active_person(people.get(lead)):
                raise ValidationFailed("A lead is an active person.", errors=[(f"/leads/{index}", "not active")])
        team, event = Team.create(org_id=principal.org_id, team_id=uuid7(), name=name, now=now, leads=chosen)
        await self._teams.add(team)
        for lead in chosen:
            await self._teams.put_member(principal.org_id, TeamMembership(team.id, lead, TeamRole.LEAD))
        await record(self._journal, principal, [event])
        await self._tell(principal, [lead for lead in chosen if lead != principal.member_id], team, "lead")
        return TeamView(team, tuple(await self._teams.members(principal.org_id, team.id)))

    async def update(
        self, principal: Principal, team_id: uuid.UUID, *, based_on: int | None, name: str | None, archived: bool | None
    ) -> TeamView:
        """updateTeam: an admin with the admin scope renames or archives; a lead renames from the console session;
        archiving waits until no project of the team is active (409 ``work-in-flight``)."""
        if _by_agent(principal):
            raise PersonRequired(
                "Rename or archive a team yourself, in the console.", console_path=_console_path(team_id)
            )
        team = await self._teams.lock(principal.org_id, team_id)
        if team is None:
            raise NotFound("team")
        now = await self._clock.now()
        if archived is not None:
            require_step_up(principal, now)
        elif not await self._may_rename(principal, team, now):
            if principal.org_role is OrgRole.ADMIN:
                require_step_up(principal, now)
            raise Forbidden("An admin, or a lead of this team in the console, renames it.")
        previous = team.version
        require_version(previous, based_on)
        if archived and not team.archived:
            owned = await self._projects.team_projects(team.org_id, team.id)
            active = [project for project in owned if not project.archived]
            if active:
                keys = ", ".join(project.key for project in active)
                raise WorkInFlight(
                    f"{team.name} owns projects that are not archived: {keys}. Archive them or move them to another "
                    "team first.",
                    projects=[encode("prj", project.id) for project in active],
                )
        organization = await self._organization(principal)
        events = team.change(
            now=now, name=name, archived=archived, default_team=team.id == organization.default_team_id
        )
        if team.version != previous:
            await self._teams.save(team, previous)
            await record(self._journal, principal, events)
        return TeamView(team, tuple(await self._teams.members(principal.org_id, team.id)))

    async def put_member(
        self,
        principal: Principal,
        team_id: uuid.UUID,
        member_id: uuid.UUID,
        role: TeamRole,
        *,
        reason: str | None = None,
        work_to: uuid.UUID | None = None,
    ) -> TeamMembership:
        """addTeamMember: add, promote or demote; only active people join; the last lead stays (D143). Making a lead
        or member a viewer (D200) hands their open work in the team's projects, where they keep no right to work, to
        ``work_to`` (the caller by default) as one handoff, as a removal does; ``reason`` is required when any work
        moves."""
        text = lowering_reason(reason)
        if _by_agent(principal) and role is TeamRole.VIEWER:
            _person_moves_work(team_id)
        team = await self._authorized_team(principal, team_id)
        current = await self._teams.members(principal.org_id, team.id)
        before = next((m for m in current if m.member_id == member_id), None)
        member = await self._members.get(principal.org_id, member_id)
        if member is None:
            raise NotFound("member")
        if not _active_person(member):
            raise TransitionNotAllowed("member", member.status.value, "join a team", [])
        require_a_lead_remains(team, current, member_id, role)
        membership = TeamMembership(team.id, member.id, role, before.added_at if before is not None else None)
        lowered = lowers_to_viewer(before, role)
        receiver = await self._receiver(principal, member_id, work_to) if lowered else None
        handoff_id = uuid7() if lowered else None
        reason_field = TextField("reason", text, principal.member_id) if lowered and text is not None else None
        events = membership_events(team.id, member.id, before, role, handoff_id=handoff_id, reason=reason_field)
        if events:
            await self._teams.put_member(principal.org_id, membership)
            await record(self._journal, principal, events)
            projects = tuple(project.id for project in await self._projects.team_projects(team.org_id, team.id))
            if receiver is not None and handoff_id is not None:
                await self._facts.publish(
                    TeamMemberLowered(
                        org_id=team.org_id,
                        team_id=team.id,
                        member_id=member.id,
                        work_to=receiver,
                        handoff_id=handoff_id,
                        project_ids=projects,
                        reason_given=text is not None,
                    )
                )
            await team_roles_changed(self._facts, team.org_id, projects)
            await self._tell(principal, [member.id], team, role.value)
        return await self._teams.membership(principal.org_id, team.id, member.id) or membership

    async def remove_member(
        self,
        principal: Principal,
        team_id: uuid.UUID,
        member_id: uuid.UUID,
        *,
        reason: str | None,
        work_to: uuid.UUID | None = None,
    ) -> uuid.UUID:
        """removeTeamMember: the reason, the last lead, and who takes the member's open work (the caller by default);
        answers the handoff's id. The work in the team's projects moves as that one handoff (D146)."""
        text = removal_reason(reason)
        if _by_agent(principal):
            _person_moves_work(team_id)
        team = await self._authorized_team(principal, team_id)
        current = await self._teams.members(principal.org_id, team.id)
        before = next((m for m in current if m.member_id == member_id), None)
        if before is None:
            raise NotFound("team member")
        require_a_lead_remains(team, current, member_id, None)
        receiver = await self._receiver(principal, member_id, work_to)
        handoff_id = uuid7()
        projects = tuple(project.id for project in await self._projects.team_projects(team.org_id, team.id))
        await self._teams.remove_member(principal.org_id, team.id, member_id)
        reason_field = TextField("reason", text, principal.member_id)
        await record(
            self._journal,
            principal,
            membership_events(team.id, member_id, before, None, handoff_id=handoff_id, reason=reason_field),
        )
        await self._facts.publish(
            TeamMemberRemoved(
                org_id=team.org_id,
                team_id=team.id,
                member_id=member_id,
                work_to=receiver,
                handoff_id=handoff_id,
                project_ids=projects,
            )
        )
        await team_roles_changed(self._facts, team.org_id, projects)
        if member_id != principal.member_id:
            await self._notices.tell(
                team.org_id,
                [member_id],
                summary=f"You left the team {sanitize_inline(team.name)}; your open work there was handed over.",
                ref_type="team",
                ref_id=encode("team", team.id),
            )
        return handoff_id

    async def lower_member_after_restore(
        self,
        org_id: uuid.UUID,
        team_id: uuid.UUID,
        member_id: uuid.UUID,
        role: TeamRole | None,
        receiver_id: uuid.UUID | None,
    ) -> AccessRestored:
        """A team member removed (``role`` None) or lowered after the moment a restore went back to, applied again by
        the system in the open unit (ADR 0037; ``baton-server revocations reapply``), only when the restored database
        holds them in the team with a higher role: nobody is added or raised. A team keeps its lead (D143): the only
        lead is left as they are (``LAST_LEAD``), and the caller tells the admins. A removal, and a change to viewer,
        hands the member's open work in the team's projects as one handoff to ``receiver_id``, who took it the first
        time, when the restored database holds them as another active person who may work wherever the member did
        there (D146, D200); otherwise nothing moves (``NO_RECEIVER``) and the caller tells the admins. Attributed to
        ``system``, a handoff with ``RESTORED_TEAM_REASON``: the reason given went with the replaced database."""
        team = await self._teams.lock(org_id, team_id)
        if team is None or await self._members.get(org_id, member_id) is None:
            return AccessRestored.ABSENT
        current = await self._teams.members(org_id, team.id)
        before = next((m for m in current if m.member_id == member_id), None)
        if before is None or (role is not None and TEAM_RANK[role] >= TEAM_RANK[before.role]):
            return AccessRestored.ALREADY
        try:
            require_a_lead_remains(team, current, member_id, role)
        except LastLead:
            return AccessRestored.LAST_LEAD
        moves = role is None or lowers_to_viewer(before, role)
        projects = tuple(project.id for project in await self._projects.team_projects(org_id, team.id))
        receiver = await self._restored_receiver(org_id, member_id, receiver_id, projects) if moves else None
        handoff_id = uuid7() if receiver is not None else None
        reason = TextField("reason", RESTORED_TEAM_REASON, None) if handoff_id is not None else None
        if role is None:
            await self._teams.remove_member(org_id, team.id, member_id)
        else:
            await self._teams.put_member(org_id, TeamMembership(team.id, member_id, role, before.added_at))
        events = membership_events(team.id, member_id, before, role, handoff_id=handoff_id, reason=reason)
        await self._journal.record(org_id, ChainRef.organization(org_id), events, Attribution.system(org_id))
        if receiver is not None and handoff_id is not None:
            if role is None:
                await self._facts.publish(
                    TeamMemberRemoved(
                        org_id=org_id,
                        team_id=team.id,
                        member_id=member_id,
                        work_to=receiver,
                        handoff_id=handoff_id,
                        project_ids=projects,
                    )
                )
            else:
                await self._facts.publish(
                    TeamMemberLowered(
                        org_id=org_id,
                        team_id=team.id,
                        member_id=member_id,
                        work_to=receiver,
                        handoff_id=handoff_id,
                        project_ids=projects,
                        reason_given=True,
                    )
                )
        await team_roles_changed(self._facts, org_id, projects)
        return AccessRestored.NO_RECEIVER if moves and receiver is None else AccessRestored.APPLIED

    async def _restored_receiver(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        receiver_id: uuid.UUID | None,
        project_ids: Sequence[uuid.UUID],
    ) -> uuid.UUID | None:
        """``receiver_id`` when the restored database holds them as another active person who may work in each of
        the team's projects where the member works, else None."""
        if receiver_id is None or receiver_id == member_id or self._grants is None:
            return None
        if not _active_person(await self._members.get(org_id, receiver_id)):
            return None
        needed = set(project_ids) & await self._grants.works_in(org_id, member_id)
        return receiver_id if needed <= await self._grants.works_in(org_id, receiver_id) else None

    async def _receiver(self, principal: Principal, member_id: uuid.UUID, work_to: uuid.UUID | None) -> uuid.UUID:
        """Who takes the work: an active person other than the one leaving, the caller by default."""
        chosen = work_to if work_to is not None else principal.member_id
        if chosen is None:
            raise ValidationFailed("Name who takes the member's open work.", errors=[("/work_to", "required")])
        receiver = await self._members.get(principal.org_id, chosen)
        if not _active_person(receiver) or chosen == member_id:
            raise ValidationFailed(
                "The open work goes to another active person.", errors=[("/work_to", "not an active person")]
            )
        return chosen

    async def _authorized_team(self, principal: Principal, team_id: uuid.UUID) -> Team:
        """The team, locked, after the membership rights (D143): an admin with the admin scope changes any team; a
        lead of this team changes its members from the console with a sign-in under 15 minutes old; never a token
        an agent holds."""
        team = await self._teams.lock(principal.org_id, team_id)
        if team is None:
            raise NotFound("team")
        if team.archived:
            raise TransitionNotAllowed("team", "archived", "change its members", [])
        now = await self._clock.now()
        if principal.org_role is OrgRole.ADMIN and principal.stepped_up(now):
            return team
        lead = await self._leads(principal, team.id)
        if lead and not _by_agent(principal) and principal.console_session_id is not None:
            require_recent_sign_in(principal, now)
            return team
        if principal.org_role is OrgRole.ADMIN:
            require_step_up(principal, now)
        if lead:
            raise Forbidden("A team lead changes the team's members in the console.")
        raise Forbidden("Only an admin or a lead of this team changes its members.")

    async def _may_rename(self, principal: Principal, team: Team, now: dt.datetime) -> bool:
        if principal.org_role is OrgRole.ADMIN and principal.stepped_up(now):
            return True
        return principal.console_session_id is not None and await self._leads(principal, team.id)

    async def _leads(self, principal: Principal, team_id: uuid.UUID) -> bool:
        if principal.member_id is None:
            return False
        membership = await self._teams.membership(principal.org_id, team_id, principal.member_id)
        return membership is not None and membership.role is TeamRole.LEAD

    async def _tell(self, principal: Principal, member_ids: Sequence[uuid.UUID], team: Team, role: str) -> None:
        told = [member_id for member_id in member_ids if member_id != principal.member_id]
        if told:
            await self._notices.tell(
                team.org_id,
                told,
                summary=f"You are now a {role} of the team {sanitize_inline(team.name)}.",
                ref_type="team",
                ref_id=encode("team", team.id),
            )

    async def _organization(self, principal: Principal) -> Organization:
        organization = await self._organizations.get(principal.org_id)
        if organization is None:
            raise NotFound("organization")
        return organization


def _active_person(member: Member | None) -> bool:
    return member is not None and member.active and member.kind is MemberKind.PERSON
