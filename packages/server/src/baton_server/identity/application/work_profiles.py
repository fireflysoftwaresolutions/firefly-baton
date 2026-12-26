"""A person's capacity, capabilities and away periods, who may see them, and the team roster (ADR 0045 decisions 8
to 10; R59.5, R59.7, R59.8, R31.6, D152, D158, H1, F11).

Writes:

- ``setMemberWork``: the person sets their capacity and capabilities, from the console or the device CLI; a lead of
  a team they belong to sets the capacity too, and the person is told; capabilities are the person's own.
- Away periods: the person (console or device CLI) or an admin adds and removes them; at most 20 that have not
  ended, counted under the member row's lock; the note goes to ``texts`` and the entry carries only its commitment.

A token an agent holds never writes any of these: 403 ``person-required`` with how the person does it.

Reads (D152): away dates and ``availability`` reach the person and readers who share a team or a project with them
(through the project's team or a grant, never organization-wide visibility); the note and the capabilities only the
person and the leads of their teams. Everyone else reads a member without them; ``listAwayPeriods`` answers 404 to
a reader who may not see the dates, an admin excepted, who reads the dates (an admin writes them) but not the note.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from pyfly.container import service

from baton_protocol.ids import encode
from baton_server.identity.application.people import record
from baton_server.identity.application.ports import (
    AgentRepository,
    AwayPeriodRepository,
    MemberNotices,
    MemberRepository,
    ProjectDirectory,
    TeamRepository,
)
from baton_server.identity.domain.availability import (
    Availability,
    AwayPeriod,
    ProfileRights,
    Viewer,
    availability,
    capabilities_event,
    capabilities_of,
    capacity_event,
    require_capabilities_rights,
    require_capacity_rights,
)
from baton_server.identity.domain.devices import Agent
from baton_server.identity.domain.organization import Member, MemberKind
from baton_server.identity.domain.teams import TeamMembership, TeamRole
from baton_server.journal.application.api import AsOf, Journal, TextView
from baton_server.shared.kernel.assignment import Channel, channel_of
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import (
    Forbidden,
    NotFound,
    PersonRequired,
    PreconditionRequired,
    TransitionNotAllowed,
)
from baton_server.shared.kernel.events import EntryDraft
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal
from baton_server.shared.kernel.text import sanitize_inline
from baton_server.shared.kernel.versions import require_version

NOTE_LIMIT = 200


def person_day(member: Member, now: dt.datetime) -> dt.date:
    """Today in the person's time zone (EC-105: away periods are calendar days there)."""
    return now.astimezone(ZoneInfo(member.time_zone)).date()


@dataclass(frozen=True, slots=True)
class MemberProfile:
    """A member as one reader may see them: ``capabilities`` and ``availability`` are None when hidden (D152)."""

    member: Member
    capabilities: tuple[str, ...] | None = None
    availability: Availability | None = None


@dataclass(frozen=True, slots=True)
class AwayPeriods:
    """A page of a person's away periods with the notes this reader may read (by text id)."""

    page: Page[AwayPeriod]
    notes: dict[uuid.UUID, TextView] = field(default_factory=dict[uuid.UUID, TextView])


@dataclass(frozen=True, slots=True)
class WorkFacts:
    """What routing work needs of a person: their capacity and capabilities, and whether they are away today."""

    capacity: int
    capabilities: tuple[str, ...]
    availability: Availability


@dataclass(frozen=True, slots=True)
class RosterRow:
    member: Member
    role: TeamRole
    capabilities: tuple[str, ...]
    agents: tuple[Agent, ...]
    availability: Availability | None


@dataclass(frozen=True, slots=True)
class TeamRoster:
    """Identity's part of the team view (R31.6): rows in name order, never by load; load and current work come from
    the contexts that hold the work."""

    team_id: uuid.UUID
    name: str
    rows: tuple[RosterRow, ...]


