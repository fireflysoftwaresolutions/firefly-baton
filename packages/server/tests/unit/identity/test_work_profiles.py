"""Capacity, capabilities and away periods (R59.5, R59.7, R46.8, D152, D158, H1, F11): who sets them, who sees
them, and what the journal keeps."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid

import pytest

from baton_server.identity.application.devices import DeviceService
from baton_server.identity.application.work_profiles import WorkProfileService
from baton_server.identity.domain.availability import Availability, AwayPeriod, availability
from baton_server.identity.domain.devices import Agent
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus
from baton_server.identity.domain.teams import Team, TeamMembership, TeamRole
from baton_server.identity.domain.tokens import TokenKind
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import (
    Forbidden,
    NotFound,
    PersonRequired,
    PreconditionRequired,
    ValidationFailed,
)
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, Surface
from packages.server.tests.unit.identity.fakes import Agents, AwayPeriods
from packages.server.tests.unit.identity.test_identity_access import BEA, Directory
from packages.server.tests.unit.identity.test_identity_services import ANA, ORG
from packages.server.tests.unit.shared.clock import START

CARL = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c0c0")
DORA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000d0d0")
SHARED_PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000f1")
TODAY = START.date()
SIGNED_IN = dt.timedelta(hours=1)


class Profiles(Directory):
    """Ana leads Research with Bea in it; Carl shares a project with Bea through a grant; Dora shares nothing."""

    def __init__(self) -> None:
        super().__init__()
        for member_id, name in ((CARL, "Carl"), (DORA, "Dora")):
            self.state.members[member_id] = Member(
                ORG, member_id, MemberKind.PERSON, MemberStatus.ACTIVE, OrgRole.MEMBER, name, START
            )
        self.team = Team(ORG, uuid.uuid4(), "Research", START)
        self.state.teams[self.team.id] = self.team
        self.state.memberships[(self.team.id, ANA)] = TeamMembership(self.team.id, ANA, TeamRole.LEAD, START)
        self.state.memberships[(self.team.id, BEA)] = TeamMembership(self.team.id, BEA, TeamRole.MEMBER, START)
        self.projects.held = {BEA: frozenset({SHARED_PROJECT}), CARL: frozenset({SHARED_PROJECT})}
        self.agents = Agents(self.state)
        self.away = AwayPeriods(self.state)
        self.profiles = WorkProfileService(
            self.members, self.teams, self.agents, self.away, self.projects, self.notices, self.journal, self.clock
        )

    def person(self, member_id: uuid.UUID, role: OrgRole = OrgRole.MEMBER) -> Principal:
        return self.as_member(member_id, role, signed_in=SIGNED_IN)

    def entries(self, entry_type: str) -> list[dict[str, object]]:
        return [
            dict(entry.payload)
            for entries in self.journal_store.entries_by_chain.values()
            for entry in entries
            if entry.type == entry_type
        ]


def _agent(principal: Principal) -> Principal:
    return dataclasses.replace(
        principal,
        console_session_id=None,
        token_kind=TokenKind.SESSION.value,
        trust=TrustLevel.DEVICE_HOOK,
        surface=Surface.LOCAL,
    )


def _period(starts: int, ends: int) -> AwayPeriod:
    return AwayPeriod(ORG, uuid.uuid4(), BEA, TODAY + dt.timedelta(days=starts), TODAY + dt.timedelta(days=ends), START)


# -- capacity and capabilities -------------------------------------------------------------------------------------


async def test_a_person_sets_their_capacity_and_capabilities_and_both_are_journaled() -> None:
    world = Profiles()

    profile = await world.profiles.set_work(
        world.person(BEA), BEA, based_on=1, capacity=8, capabilities=["writing", "research"]
    )

    assert (profile.member.capacity, profile.capabilities) == (8, ("research", "writing"))
    assert world.entries("member.capacity_changed") == [{"capacity": 8, "by_lead": False}]
    assert world.entries("member.capabilities_changed") == [{"capabilities": ["research", "writing"]}]
    assert world.notices.told == []


async def test_a_lead_sets_a_members_capacity_and_the_member_is_told_but_never_their_capabilities() -> None:
    world = Profiles()
    lead = world.person(ANA)

    profile = await world.profiles.set_work(lead, BEA, based_on=1, capacity=3, capabilities=None)
    with pytest.raises(Forbidden):
        await world.profiles.set_work(lead, BEA, based_on=2, capacity=None, capabilities=["data"])

    assert profile.member.capacity == 3
    assert world.entries("member.capacity_changed") == [{"capacity": 3, "by_lead": True}]
    assert world.notices.told == [(BEA, "A lead of your team set your capacity to 3.")]
    assert world.state.capabilities.get(BEA, ()) == ()


async def test_nobody_else_sets_a_persons_capacity_and_no_agent_token_sets_its_own() -> None:
    """AC-337 (in part: an agent's capacity, the lead's read): Nobody else sets a person's capacity."""
    world = Profiles()

    with pytest.raises(Forbidden):
        await world.profiles.set_work(world.person(CARL), BEA, based_on=1, capacity=9, capabilities=None)
    with pytest.raises(PersonRequired) as agent:
        await world.profiles.set_work(_agent(world.person(BEA)), BEA, based_on=1, capacity=9, capabilities=None)

    assert agent.value.extensions["how"] == {"console_path": "/org/teams", "command": "baton me capacity"}
    assert world.state.members[BEA].capacity == 5


