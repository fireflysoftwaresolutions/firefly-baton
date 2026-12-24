"""Teams with leads (R59.1, R59.2, R59.4, D143, D146): who creates, renames, archives and changes the members of a
team, the last lead, and a removal's reason and handoff."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from typing import cast

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.identity.application.organization import OrganizationService
from baton_server.identity.application.ports import AccessRestored, AgentRepository, InvitationRepository, TeamProject
from baton_server.identity.domain.events import TeamMemberLowered, TeamMemberRemoved
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus
from baton_server.identity.domain.teams import Team, TeamMembership, TeamRole
from baton_server.identity.domain.tokens import TokenKind
from baton_server.portfolio.domain.events import ProjectAccessChanged
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden, LastLead, PersonRequired, ValidationFailed, WorkInFlight
from baton_server.shared.kernel.principal import OrgRole, Principal, Surface
from packages.server.tests.unit.identity.fakes import Members, Organizations
from packages.server.tests.unit.identity.test_identity_access import BEA, Directory
from packages.server.tests.unit.identity.test_identity_services import ANA, ORG
from packages.server.tests.unit.shared.clock import START

CARL = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c0c0")
FRESH = dt.timedelta(minutes=1)
STALE = dt.timedelta(minutes=20)
REASON = "moved to the data team in May"


def _world() -> tuple[Directory, Team]:
    """Ana leads Research; Bea is a member; Carl is an active person outside it."""
    world = Directory()
    world.state.members[CARL] = Member(ORG, CARL, MemberKind.PERSON, MemberStatus.ACTIVE, OrgRole.MEMBER, "Carl", START)
    team = Team(ORG, uuid.uuid4(), "Research", START)
    world.state.teams[team.id] = team
    world.state.memberships[(team.id, ANA)] = TeamMembership(team.id, ANA, TeamRole.LEAD, START)
    world.state.memberships[(team.id, BEA)] = TeamMembership(team.id, BEA, TeamRole.MEMBER, START)
    return world, team


def _agent(principal: Principal) -> Principal:
    """The same person through a session token their agent holds."""
    return dataclasses.replace(
        principal,
        console_session_id=None,
        token_kind=TokenKind.SESSION.value,
        trust=TrustLevel.DEVICE_HOOK,
        surface=Surface.LOCAL,
    )


def _entries(world: Directory, entry_type: str) -> list[dict[str, object]]:
    return [
        dict(entry.payload)
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type == entry_type
    ]


# -- creating and changing a team ------------------------------------------------------------------------------------


async def test_a_new_team_is_led_by_the_creating_admin_unless_it_names_its_leads() -> None:
    world, _ = _world()
    admin = world.as_member(BEA, OrgRole.ADMIN, signed_in=FRESH)

    mine = await world.team_service.create(admin, name="Writing")
    named = await world.team_service.create(admin, name="Data", leads=[CARL, ANA])

    assert [(m.member_id, m.role) for m in mine.members] == [(BEA, TeamRole.LEAD)]
    assert {(m.member_id, m.role) for m in named.members} == {(CARL, TeamRole.LEAD), (ANA, TeamRole.LEAD)}
    assert _entries(world, "team.created")[1] == {"name": "Data", "leads": sorted([str(ANA), str(CARL)])}
    assert {member for member, _ in world.notices.told} == {CARL, ANA}


async def test_a_team_is_created_only_by_an_admin_signed_in_recently_with_active_leads() -> None:
    world, _ = _world()
    world.state.members[CARL].status = MemberStatus.DEACTIVATED

    with pytest.raises(Forbidden) as stale:
        await world.team_service.create(world.as_member(BEA, OrgRole.ADMIN, signed_in=STALE), name="Writing")
    with pytest.raises(ValidationFailed) as inactive:
        await world.team_service.create(
            world.as_member(BEA, OrgRole.ADMIN, signed_in=FRESH), name="Writing", leads=[CARL]
        )

    assert stale.value.slug is ProblemType.RECENT_SIGN_IN_REQUIRED
    assert inactive.value.extensions["errors"] == [{"pointer": "/leads/0", "message": "not active"}]


async def test_a_lead_renames_the_team_from_the_console_but_never_archives_it() -> None:
    world, team = _world()
    lead = world.as_member(ANA, OrgRole.MEMBER, signed_in=dt.timedelta(hours=3))

    renamed = await world.team_service.update(lead, team.id, based_on=1, name="Desk research", archived=None)
    with pytest.raises(Forbidden):
        await world.team_service.update(lead, team.id, based_on=renamed.team.version, name=None, archived=True)
    with pytest.raises(Forbidden):
        await world.team_service.update(
            world.as_member(BEA, OrgRole.MEMBER, signed_in=FRESH), team.id, based_on=None, name="Mine", archived=None
        )

    assert renamed.team.name == "Desk research"
    assert _entries(world, "team.renamed") == [{"name": "Desk research"}]


async def test_an_agent_token_never_renames_or_archives_a_team() -> None:
    world, team = _world()
    admin = world.as_member(ANA, OrgRole.ADMIN, signed_in=FRESH)

    with pytest.raises(PersonRequired) as refused:
        await world.team_service.update(_agent(admin), team.id, based_on=1, name="Hijacked", archived=None)

    assert refused.value.extensions["how"]["console_path"].startswith("/org/teams/team_")
    assert world.state.teams[team.id].name == "Research"


async def test_archiving_a_team_waits_until_none_of_its_projects_is_active_and_names_them() -> None:
    """AC-338: A team that owns active work is not archived."""
    world, team = _world()
    active, done = uuid.uuid4(), uuid.uuid4()
    world.projects.owned[team.id] = [
        TeamProject(active, "acme/market-study", False),
        TeamProject(done, "acme/old", True),
    ]
    admin = world.as_member(BEA, OrgRole.ADMIN, signed_in=FRESH)

    with pytest.raises(WorkInFlight) as refused:
        await world.team_service.update(admin, team.id, based_on=1, name=None, archived=True)
    assert not world.state.teams[team.id].archived
    world.projects.owned[team.id] = [TeamProject(done, "acme/old", True)]
    archived = await world.team_service.update(admin, team.id, based_on=1, name=None, archived=True)

    from baton_protocol.ids import encode

    assert refused.value.extensions["blocking"] == {"projects": [encode("prj", active)]}
    assert refused.value.detail == (
        "Research owns projects that are not archived: acme/market-study. Archive them or move them to another team "
        "first."
    )
    assert archived.team.archived


async def test_an_admin_whose_sign_in_is_old_does_not_archive_a_team() -> None:
    world, team = _world()

    with pytest.raises(Forbidden) as stale:
        await world.team_service.update(
            world.as_member(BEA, OrgRole.ADMIN, signed_in=STALE), team.id, based_on=1, name=None, archived=True
        )

    assert stale.value.slug is ProblemType.RECENT_SIGN_IN_REQUIRED


# -- membership and the last lead -------------------------------------------------------------------------------------


async def test_a_lead_promotes_and_demotes_from_the_console_with_a_recent_sign_in() -> None:
    world, team = _world()
    fresh = world.as_member(ANA, OrgRole.MEMBER, signed_in=FRESH)
    stale = world.as_member(ANA, OrgRole.MEMBER, signed_in=STALE)

    with pytest.raises(Forbidden) as old:
        await world.team_service.put_member(stale, team.id, BEA, TeamRole.LEAD)
    promoted = await world.team_service.put_member(fresh, team.id, BEA, TeamRole.LEAD)
    demoted = await world.team_service.put_member(fresh, team.id, ANA, TeamRole.MEMBER)

    assert old.value.slug is ProblemType.RECENT_SIGN_IN_REQUIRED
    assert (promoted.role, demoted.role) == (TeamRole.LEAD, TeamRole.MEMBER)
    assert (BEA, "You are now a lead of the team Research.") in world.notices.told


async def test_the_last_lead_is_neither_demoted_nor_removed() -> None:
    world, team = _world()
    lead = world.as_member(ANA, OrgRole.MEMBER, signed_in=FRESH)

    with pytest.raises(LastLead) as demoted:
        await world.team_service.put_member(lead, team.id, ANA, TeamRole.MEMBER)
    with pytest.raises(LastLead):
        await world.team_service.remove_member(lead, team.id, ANA, reason=REASON, work_to=BEA)

    assert demoted.value.slug is ProblemType.LAST_LEAD
    assert demoted.value.detail == "Research needs at least one lead."
    assert world.state.memberships[(team.id, ANA)].role is TeamRole.LEAD


async def test_an_agent_token_of_a_lead_changes_no_member() -> None:
    world, team = _world()
    lead = world.as_member(ANA, OrgRole.MEMBER, signed_in=FRESH)

    with pytest.raises(Forbidden):
        await world.team_service.put_member(_agent(lead), team.id, CARL, TeamRole.MEMBER)
    # A change that can move a member's open work is the person's own (ADR 0048 decision 4).
    with pytest.raises(PersonRequired) as removal:
        await world.team_service.remove_member(_agent(lead), team.id, BEA, reason=REASON)
    with pytest.raises(PersonRequired):
        await world.team_service.put_member(_agent(lead), team.id, BEA, TeamRole.VIEWER, reason=REASON)

    assert removal.value.extensions["how"]["console_path"] == f"/org/teams/{encode('team', team.id)}"
    assert (team.id, CARL) not in world.state.memberships
    assert world.state.memberships[(team.id, BEA)].role is TeamRole.MEMBER


# -- removal -----------------------------------------------------------------------------------------------------------


async def test_a_removal_says_why_and_hands_the_open_work_to_the_caller_by_default() -> None:
    world, team = _world()
    project = uuid.uuid4()
    world.projects.owned[team.id] = [TeamProject(project, "acme/market-study", False)]
    seen: list[TeamMemberRemoved] = []

    async def capture(fact: TeamMemberRemoved) -> None:
        seen.append(fact)

    world.facts.subscribe(TeamMemberRemoved, capture)
    lead = world.as_member(ANA, OrgRole.MEMBER, signed_in=FRESH)

    handoff = await world.team_service.remove_member(lead, team.id, BEA, reason=REASON)

    (fact,) = seen
    assert (fact.member_id, fact.work_to, fact.handoff_id, fact.project_ids) == (BEA, ANA, handoff, (project,))
    assert _entries(world, "team.member_removed") == [{"member": str(BEA), "handoff": str(handoff)}]
    (entry,) = [
        entry for entries in world.journal_store.entries_by_chain.values() for entry in entries
        if entry.type == "team.member_removed"
    ]  # fmt: skip
    assert REASON not in str(entry.payload)
    assert [field for field, _, _ in entry.text_refs] == ["reason"]
    assert (team.id, BEA) not in world.state.memberships
    assert [member for member, _ in world.notices.told] == [BEA]


async def test_a_removal_without_a_reason_of_ten_characters_changes_nothing() -> None:
    world, team = _world()
    lead = world.as_member(ANA, OrgRole.MEMBER, signed_in=FRESH)

    with pytest.raises(ValidationFailed) as short:
        await world.team_service.remove_member(lead, team.id, BEA, reason="left")
    with pytest.raises(ValidationFailed) as missing:
        await world.team_service.remove_member(lead, team.id, BEA, reason=None)

    assert short.value.slug is missing.value.slug is ProblemType.REASON_REQUIRED
    assert (team.id, BEA) in world.state.memberships


async def test_the_open_work_goes_to_another_active_person() -> None:
    world, team = _world()
    world.state.members[CARL].status = MemberStatus.DEACTIVATED
    admin = world.as_member(ANA, OrgRole.ADMIN, signed_in=FRESH)

    with pytest.raises(ValidationFailed) as to_self:
        await world.team_service.remove_member(admin, team.id, BEA, reason=REASON, work_to=BEA)
    with pytest.raises(ValidationFailed) as to_inactive:
        await world.team_service.remove_member(admin, team.id, BEA, reason=REASON, work_to=CARL)

    assert to_self.value.extensions["errors"] == to_inactive.value.extensions["errors"]
    assert (team.id, BEA) in world.state.memberships


# -- viewers (D200, ADR 0048) -----------------------------------------------------------------------------------------


def _lowerings(world: Directory) -> list[TeamMemberLowered]:
    seen: list[TeamMemberLowered] = []

    async def capture(fact: TeamMemberLowered) -> None:
        seen.append(fact)

    world.facts.subscribe(TeamMemberLowered, capture)
    return seen


async def test_making_a_member_a_viewer_hands_their_work_over_with_the_reason_to_the_caller_by_default() -> None:
    world, team = _world()
    project = uuid.uuid4()
    world.projects.owned[team.id] = [TeamProject(project, "acme/market-study", False)]
    seen = _lowerings(world)
    lead = world.as_member(ANA, OrgRole.MEMBER, signed_in=FRESH)

    membership = await world.team_service.put_member(lead, team.id, BEA, TeamRole.VIEWER, reason=REASON)

    assert membership.role is TeamRole.VIEWER
    (fact,) = seen
    assert (fact.member_id, fact.work_to, fact.project_ids, fact.reason_given) == (BEA, ANA, (project,), True)
    assert _entries(world, "team.role_changed") == [
        {"member": str(BEA), "role": "viewer", "handoff": str(fact.handoff_id)}
    ]
    (entry,) = [
        entry for entries in world.journal_store.entries_by_chain.values() for entry in entries
        if entry.type == "team.role_changed"
    ]  # fmt: skip
    assert [field for field, _, _ in entry.text_refs] == ["reason"]


async def test_a_viewer_change_without_a_reason_leaves_the_handover_to_ask_for_one() -> None:
    world, team = _world()
    seen = _lowerings(world)
    admin = world.as_member(ANA, OrgRole.ADMIN, signed_in=FRESH)

    await world.team_service.put_member(admin, team.id, BEA, TeamRole.VIEWER, work_to=CARL)

    (fact,) = seen
    assert (fact.work_to, fact.reason_given) == (CARL, False)
    (entry,) = [
        entry for entries in world.journal_store.entries_by_chain.values() for entry in entries
        if entry.type == "team.role_changed"
    ]  # fmt: skip
    assert entry.text_refs == ()


async def test_a_viewer_change_with_a_short_reason_or_to_the_member_changes_nothing() -> None:
    world, team = _world()
    seen = _lowerings(world)
    admin = world.as_member(ANA, OrgRole.ADMIN, signed_in=FRESH)

    with pytest.raises(ValidationFailed) as short:
        await world.team_service.put_member(admin, team.id, BEA, TeamRole.VIEWER, reason="left")
    with pytest.raises(ValidationFailed) as to_self:
        await world.team_service.put_member(admin, team.id, BEA, TeamRole.VIEWER, reason=REASON, work_to=BEA)

    assert short.value.slug is ProblemType.REASON_REQUIRED
    assert to_self.value.extensions["errors"] == [{"pointer": "/work_to", "message": "not an active person"}]
    assert world.state.memberships[(team.id, BEA)].role is TeamRole.MEMBER
    assert seen == []


async def test_adding_a_viewer_or_promoting_one_moves_no_work() -> None:
    world, team = _world()
    seen = _lowerings(world)
    admin = world.as_member(ANA, OrgRole.ADMIN, signed_in=FRESH)

    await world.team_service.put_member(admin, team.id, CARL, TeamRole.VIEWER)
    await world.team_service.put_member(admin, team.id, CARL, TeamRole.MEMBER)

    assert seen == []
    assert _entries(world, "team.member_added") == [{"member": str(CARL), "role": "viewer"}]
    assert _entries(world, "team.role_changed") == [{"member": str(CARL), "role": "member"}]


async def test_the_last_lead_does_not_become_a_viewer() -> None:
    world, team = _world()
    admin = world.as_member(BEA, OrgRole.ADMIN, signed_in=FRESH)

    with pytest.raises(LastLead):
        await world.team_service.put_member(admin, team.id, ANA, TeamRole.VIEWER, reason=REASON)


# -- who holds a role in the team's projects ---------------------------------------------------------------------------


def _access_changes(world: Directory) -> list[ProjectAccessChanged]:
    seen: list[ProjectAccessChanged] = []

    async def capture(fact: ProjectAccessChanged) -> None:
        seen.append(fact)

    world.facts.subscribe(ProjectAccessChanged, capture)
    return seen


async def test_a_lead_a_restore_makes_a_member_again_has_each_of_the_teams_projects_check_its_roles() -> None:
    """A lowering a restore lost, applied again (``baton-server revocations reapply``), changes who holds a role in
    each of the team's projects as a lead's change in the console does: the step approval requests there follow
    (R37.13)."""
    world, team = _world()
    study, survey = uuid.uuid4(), uuid.uuid4()
    world.projects.owned[team.id] = [
        TeamProject(study, "acme/market-study", False),
        TeamProject(survey, "acme/survey", False),
    ]
    world.state.memberships[(team.id, BEA)] = TeamMembership(team.id, BEA, TeamRole.LEAD, START)
    seen = _access_changes(world)

    done = await world.team_service.lower_member_after_restore(ORG, team.id, BEA, TeamRole.MEMBER, None)

    assert done is AccessRestored.APPLIED
    assert world.state.memberships[(team.id, BEA)].role is TeamRole.MEMBER
    assert seen == [ProjectAccessChanged(ORG, study), ProjectAccessChanged(ORG, survey)]


async def test_a_teams_working_members_leave_out_its_viewers() -> None:
    world, team = _world()
    world.state.memberships[(team.id, CARL)] = TeamMembership(team.id, CARL, TeamRole.VIEWER, START)

    directory = OrganizationService(
        Organizations(world.state),
        Members(world.state),
        world.teams,
        cast("InvitationRepository", None),  # not read here
        cast("AgentRepository", None),  # not read here
        world.journal,
        world.clock,
    )

    everyone = await directory.team_members(ORG, team.id)
    working = await directory.team_members(ORG, team.id, working=True)

    assert set(everyone) == {ANA, BEA, CARL}
    assert set(working) == {ANA, BEA}


async def test_team_roles_name_each_members_role_and_leave_out_unknown_teams() -> None:
    world, team = _world()
    world.state.memberships[(team.id, CARL)] = TeamMembership(team.id, CARL, TeamRole.VIEWER, START)
    directory = OrganizationService(
        Organizations(world.state),
        Members(world.state),
        world.teams,
        cast("InvitationRepository", None),  # not read here
        cast("AgentRepository", None),  # not read here
        world.journal,
        world.clock,
    )

    roles = await directory.team_roles(ORG, [team.id, uuid.uuid4()])

    assert roles == {team.id: {ANA: TeamRole.LEAD, BEA: TeamRole.MEMBER, CARL: TeamRole.VIEWER}}


async def test_people_roles_name_each_active_persons_organization_role_only() -> None:
    world, _ = _world()
    gone, placeholder, auditor = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    world.state.members[gone] = Member(
        ORG, gone, MemberKind.PERSON, MemberStatus.DEACTIVATED, OrgRole.MEMBER, "Gil", START
    )
    world.state.members[placeholder] = Member(
        ORG, placeholder, MemberKind.PLACEHOLDER, MemberStatus.ACTIVE, OrgRole.MEMBER, "unmapped: ana@old-mac", START
    )
    world.state.members[auditor] = Member(
        ORG, auditor, MemberKind.PERSON, MemberStatus.ACTIVE, OrgRole.AUDITOR, "Ida", START
    )
    directory = OrganizationService(
        Organizations(world.state),
        Members(world.state),
        world.teams,
        cast("InvitationRepository", None),  # not read here
        cast("AgentRepository", None),  # not read here
        world.journal,
        world.clock,
    )

    roles = await directory.people_roles(ORG)

    assert {member: roles[member] for member in (CARL, auditor)} == {CARL: OrgRole.MEMBER, auditor: OrgRole.AUDITOR}
    assert (gone in roles, placeholder in roles) == (False, False)