def _by_agent(principal: Principal) -> bool:
    return channel_of(principal) is Channel.AGENT


@service
class WorkProfileService:
    def __init__(
        self,
        members: MemberRepository,
        teams: TeamRepository,
        agents: AgentRepository,
        away: AwayPeriodRepository,
        projects: ProjectDirectory,
        notices: MemberNotices,
        journal: Journal,
        clock: DatabaseClock,
    ) -> None:
        self._members = members
        self._teams = teams
        self._agents = agents
        self._away = away
        self._projects = projects
        self._notices = notices
        self._journal = journal
        self._clock = clock

    # -- who sees what ---------------------------------------------------------------------------------------------

    async def viewers(self, principal: Principal, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Viewer]:
        """What the caller is to each member: themself, a lead of one of their teams, or someone who shares a team
        or a project with them. One read of the caller's teams, one per team, one of the projects."""
        wanted = list(dict.fromkeys(member_ids))
        reader = principal.member_id
        if reader is None or not wanted:
            return {member_id: Viewer() for member_id in wanted}
        teammates: set[uuid.UUID] = set()
        led: set[uuid.UUID] = set()
        for membership in await self._teams.memberships_of(principal.org_id, reader):
            people = {m.member_id for m in await self._teams.members(principal.org_id, membership.team_id)}
            teammates |= people
            if membership.role is TeamRole.LEAD:
                led |= people
        others = [member_id for member_id in wanted if member_id != reader and member_id not in teammates]
        held = await self._projects.projects_of_members(principal.org_id, [reader, *others]) if others else {}
        mine = held.get(reader, frozenset())
        return {
            member_id: Viewer(
                is_person=member_id == reader,
                leads_their_team=member_id in led and member_id != reader,
                shares=member_id in teammates or bool(mine & held.get(member_id, frozenset())),
            )
            for member_id in wanted
        }

    async def profiles(
        self, principal: Principal, members: Sequence[Member], *, moment: AsOf | None = None
    ) -> list[MemberProfile]:
        """Members with the capabilities and availability this reader may see, in the given order. With a past
        ``moment``, the capabilities and away periods are those of then, availability is that day's, and today's
        teams and projects decide what the reader sees (ADR 0036)."""
        if not members:
            return []
        ids = [member.id for member in members]
        viewers = await self.viewers(principal, ids)
        capabilities = await self._members.capabilities(principal.org_id, ids, moment=moment)
        dated = [member.id for member in members if viewers[member.id].sees_dates]
        now = moment.committed_at if moment is not None else await self._clock.now()
        earliest = min(person_day(member, now) for member in members)
        periods = (
            await self._away.upcoming(principal.org_id, dated, ends_on_or_after=earliest, moment=moment)
            if dated
            else {}
        )
        return [
            MemberProfile(
                member,
                capabilities.get(member.id, ()) if viewers[member.id].sees_capabilities else None,
                availability(periods.get(member.id, []), person_day(member, now))
                if viewers[member.id].sees_dates
                else None,
            )
            for member in members
        ]

    async def profile(self, principal: Principal, member: Member, *, moment: AsOf | None = None) -> MemberProfile:
        (found,) = await self.profiles(principal, [member], moment=moment)
        return found

    async def work_facts(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, WorkFacts]:
        """Each active person among ``member_ids``; unknown, inactive and placeholder members are left out."""
        found = await self._members.get_many(org_id, set(member_ids)) if member_ids else {}
        people = [m for m in found.values() if m.active and m.kind is MemberKind.PERSON]
        if not people:
            return {}
        now = await self._clock.now()
        ids = [m.id for m in people]
        capabilities = await self._members.capabilities(org_id, ids)
        earliest = min(person_day(m, now) for m in people)
        periods = await self._away.upcoming(org_id, ids, ends_on_or_after=earliest)
        return {
            m.id: WorkFacts(
                m.capacity, capabilities.get(m.id, ()), availability(periods.get(m.id, []), person_day(m, now))
            )
            for m in people
        }

    # -- capacity and capabilities ---------------------------------------------------------------------------------

    async def set_work(
        self,
        principal: Principal,
        member_id: uuid.UUID,
        *,
        based_on: int | None,
        capacity: int | None,
        capabilities: Sequence[str] | None,
    ) -> MemberProfile:
        """setMemberWork (R59.5, D158): journaled ``member.capacity_changed`` and ``member.capabilities_changed``.
        Every change names the version it is based on (428 without ``If-Match`` or ``base_version``, D178), so a
        lead and the person never overwrite each other's capacity unseen."""
        if based_on is None:
            raise PreconditionRequired
        if _by_agent(principal):
            raise PersonRequired(
                "Set capacity and capabilities yourself, in the console or with baton me capacity.",
                console_path="/org/teams",
                command="baton me capacity",
            )
        member = await self._members.lock(principal.org_id, member_id)
        if member is None:
            raise NotFound("member")
        rights = ProfileRights(
            is_person=principal.member_id == member.id,
            leads_their_team=(await self.viewers(principal, [member.id]))[member.id].leads_their_team,
        )
        if not (rights.is_person or rights.leads_their_team):
            raise Forbidden("Only the person, or for capacity a lead of one of their teams, sets this.")
        if not member.active or member.kind is not MemberKind.PERSON:
            raise TransitionNotAllowed("member", member.status.value, "setMemberWork", [])
        previous = member.version
        require_version(previous, based_on)
        events: list[EntryDraft] = []
        if capacity is not None:
            require_capacity_rights(rights)
            if member.set_capacity(capacity):
                events.append(capacity_event(member.id, capacity, rights))
        if capabilities is not None:
            require_capabilities_rights(rights)
            chosen = capabilities_of(capabilities)
            held = (await self._members.capabilities(principal.org_id, [member.id])).get(member.id, ())
            if chosen != tuple(sorted(held)):
                await self._members.set_capabilities(principal.org_id, member.id, chosen)
                if member.version == previous:
                    member.capabilities_changed()
                events.append(capabilities_event(member.id, chosen))
        if events:
            await self._members.save(member, previous)
            await record(self._journal, principal, events)
            if (
                capacity is not None
                and not rights.is_person
                and any(event.type == "member.capacity_changed" for event in events)
            ):
                await self._notices.tell(
                    member.org_id,
                    [member.id],
                    summary=f"A lead of your team set your capacity to {capacity}.",
                    ref_type="member",
                    ref_id=encode("mbr", member.id),
                )
        return await self.profile(principal, member)

    # -- away periods ------------------------------------------------------------------------------------------------

    async def list_away(
        self,
        principal: Principal,
        member_id: uuid.UUID,
        page: PageRequest,
        *,
        from_day: dt.date | None,
        moment: AsOf | None = None,
    ) -> AwayPeriods:
        member = await self._members.get(principal.org_id, member_id, moment=moment)
        if member is None:
            raise NotFound("member")
        viewer = (await self.viewers(principal, [member.id]))[member.id]
        if not (viewer.sees_dates or principal.org_role is OrgRole.ADMIN):
            raise NotFound("member")
        now = moment.committed_at if moment is not None else await self._clock.now()
        day = from_day or person_day(member, now)
        found = await self._away.list(principal.org_id, member.id, page, ends_on_or_after=day, moment=moment)
        notes: dict[uuid.UUID, TextView] = {}
        if viewer.sees_note:
            ids = [period.note_text_id for period in found.items if period.note_text_id is not None]
            notes = await self._journal.texts(principal.org_id, ids) if ids else {}
        return AwayPeriods(found, notes)

    async def add_away(
        self,
        principal: Principal,
        member_id: uuid.UUID,
        *,
        starts_on: dt.date,
        ends_on: dt.date,
        note: str | None,
    ) -> tuple[AwayPeriod, TextView | None]:
        """addAwayPeriod: ``member.away_added`` with the period's id and dates; the note's words stay in ``texts``."""
        member = await self._writable_member(principal, member_id)
        now = await self._clock.now()
        today = person_day(member, now)
        upcoming = await self._away.count_upcoming(principal.org_id, member.id, ends_on_or_after=today)
        text = (
            await self._journal.store_text(
                principal.org_id, "note", note, author_member_id=principal.member_id, limit=NOTE_LIMIT
            )
            if note
            else None
        )
        period, event = AwayPeriod.mark(
            org_id=principal.org_id,
            period_id=uuid7(),
            member_id=member.id,
            starts_on=starts_on,
            ends_on=ends_on,
            today=today,
            upcoming=upcoming,
            now=now,
            note=text,
        )
        await self._away.add(period)
        await record(self._journal, principal, [event])
        shown = (
            TextView(text.text_id, "note", text.text, principal.member_id, False)
            if text is not None and text.text_id is not None
            else None
        )
        return period, shown

    async def remove_away(self, principal: Principal, member_id: uuid.UUID, period_id: uuid.UUID) -> None:
        member = await self._writable_member(principal, member_id)
        period = await self._away.get(principal.org_id, period_id)
        if period is None or period.member_id != member.id:
            raise NotFound("away period")
        await self._away.delete(principal.org_id, period.id)
        await record(self._journal, principal, [period.removed()])

    async def _writable_member(self, principal: Principal, member_id: uuid.UUID) -> Member:
        """The person (console or device CLI) or an admin; never a token an agent holds (R59.7)."""
        if _by_agent(principal):
            raise PersonRequired(
                "Mark away periods yourself, in the console or with baton me away.",
                console_path="/org/teams",
                command="baton me away",
            )
        if principal.member_id != member_id and principal.org_role is not OrgRole.ADMIN:
            raise Forbidden("Only the person or an admin marks their away periods.")
        member = await self._members.lock(principal.org_id, member_id)
        if member is None:
            raise NotFound("member")
        if not member.active or member.kind is not MemberKind.PERSON:
            raise TransitionNotAllowed("member", member.status.value, "mark an away period", [])
        return member

    # -- the team roster ---------------------------------------------------------------------------------------------

    async def roster(self, principal: Principal, team_id: uuid.UUID) -> TeamRoster:
        """Each active person of the team, in name order, with their role, capacity, agents, and the capabilities
        and availability this reader may see (D152, H1)."""
        team = await self._teams.get(principal.org_id, team_id)
        if team is None:
            raise NotFound("team")
        memberships: dict[uuid.UUID, TeamMembership] = {
            m.member_id: m for m in await self._teams.members(principal.org_id, team.id)
        }
        people = await self._members.get_many(principal.org_id, list(memberships))
        active = sorted(
            (member for member in people.values() if member.active and member.kind is MemberKind.PERSON),
            key=lambda member: (member.display_name.casefold(), str(member.id)),
        )
        profiles = await self.profiles(principal, active)
        rows: list[RosterRow] = []
        for found in profiles:
            agents = await self._agents_of(principal, found.member.id)
            rows.append(
                RosterRow(
                    member=found.member,
                    role=memberships[found.member.id].role,
                    capabilities=found.capabilities or (),
                    agents=agents,
                    availability=found.availability,
                )
            )
        return TeamRoster(team.id, sanitize_inline(team.name), tuple(rows))

    async def _agents_of(self, principal: Principal, member_id: uuid.UUID) -> tuple[Agent, ...]:
        found: list[Agent] = []
        page = PageRequest(limit=100)
        while True:
            chunk = await self._agents.list(principal.org_id, page, member_id=member_id)
            found.extend(chunk.items)
            if chunk.next_cursor is None:
                return tuple(sorted(found, key=lambda agent: (agent.host_kind, agent.label, str(agent.id))))
            page = PageRequest.of(100, chunk.next_cursor)