async def test_a_capacity_change_without_the_version_it_is_based_on_changes_nothing() -> None:
    world = Profiles()

    with pytest.raises(PreconditionRequired) as missing:
        await world.profiles.set_work(world.person(BEA), BEA, based_on=None, capacity=9, capabilities=None)
    # Before the person check: a device token's request without a version must not wait for a confirmation that
    # could only end in 428.
    with pytest.raises(PreconditionRequired):
        await world.profiles.set_work(_agent(world.person(BEA)), BEA, based_on=None, capacity=9, capabilities=None)

    assert missing.value.status == 428
    assert world.state.members[BEA].capacity == 5
    assert world.entries("member.capacity_changed") == []


async def test_an_outsider_learns_nothing_of_a_members_state_from_a_refused_change() -> None:
    world = Profiles()
    world.state.members[BEA].status = MemberStatus.DEACTIVATED

    with pytest.raises(Forbidden):
        await world.profiles.set_work(world.person(CARL), BEA, based_on=1, capacity=9, capabilities=None)


async def test_capacity_and_capabilities_are_checked_before_anything_changes() -> None:
    world = Profiles()
    me = world.person(BEA)

    with pytest.raises(ValidationFailed):
        await world.profiles.set_work(me, BEA, based_on=1, capacity=51, capabilities=None)
    with pytest.raises(ValidationFailed):
        await world.profiles.set_work(me, BEA, based_on=1, capacity=None, capabilities=["Writing"])
    with pytest.raises(ValidationFailed):
        await world.profiles.set_work(me, BEA, based_on=1, capacity=None, capabilities=["data", "data"])

    assert world.entries("member.capacity_changed") == world.entries("member.capabilities_changed") == []


async def test_an_agents_capacity_is_its_persons_alone() -> None:
    world = Profiles()
    agent = Agent(ORG, uuid.uuid4(), "claude-code", "laptop", START, member_id=BEA)
    world.state.agents[agent.id] = agent
    devices = DeviceService(
        world.devices, world.agents, world.tokens, world.notifier, world.watermarks, world.journal, world.facts,
        world.clock, world.teams,
    )  # fmt: skip
    own_session = dataclasses.replace(_agent(world.person(BEA)), agent_id=agent.id)

    with pytest.raises(PersonRequired):
        await devices.update_agent(
            own_session, agent.id, based_on=1, label=None, capabilities=None, surfaces=None, capacity=20
        )
    changed = await devices.update_agent(
        world.person(BEA), agent.id, based_on=1, label=None, capabilities=None, surfaces=None, capacity=4
    )

    assert changed.capacity == 4
    assert world.entries("agent.capacity_changed") == [{"capacity": 4}]


# -- who sees what ----------------------------------------------------------------------------------------------------


async def test_capabilities_reach_the_person_and_their_leads_and_dates_reach_whoever_shares_a_team_or_project() -> None:
    world = Profiles()
    world.state.capabilities[BEA] = ("writing",)
    period = _period(-1, 2)
    world.state.away[period.id] = period
    bea = world.state.members[BEA]

    seen = {who: await world.profiles.profile(world.person(who), bea) for who in (BEA, ANA, CARL, DORA)}

    assert {who: found.capabilities for who, found in seen.items()} == {
        BEA: ("writing",),
        ANA: ("writing",),
        CARL: None,
        DORA: None,
    }
    away = Availability(away=True, until=TODAY + dt.timedelta(days=2), next=None)
    assert {who: found.availability for who, found in seen.items()} == {BEA: away, ANA: away, CARL: away, DORA: None}


async def test_the_note_reaches_the_person_and_their_leads_and_the_journal_never_holds_it() -> None:
    """AC-328: Away people are offered no work, and their notes stay private (the note)."""
    world = Profiles()
    note = "medical leave, back on the 5th"

    period, shown = await world.profiles.add_away(
        world.person(BEA), BEA, starts_on=TODAY, ends_on=TODAY + dt.timedelta(days=3), note=note
    )
    lists = {
        who: await world.profiles.list_away(world.person(who), BEA, PageRequest(limit=50), from_day=None)
        for who in (BEA, ANA, CARL)
    }

    assert shown is not None
    assert shown.body == note
    assert {who: [p.id for p in found.page.items] for who, found in lists.items()} == {
        BEA: [period.id],
        ANA: [period.id],
        CARL: [period.id],
    }
    assert {who: bool(found.notes) for who, found in lists.items()} == {BEA: True, ANA: True, CARL: False}
    (payload,) = world.entries("member.away_added")
    assert payload == {
        "period": str(period.id),
        "starts_on": TODAY.isoformat(),
        "ends_on": (TODAY + dt.timedelta(days=3)).isoformat(),
    }
    assert note not in str(world.entries("member.away_added"))


async def test_a_reader_who_shares_nothing_finds_no_away_periods_and_an_admin_sees_dates_only() -> None:
    world = Profiles()
    await world.profiles.add_away(world.person(BEA), BEA, starts_on=TODAY, ends_on=TODAY, note="dentist")

    with pytest.raises(NotFound):
        await world.profiles.list_away(world.person(DORA), BEA, PageRequest(limit=50), from_day=None)
    admin = await world.profiles.list_away(world.person(DORA, OrgRole.ADMIN), BEA, PageRequest(limit=50), from_day=None)

    assert len(admin.page.items) == 1
    assert admin.notes == {}


# -- away periods: who writes them and their limits --------------------------------------------------------------------


async def test_only_the_person_or_an_admin_marks_an_away_period_and_never_an_agent_token() -> None:
    world = Profiles()
    days = {"starts_on": TODAY, "ends_on": TODAY + dt.timedelta(days=1), "note": None}

    with pytest.raises(Forbidden):
        await world.profiles.add_away(world.person(ANA), BEA, **days)
    with pytest.raises(PersonRequired):
        await world.profiles.add_away(_agent(world.person(BEA)), BEA, **days)
    by_admin, _ = await world.profiles.add_away(world.person(DORA, OrgRole.ADMIN), BEA, **days)
    await world.profiles.remove_away(world.person(BEA), BEA, by_admin.id)

    assert world.state.away == {}
    assert [e["period"] for e in world.entries("member.away_removed")] == [str(by_admin.id)]


async def test_away_periods_end_within_a_year_and_at_most_twenty_are_open() -> None:
    world = Profiles()
    me = world.person(BEA)

    with pytest.raises(ValidationFailed):
        await world.profiles.add_away(me, BEA, starts_on=TODAY, ends_on=TODAY - dt.timedelta(days=1), note=None)
    with pytest.raises(ValidationFailed):
        await world.profiles.add_away(
            me, BEA, starts_on=TODAY - dt.timedelta(days=3), ends_on=TODAY - dt.timedelta(days=1), note=None
        )
    with pytest.raises(ValidationFailed):
        await world.profiles.add_away(me, BEA, starts_on=TODAY, ends_on=dt.date(2027, 12, 22), note=None)
    last_day, _ = await world.profiles.add_away(me, BEA, starts_on=TODAY, ends_on=dt.date(2027, 12, 21), note=None)
    for week in range(1, 20):
        start = TODAY + dt.timedelta(weeks=week)
        await world.profiles.add_away(me, BEA, starts_on=start, ends_on=start, note=None)
    with pytest.raises(ValidationFailed):
        await world.profiles.add_away(me, BEA, starts_on=TODAY, ends_on=TODAY, note=None)

    assert last_day.ends_on == dt.date(2027, 12, 21)
    assert len(world.state.away) == 20


async def test_another_members_away_period_is_not_removed_through_your_own_address() -> None:
    world = Profiles()
    theirs, _ = await world.profiles.add_away(world.person(BEA), BEA, starts_on=TODAY, ends_on=TODAY, note=None)

    with pytest.raises(NotFound):
        await world.profiles.remove_away(world.person(CARL), CARL, theirs.id)

    assert theirs.id in world.state.away


async def test_the_persons_day_is_the_one_in_their_time_zone() -> None:
    world = Profiles()
    world.state.members[BEA].time_zone = "Pacific/Kiritimati"  # UTC+14: already 22 December there
    tomorrow_utc = TODAY + dt.timedelta(days=1)

    with pytest.raises(ValidationFailed):
        await world.profiles.add_away(world.person(BEA), BEA, starts_on=TODAY, ends_on=TODAY, note=None)
    period, _ = await world.profiles.add_away(
        world.person(BEA), BEA, starts_on=tomorrow_utc, ends_on=tomorrow_utc, note=None
    )

    assert period.starts_on == tomorrow_utc


# -- availability ------------------------------------------------------------------------------------------------------


def test_touching_periods_are_one_absence_and_next_is_the_first_after_it() -> None:
    periods = [_period(-2, 1), _period(2, 4), _period(10, 12), _period(6, 7)]

    assert availability(periods, TODAY) == Availability(
        away=True, until=TODAY + dt.timedelta(days=4), next=(TODAY + dt.timedelta(days=6), TODAY + dt.timedelta(days=7))
    )
    assert availability(periods, TODAY + dt.timedelta(days=5)) == Availability(
        away=False, until=None, next=(TODAY + dt.timedelta(days=6), TODAY + dt.timedelta(days=7))
    )
    assert availability([_period(-5, -1)], TODAY) == Availability(away=False, until=None, next=None)


# -- the team roster and the facts for routing work -------------------------------------------------------------------


async def test_the_roster_lists_active_people_by_name_with_their_agents_and_what_this_reader_may_see() -> None:
    world = Profiles()
    world.state.members[BEA].display_name = "Aaron"  # sorts before Ana
    world.state.memberships[(world.team.id, CARL)] = TeamMembership(world.team.id, CARL, TeamRole.MEMBER, START)
    world.state.members[CARL].status = MemberStatus.DEACTIVATED
    world.state.capabilities[BEA] = ("writing",)
    agent = Agent(ORG, uuid.uuid4(), "claude-code", "laptop", START, member_id=BEA, capacity=2)
    world.state.agents[agent.id] = agent

    as_lead = await world.profiles.roster(world.person(ANA), world.team.id)
    as_member = await world.profiles.roster(world.person(BEA), world.team.id)

    assert [(row.member.id, row.role) for row in as_lead.rows] == [(BEA, TeamRole.MEMBER), (ANA, TeamRole.LEAD)]
    assert [a.capacity for a in as_lead.rows[0].agents] == [2]
    assert as_lead.rows[0].capabilities == ("writing",)
    assert {row.member.id: row.capabilities for row in as_member.rows} == {BEA: ("writing",), ANA: ()}
    assert all(row.availability is not None for row in as_member.rows)


async def test_routing_facts_name_each_active_persons_capacity_capabilities_and_absence() -> None:
    world = Profiles()
    world.state.members[BEA].capacity = 7
    world.state.capabilities[BEA] = ("data",)
    period = _period(0, 3)
    world.state.away[period.id] = period
    world.state.members[CARL].status = MemberStatus.DEACTIVATED

    facts = await world.profiles.work_facts(ORG, [BEA, CARL, ANA])

    assert set(facts) == {BEA, ANA}
    assert (facts[BEA].capacity, facts[BEA].capabilities) == (7, ("data",))
    assert facts[BEA].availability.until == TODAY + dt.timedelta(days=3)
    assert not facts[ANA].availability.away
