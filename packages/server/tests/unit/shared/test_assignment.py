"""The one rule for who does what (ADR 0044 decisions 4, 5 and 7; R54.1 to R54.8, R46.7, R28.12).

Every path that changes a responsible, an accountable, the consulted or the informed calls ``decide``; these tests
cover the rights, the reasons, work in progress, the shape and eligibility checks, the payloads and the take limits.
"""

import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.assignment import (
    Actor,
    Candidate,
    Change,
    Channel,
    Holder,
    How,
    Unit,
    UnitKind,
    Via,
    WorkLimits,
    channel_of,
    decide,
    may_work_on,
    require_take_limits,
)
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import DomainError
from baton_server.shared.kernel.principal import Principal, PrincipalKind, Scope, Surface

ORG = uuid.UUID("01930000-0000-7000-8000-000000000001")
ANA = uuid.UUID("01930000-0000-7000-8000-0000000000a1")
BEN = uuid.UUID("01930000-0000-7000-8000-0000000000b1")
CARLA = uuid.UUID("01930000-0000-7000-8000-0000000000c1")
ANA_AGENT = uuid.UUID("01930000-0000-7000-8000-0000000000a2")
ANA_OTHER_AGENT = uuid.UUID("01930000-0000-7000-8000-0000000000a3")
BEN_AGENT = uuid.UUID("01930000-0000-7000-8000-0000000000b2")
RESEARCH = uuid.UUID("01930000-0000-7000-8000-0000000000d1")
ANA_SESSION = uuid.UUID("01930000-0000-7000-8000-0000000000e1")
OTHER_SESSION = uuid.UUID("01930000-0000-7000-8000-0000000000e2")
LANE = uuid.UUID("01930000-0000-7000-8000-0000000000f1")
REASON = "Ben is out this week; Carla takes the survey."
HOW = How(console_path="/items/T-ihu5cyodam75", command="baton work assign T-ihu5cyodam75 --to <who>")


def person(member: uuid.UUID, **facts: object) -> Candidate:
    return Candidate(Holder.person(member), **facts)  # type: ignore[arg-type]


def agent(agent_id: uuid.UUID, of: uuid.UUID, **facts: object) -> Candidate:
    return Candidate(Holder.agent(agent_id, person=of), **facts)  # type: ignore[arg-type]


def as_person(member: uuid.UUID, **rights: object) -> Actor:
    return Actor(member_id=member, channel=Channel.PERSON, **rights)  # type: ignore[arg-type]


def as_agent(member: uuid.UUID, agent_id: uuid.UUID, **rights: object) -> Actor:
    return Actor(member_id=member, agent_id=agent_id, channel=Channel.AGENT, **rights)  # type: ignore[arg-type]


def item(responsible: Holder | None = None, **facts: object) -> Unit:
    return Unit(UnitKind.ITEM, responsible=responsible, how=HOW, **facts)  # type: ignore[arg-type]


def step(responsible: Holder | None = None, **facts: object) -> Unit:
    facts.setdefault("accountable", CARLA)
    return Unit(UnitKind.STEP, responsible=responsible, how=HOW, **facts)  # type: ignore[arg-type]


def refused(slug: ProblemType, call: object) -> DomainError:
    with pytest.raises(DomainError) as caught:
        call()  # type: ignore[operator]
    assert caught.value.slug is slug, caught.value.detail
    return caught.value


# Rights of people (R54.4)


def test_a_maintainer_replaces_a_responsible_with_a_reason() -> None:
    result = decide(
        as_person(ANA, maintainer=True), item(Holder.person(BEN)), Change(responsible=person(CARLA), reason=REASON)
    )
    assert result.responsible == Holder.person(CARLA)
    assert result.previous_responsible == Holder.person(BEN)
    assert result.responsible_changed


@pytest.mark.parametrize(
    ("actor", "unit"),
    [
        (as_person(ANA), item(Holder.person(BEN), plan_owner=ANA)),
        (as_person(ANA), item(Holder.person(BEN), accountable=ANA)),
        (as_person(ANA, org_admin=True), item(Holder.person(BEN))),
        (as_person(ANA), step(Holder.person(BEN), run_owner=ANA)),
    ],
    ids=["plan owner", "accountable", "admin", "run owner"],
)
def test_the_people_who_answer_for_work_change_any_role(actor: Actor, unit: Unit) -> None:
    result = decide(actor, unit, Change(responsible=person(CARLA), consulted_add=(person(BEN),), reason=REASON))
    assert result.responsible == Holder.person(CARLA)
    assert result.consulted == frozenset({Holder.person(BEN)})


def test_a_member_with_no_role_on_the_work_is_refused_naming_who_may() -> None:
    error = refused(
        ProblemType.FORBIDDEN,
        lambda: decide(as_person(CARLA), item(Holder.person(BEN)), Change(responsible=person(CARLA), reason=REASON)),
    )
    assert "maintainer" in error.detail


def test_a_run_owner_has_no_say_over_an_item() -> None:
    refused(
        ProblemType.FORBIDDEN,
        lambda: decide(
            as_person(ANA), item(Holder.person(BEN), run_owner=ANA), Change(responsible=person(CARLA), reason=REASON)
        ),
    )


def test_replacing_a_responsible_needs_a_reason_of_ten_characters() -> None:
    refused(
        ProblemType.REASON_REQUIRED,
        lambda: decide(
            as_person(ANA, maintainer=True),
            item(Holder.person(BEN)),
            Change(responsible=person(CARLA), reason="  short   "),
        ),
    )


def test_replacing_an_accountable_needs_a_reason() -> None:
    refused(
        ProblemType.REASON_REQUIRED,
        lambda: decide(as_person(ANA, maintainer=True), item(accountable=BEN), Change(accountable=person(CARLA))),
    )


def test_setting_a_responsible_and_consulting_need_no_reason() -> None:
    result = decide(
        as_person(ANA, maintainer=True),
        item(None),
        Change(responsible=person(BEN), accountable=person(CARLA), informed_add=(person(BEN),)),
    )
    assert (result.responsible, result.accountable) == (Holder.person(BEN), CARLA)
    assert result.reason is None


def test_the_responsible_moves_their_work_to_their_agent_or_their_team_without_a_reason() -> None:
    unit = item(Holder.person(ANA))
    actor = as_person(ANA, team_ids=frozenset({RESEARCH}))
    to_agent = decide(actor, unit, Change(responsible=agent(ANA_AGENT, of=ANA)))
    to_team = decide(actor, unit, Change(responsible=Candidate(Holder.team(RESEARCH))))
    assert to_agent.responsible == Holder.agent(ANA_AGENT, person=ANA)
    assert to_team.responsible == Holder.team(RESEARCH)


def test_the_responsible_hands_work_to_a_teammate_only_with_a_reason() -> None:
    unit = item(Holder.person(ANA))
    refused(
        ProblemType.REASON_REQUIRED,
        lambda: decide(as_person(ANA), unit, Change(responsible=person(BEN, teammate=True))),
    )
    result = decide(as_person(ANA), unit, Change(responsible=person(BEN, teammate=True), reason=REASON))
    assert result.responsible == Holder.person(BEN)


def test_the_responsible_cannot_hand_work_to_someone_outside_their_teams() -> None:
    refused(
        ProblemType.FORBIDDEN,
        lambda: decide(as_person(ANA), item(Holder.person(ANA)), Change(responsible=person(BEN), reason=REASON)),
    )


def test_the_responsible_cannot_hand_work_to_a_team_they_are_not_in() -> None:
    refused(
        ProblemType.FORBIDDEN,
        lambda: decide(
            as_person(ANA),
            item(Holder.person(ANA)),
            Change(responsible=Candidate(Holder.team(RESEARCH)), reason=REASON),
        ),
    )


def test_the_responsible_cannot_change_the_accountable_of_their_work() -> None:
    refused(
        ProblemType.FORBIDDEN,
        lambda: decide(
            as_person(ANA), item(Holder.person(ANA), accountable=BEN), Change(accountable=person(ANA), reason=REASON)
        ),
    )


def test_handing_back_needs_a_reason_and_releases_the_responsibles_own_lock() -> None:
    unit = item(Holder.person(ANA), lock_holder=ANA)
    refused(
        ProblemType.REASON_REQUIRED, lambda: decide(as_person(ANA), unit, Change(responsible=None, via=Via.HAND_BACK))
    )
    result = decide(as_person(ANA), unit, Change(responsible=None, reason=REASON, via=Via.HAND_BACK))
    assert result.responsible is None
    assert result.release_lock


def test_moving_work_to_ones_own_agent_keeps_ones_lock() -> None:
    result = decide(
        as_person(ANA), item(Holder.person(ANA), lock_holder=ANA), Change(responsible=agent(ANA_AGENT, of=ANA))
    )
    assert not result.release_lock


def test_anyone_who_sees_an_item_watches_it_but_only_for_themselves() -> None:
    watched = decide(as_person(CARLA), item(Holder.person(BEN)), Change(informed_add=(person(CARLA),), via=Via.WATCH))
    assert watched.informed == frozenset({Holder.person(CARLA)})
    refused(
        ProblemType.FORBIDDEN,
        lambda: decide(as_person(CARLA), item(Holder.person(BEN)), Change(informed_add=(person(ANA),), via=Via.WATCH)),
    )


def test_a_change_that_changes_nothing_answers_the_unit_as_it_is() -> None:
    result = decide(as_person(CARLA), item(Holder.person(BEN)), Change(responsible=person(BEN)))
    assert not result.changed


# Takes (R56.1)


def test_a_person_takes_unassigned_work_that_is_open_to_take() -> None:
    result = decide(as_person(CARLA), item(None, takeable=True), Change(responsible=person(CARLA), via=Via.TAKE))
    assert result.responsible == Holder.person(CARLA)
    assert result.reason is None


def test_work_not_open_to_take_needs_a_take_request() -> None:
    refused(
        ProblemType.FORBIDDEN,
        lambda: decide(as_person(CARLA), item(None), Change(responsible=person(CARLA), via=Via.TAKE)),
    )


def test_a_team_member_takes_the_teams_work_without_a_reason() -> None:
    result = decide(
        as_person(CARLA, team_ids=frozenset({RESEARCH})),
        item(Holder.team(RESEARCH)),
        Change(responsible=person(CARLA), via=Via.TEAM_TAKE),
    )
    assert result.previous_responsible == Holder.team(RESEARCH)
    assert result.responsible == Holder.person(CARLA)


def test_someone_outside_the_team_cannot_take_its_work() -> None:
    refused(
        ProblemType.FORBIDDEN,
        lambda: decide(
            as_person(CARLA), item(Holder.team(RESEARCH)), Change(responsible=person(CARLA), via=Via.TEAM_TAKE)
        ),
    )


# What an agent does alone (R46.7, D151)


def test_an_agent_moves_work_between_its_person_and_that_persons_agents() -> None:
    actor = as_agent(ANA, ANA_AGENT)
    mine = decide(actor, item(Holder.person(ANA)), Change(responsible=agent(ANA_AGENT, of=ANA)))
    sibling = decide(
        actor, item(Holder.agent(ANA_OTHER_AGENT, person=ANA)), Change(responsible=person(ANA), reason=REASON)
    )
    assert mine.responsible == Holder.agent(ANA_AGENT, person=ANA)
    assert sibling.responsible == Holder.person(ANA)


def test_an_agent_reassigning_another_persons_work_needs_its_person() -> None:
    error = refused(
        ProblemType.PERSON_REQUIRED,
        lambda: decide(
            as_agent(ANA, ANA_AGENT, maintainer=True),
            item(Holder.person(BEN)),
            Change(responsible=person(ANA), reason=REASON),
        ),
    )
    assert error.extensions["how"] == {"console_path": HOW.console_path, "command": HOW.command}
    assert error.status == 403


def test_an_agent_giving_its_persons_work_to_someone_else_needs_its_person() -> None:
    refused(
        ProblemType.PERSON_REQUIRED,
        lambda: decide(
            as_agent(ANA, ANA_AGENT), item(Holder.person(ANA)), Change(responsible=person(BEN), reason=REASON)
        ),
    )


@pytest.mark.parametrize(
    "change",
    [
        Change(accountable=person(ANA)),
        Change(consulted_add=(person(CARLA),)),
        Change(informed_remove=(Holder.person(BEN),)),
    ],
    ids=["accountable", "consulted", "informed"],
)
def test_an_agent_changing_the_other_roles_needs_its_person(change: Change) -> None:
    refused(
        ProblemType.PERSON_REQUIRED,
        lambda: decide(
            as_agent(ANA, ANA_AGENT), item(Holder.person(ANA), informed=frozenset({Holder.person(BEN)})), change
        ),
    )


def test_an_agent_assigns_every_role_of_the_steps_of_a_run_its_own_session_owns() -> None:
    actor = as_agent(ANA, ANA_AGENT, session_id=ANA_SESSION)
    unit = step(None, run_session=ANA_SESSION)
    lane = Candidate(Holder.lane(LANE, agent=ANA_AGENT, person=ANA))
    result = decide(actor, unit, Change(responsible=lane, accountable=person(BEN), reason=REASON))
    assert result.responsible == Holder.lane(LANE, agent=ANA_AGENT, person=ANA)
    assert result.accountable == BEN


def test_an_agent_replacing_a_step_of_its_own_run_still_gives_a_reason() -> None:
    actor = as_agent(ANA, ANA_AGENT, session_id=ANA_SESSION)
    refused(
        ProblemType.REASON_REQUIRED,
        lambda: decide(actor, step(Holder.person(BEN), run_session=ANA_SESSION), Change(responsible=person(CARLA))),
    )


def test_an_agent_has_no_say_over_a_run_another_session_owns() -> None:
    refused(
        ProblemType.PERSON_REQUIRED,
        lambda: decide(
            as_agent(ANA, ANA_AGENT, session_id=ANA_SESSION),
            step(Holder.person(BEN), run_session=OTHER_SESSION, run_owner=ANA),
            Change(responsible=person(CARLA), reason=REASON),
        ),
    )


def test_an_agent_takes_open_work_for_itself_or_its_person_and_nobody_else() -> None:
    actor = as_agent(ANA, ANA_AGENT)
    unit = item(None, takeable=True)
    for_itself = decide(actor, unit, Change(responsible=agent(ANA_AGENT, of=ANA), via=Via.TAKE))
    assert for_itself.responsible == Holder.agent(ANA_AGENT, person=ANA)
    refused(ProblemType.PERSON_REQUIRED, lambda: decide(actor, unit, Change(responsible=person(BEN), via=Via.TAKE)))
    refused(
        ProblemType.PERSON_REQUIRED,
        lambda: decide(actor, unit, Change(responsible=agent(ANA_OTHER_AGENT, of=ANA), via=Via.TAKE)),
    )


def test_an_agent_taking_another_persons_work_needs_its_person() -> None:
    refused(
        ProblemType.PERSON_REQUIRED,
        lambda: decide(
            as_agent(ANA, ANA_AGENT),
            item(Holder.person(BEN), takeable=True),
            Change(responsible=person(ANA), via=Via.TAKE),
        ),
    )


def test_an_agent_moves_unassigned_cards_into_its_persons_lane_but_not_another_persons() -> None:
    actor = as_agent(ANA, ANA_AGENT, team_ids=frozenset({RESEARCH}))
    moved = decide(actor, item(None), Change(responsible=person(ANA), via=Via.BOARD))
    to_team = decide(
        actor,
        item(Holder.person(ANA)),
        Change(responsible=Candidate(Holder.team(RESEARCH)), reason=REASON, via=Via.BOARD),
    )
    assert moved.responsible == Holder.person(ANA)
    assert to_team.responsible == Holder.team(RESEARCH)
    refused(
        ProblemType.PERSON_REQUIRED, lambda: decide(actor, item(None), Change(responsible=person(BEN), via=Via.BOARD))
    )


def test_a_host_confirmed_chat_tool_counts_as_the_person() -> None:
    actor = Actor(member_id=ANA, agent_id=ANA_AGENT, channel=Channel.CONFIRMED_CHAT, maintainer=True)
    result = decide(actor, item(Holder.person(BEN)), Change(responsible=person(CARLA), reason=REASON))
    assert result.responsible == Holder.person(CARLA)


@pytest.mark.parametrize(
    ("responsible", "expected"),
    [
        (None, True),
        (Holder.person(ANA), True),
        (Holder.agent(ANA_OTHER_AGENT, person=ANA), True),
        (Holder.team(RESEARCH), True),
        (Holder.person(BEN), False),
        (Holder.agent(BEN_AGENT, person=BEN), False),
    ],
    ids=["nobody", "its person", "its persons agent", "its persons team", "another person", "another persons agent"],
)
def test_an_agent_changes_the_state_of_only_its_own_set_of_work(responsible: Holder | None, expected: bool) -> None:
    assert may_work_on(as_agent(ANA, ANA_AGENT, team_ids=frozenset({RESEARCH})), responsible) is expected


def test_a_person_may_change_the_state_of_anyones_work_as_far_as_this_rule_goes() -> None:
    assert may_work_on(as_person(ANA), Holder.person(BEN))


# The channel of a call (R46.7, ADR 0043)


def principal(token_kind: str | None, *, console: bool = False) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.WORK}),
        trust=TrustLevel.CONSOLE if console else TrustLevel.MCP_CONNECTOR,
        surface=Surface.CONSOLE if console else Surface.CLAUDE_CONNECTORS,
        member_id=ANA,
        agent_id=None if console else ANA_AGENT,
        session_id=None if console else ANA_SESSION,
        token_kind=token_kind,
        console_session_id=uuid.uuid4() if console else None,
    )


@pytest.mark.parametrize(
    ("token_kind", "console", "expected"),
    [
        (None, True, Channel.PERSON),
        ("device", False, Channel.PERSON),
        ("admin", False, Channel.PERSON),
        ("session", False, Channel.AGENT),
        ("oauth", False, Channel.AGENT),
        ("connector", False, Channel.AGENT),
        ("delegated", False, Channel.AGENT),
        ("service", False, Channel.AGENT),
        (None, False, Channel.AGENT),
    ],
)
def test_tokens_an_agent_holds_act_as_the_agent(token_kind: str | None, console: bool, expected: Channel) -> None:
    assert channel_of(principal(token_kind, console=console)) is expected


def test_a_device_credential_at_mcp_acts_as_the_agent_never_the_person() -> None:
    device = principal("device")
    at_mcp = Principal(
        org_id=device.org_id,
        kind=device.kind,
        scopes=device.scopes,
        trust=TrustLevel.MCP_DEVICE,
        surface=device.surface,
        member_id=device.member_id,
        agent_id=device.agent_id,
        session_id=device.session_id,
        token_kind="device",  # noqa: S106 - a token kind, not a secret
    )
    assert (channel_of(device), channel_of(at_mcp)) == (Channel.PERSON, Channel.AGENT)


def test_a_confirmed_tool_counts_as_the_person_only_from_their_own_chat() -> None:
    assert channel_of(principal("oauth"), confirmed_tool=True, session_is_own_chat=True) is Channel.CONFIRMED_CHAT
    refused(
        ProblemType.SESSION_NOT_ELIGIBLE,
        lambda: channel_of(principal("session"), confirmed_tool=True, session_is_own_chat=False),
    )


def _held_by(token_kind: str, surface: Surface, trust: TrustLevel) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.WORK}),
        trust=trust,
        surface=surface,
        member_id=ANA,
        agent_id=ANA_AGENT,
        session_id=ANA_SESSION,
        token_kind=token_kind,
    )


@pytest.mark.parametrize(
    "agent_held",
    [
        _held_by("device", Surface.LOCAL, TrustLevel.MCP_DEVICE),
        _held_by("session", Surface.LOCAL, TrustLevel.MCP_DEVICE),
        _held_by("connector", Surface.CLAUDE_CONNECTORS, TrustLevel.MCP_CONNECTOR),
        _held_by("oauth", Surface.LOCAL, TrustLevel.MCP_CONNECTOR),
        _held_by("oauth", Surface.CHATGPT_APP, TrustLevel.MCP_DEVICE),
    ],
    ids=["device-at-mcp", "session-at-mcp", "header-connector-token", "oauth-off-chat", "oauth-device-trust"],
)
def test_a_confirmed_tool_never_makes_a_token_an_agent_holds_the_person(agent_held: Principal) -> None:
    """C-BE-36: whatever a caller passes, only the chat connector's OAuth grant from the person's own chat counts as
    the person."""
    refused(
        ProblemType.SESSION_NOT_ELIGIBLE,
        lambda: channel_of(agent_held, confirmed_tool=True, session_is_own_chat=True),
    )


def test_a_confirmed_tool_counts_through_the_chatgpt_apps_grant_too() -> None:
    chatgpt = _held_by("oauth", Surface.CHATGPT_APP, TrustLevel.MCP_CONNECTOR)
    assert channel_of(chatgpt, confirmed_tool=True, session_is_own_chat=True) is Channel.CONFIRMED_CHAT


def test_an_agents_actor_names_both_the_agent_and_its_person() -> None:
    actor = Actor.of(principal("session"), maintainer=True, team_ids=frozenset({RESEARCH}))
    assert (actor.member_id, actor.agent_id, actor.session_id, actor.channel) == (
        ANA,
        ANA_AGENT,
        ANA_SESSION,
        Channel.AGENT,
    )
    assert actor.maintainer
    assert actor.team_ids == frozenset({RESEARCH})


# Work in progress (R54.7)


def test_an_item_under_another_members_lock_answers_work_in_progress_naming_the_holder() -> None:
    holder = {"member": {"id": "mbr_x", "display_name": "Ben Ortiz", "former": False}, "your_other_session": False}
    error = refused(
        ProblemType.WORK_IN_PROGRESS,
        lambda: decide(
            as_person(ANA, maintainer=True),
            item(Holder.person(BEN), lock_holder=BEN, lock_holder_ref=holder),
            Change(responsible=person(CARLA), reason=REASON),
        ),
    )
    assert error.extensions["holder"] == holder
    assert error.status == 409


def test_a_maintainer_delegating_a_locked_item_releases_the_lock() -> None:
    """AC-296 (in part: the step half, Ben told): Delegating a locked item releases the lock."""
    result = decide(
        as_person(ANA, maintainer=True),
        item(Holder.person(BEN), lock_holder=BEN),
        Change(responsible=person(CARLA), reason=REASON, via=Via.DELEGATE),
    )
    assert result.responsible == Holder.person(CARLA)
    assert result.release_lock


def test_the_roles_around_a_locked_item_change_without_touching_the_lock() -> None:
    result = decide(
        as_person(ANA, maintainer=True),
        item(Holder.person(BEN), lock_holder=BEN),
        Change(consulted_add=(person(CARLA),)),
    )
    assert result.consulted == frozenset({Holder.person(CARLA)})
    assert not result.release_lock


def test_a_step_a_live_session_runs_answers_work_in_progress_naming_the_session() -> None:
    session = {"id": "ses_x", "host_kind": "claude_code"}
    error = refused(
        ProblemType.WORK_IN_PROGRESS,
        lambda: decide(
            as_person(ANA, org_admin=True),
            step(Holder.person(BEN), running_session=OTHER_SESSION, running_session_ref=session),
            Change(responsible=person(CARLA), reason=REASON),
        ),
    )
    assert error.extensions["session"] == session


# Shape and eligibility (R54.1, R54.2, R46.2)


def test_a_steps_accountable_is_never_nobody() -> None:
    refused(
        ProblemType.VALIDATION,
        lambda: decide(as_person(ANA, org_admin=True), step(None), Change(accountable=None, reason=REASON)),
    )


def test_an_items_accountable_may_be_removed_with_a_reason() -> None:
    result = decide(
        as_person(ANA, org_admin=True), item(None, accountable=BEN), Change(accountable=None, reason=REASON)
    )
    assert result.accountable is None
    assert result.previous_accountable == BEN


@pytest.mark.parametrize("holder", [Holder.team(RESEARCH), Holder.agent(ANA_AGENT, person=ANA)], ids=["team", "agent"])
def test_the_accountable_is_one_person(holder: Holder) -> None:
    """AC-292 (in part: Ben accepted and told): The accountable is one person."""
    error = refused(
        ProblemType.VALIDATION,
        lambda: decide(as_person(ANA, org_admin=True), item(None), Change(accountable=Candidate(holder))),
    )
    assert error.detail == "The accountable is one person."


@pytest.mark.parametrize(
    ("change", "pointer"),
    [
        (Change(responsible=agent(ANA_AGENT, ANA, direct=True)), "/responsible/agent"),
        (Change(consulted_add=(person(BEN), agent(ANA_AGENT, ANA, direct=True))), "/consulted_add/1/agent"),
        (Change(informed_add=(agent(ANA_AGENT, ANA, direct=True),)), "/informed_add/0/agent"),
    ],
    ids=["responsible", "consulted", "informed"],
)
def test_a_persons_direct_record_holds_no_role_and_the_refusal_names_its_agent_field(
    change: Change, pointer: str
) -> None:
    """Her console sign-in's or her CLI's direct record is the person herself, not an agent: an admin who may change
    every role still names the member."""
    error = refused(ProblemType.VALIDATION, lambda: decide(as_person(CARLA, org_admin=True), item(None), change))
    assert error.detail == "That is the person, not an agent: name the member."
    assert error.extensions["errors"] == [{"pointer": pointer, "message": "the person, not an agent"}]


def test_a_direct_session_that_takes_work_for_its_record_is_refused_and_takes_it_for_the_person() -> None:
    actor = as_agent(ANA, ANA_AGENT)
    unit = item(None, takeable=True)
    error = refused(
        ProblemType.VALIDATION,
        lambda: decide(actor, unit, Change(responsible=agent(ANA_AGENT, ANA, direct=True), via=Via.TAKE)),
    )
    assert error.detail == "That is the person, not an agent: name the member."
    assert decide(actor, unit, Change(responsible=person(ANA), via=Via.TAKE)).responsible == Holder.person(ANA)


def test_a_lane_is_responsible_only_for_a_step() -> None:
    lane = Candidate(Holder.lane(LANE, agent=ANA_AGENT, person=ANA))
    refused(
        ProblemType.VALIDATION, lambda: decide(as_person(ANA, org_admin=True), item(None), Change(responsible=lane))
    )


def test_lanes_are_never_consulted_or_informed() -> None:
    lane = Candidate(Holder.lane(LANE, agent=ANA_AGENT, person=ANA))
    refused(
        ProblemType.VALIDATION, lambda: decide(as_person(ANA, org_admin=True), step(None), Change(informed_add=(lane,)))
    )


def test_at_most_twenty_consulted_after_the_change() -> None:
    present = frozenset(Holder.person(uuid.UUID(int=n + 1)) for n in range(20))
    unit = item(None, consulted=present)
    refused(
        ProblemType.VALIDATION,
        lambda: decide(as_person(ANA, org_admin=True), unit, Change(consulted_add=(person(BEN),))),
    )
    swapped = decide(
        as_person(ANA, org_admin=True),
        unit,
        Change(consulted_add=(person(BEN),), consulted_remove=(Holder.person(uuid.UUID(int=1)),)),
    )
    assert len(swapped.consulted) == 20


def test_at_most_fifty_informed_after_the_change() -> None:
    present = frozenset(Holder.person(uuid.UUID(int=n + 1)) for n in range(50))
    refused(
        ProblemType.VALIDATION,
        lambda: decide(
            as_person(ANA, org_admin=True), item(None, informed=present), Change(informed_add=(person(BEN),))
        ),
    )


def test_an_agent_whose_person_may_not_work_in_the_project_is_refused_naming_the_person() -> None:
    ben = {"id": "mbr_ben", "display_name": "Ben Ortiz", "former": False}
    error = refused(
        ProblemType.VALIDATION,
        lambda: decide(
            as_person(ANA, org_admin=True),
            item(None),
            Change(responsible=agent(BEN_AGENT, of=BEN, may_work=False, person_ref=ben)),
        ),
    )
    assert error.extensions["person"] == ben


def test_a_person_who_may_not_work_in_the_project_is_refused() -> None:
    refused(
        ProblemType.VALIDATION,
        lambda: decide(as_person(ANA, org_admin=True), item(None), Change(responsible=person(BEN, may_work=False))),
    )


def test_a_viewer_is_never_named_accountable() -> None:
    """A viewer of the project may not work in it (ADR 0048), so the caller reads them with ``may_work`` false and the
    rule refuses them as accountable as it does as responsible."""
    error = refused(
        ProblemType.VALIDATION,
        lambda: decide(as_person(ANA, org_admin=True), item(None), Change(accountable=person(BEN, may_work=False))),
    )
    assert error.extensions["errors"] == [{"pointer": "/accountable", "message": "may not work here"}]


def test_an_agent_without_the_units_capability_is_refused_but_a_person_is_not() -> None:
    """AC-217: An agent without the capability cannot be assigned."""
    unit = item(None, capability="research")
    error = refused(
        ProblemType.CAPABILITY_MISSING,
        lambda: decide(
            as_person(ANA, org_admin=True),
            unit,
            Change(responsible=agent(BEN_AGENT, of=BEN, capabilities=frozenset({"code"}))),
        ),
    )
    assert error.extensions["capability"] == "research"
    with_it = decide(
        as_person(ANA, org_admin=True),
        unit,
        Change(responsible=agent(BEN_AGENT, of=BEN, capabilities=frozenset({"research"}))),
    )
    assert with_it.responsible == Holder.agent(BEN_AGENT, person=BEN)
    assert decide(as_person(ANA, org_admin=True), unit, Change(responsible=person(BEN))).responsible == Holder.person(
        BEN
    )


def test_over_capacity_is_a_warning_with_the_count_after_the_change() -> None:
    ben = {"id": "mbr_ben", "display_name": "Ben Ortiz", "former": False}
    result = decide(
        as_person(ANA, org_admin=True),
        item(None),
        Change(responsible=person(BEN, person_ref=ben, open_units=5, capacity=5)),
    )
    assert [warning.body() for warning in result.warnings] == [
        {"code": "over_capacity", "text": "Ben Ortiz has 6 of 5."}
    ]
    assert result.assigned_payload(version=2)["over_capacity"] == {"open": 6, "capacity": 5}


def test_within_capacity_there_is_no_warning() -> None:
    result = decide(
        as_person(ANA, org_admin=True), item(None), Change(responsible=person(BEN, open_units=4, capacity=5))
    )
    assert result.warnings == ()


# Journal payloads (events.md: item.assigned, step.assigned, item.roles_changed, step.roles_changed)


def test_an_agent_responsible_is_journaled_with_its_person() -> None:
    result = decide(
        as_person(ANA, org_admin=True),
        item(Holder.team(RESEARCH)),
        Change(responsible=agent(BEN_AGENT, of=BEN), reason=REASON, via=Via.ASSIGN),
    )
    payload = result.assigned_payload(version=3)
    assert payload["version"] == 3
    assert (payload["to_member"], payload["to_agent"], payload["to_team"]) == (str(BEN), str(BEN_AGENT), None)
    assert (payload["from_team"], payload["from_member"]) == (str(RESEARCH), None)
    assert payload["via"] == "assign"


def test_a_step_assignment_names_the_lane_and_no_version() -> None:
    actor = as_agent(ANA, ANA_AGENT, session_id=ANA_SESSION)
    result = decide(
        actor,
        step(None, run_session=ANA_SESSION),
        Change(responsible=Candidate(Holder.lane(LANE, agent=ANA_AGENT, person=ANA)), via=Via.CREW),
    )
    payload = result.assigned_payload(version=None, distribution=uuid.UUID(int=9))
    assert "version" not in payload
    assert (payload["to_lane"], payload["to_agent"], payload["to_member"]) == (str(LANE), str(ANA_AGENT), str(ANA))
    assert (payload["via"], payload["distribution"]) == ("crew", str(uuid.UUID(int=9)))


def test_the_roles_payload_lists_what_was_added_and_removed_in_a_stable_order() -> None:
    result = decide(
        as_person(ANA, org_admin=True),
        item(None, accountable=BEN, consulted=frozenset({Holder.person(CARLA)})),
        Change(
            accountable=person(CARLA),
            consulted_add=(Candidate(Holder.team(RESEARCH)), person(BEN)),
            consulted_remove=(Holder.person(CARLA),),
            reason=REASON,
        ),
    )
    payload = result.roles_payload(version=4)
    assert payload is not None
    assert payload["accountable"] == {"from": str(BEN), "to": str(CARLA)}
    assert payload["consulted_added"] == sorted(
        [{"kind": "person", "id": str(BEN)}, {"kind": "team", "id": str(RESEARCH)}], key=lambda e: (e["kind"], e["id"])
    )
    assert payload["consulted_removed"] == [{"kind": "person", "id": str(CARLA)}]
    assert payload["version"] == 4


def test_no_roles_payload_when_only_the_responsible_changed() -> None:
    result = decide(as_person(ANA, org_admin=True), item(None), Change(responsible=person(BEN)))
    assert result.roles_payload(version=2) is None


def test_removing_someone_who_holds_no_role_changes_nothing() -> None:
    result = decide(as_person(ANA, org_admin=True), item(None), Change(informed_remove=(Holder.person(BEN),)))
    assert not result.changed
    assert result.responsible is None


# Abuse limits (R56.7, organization settings)


def test_the_work_limits_default_and_bounds_follow_the_contract() -> None:
    assert WorkLimits() == WorkLimits(take_requests_per_person=10, take_requests_per_agent=3, distribution_units=500)
    for bad in ({"take_requests_per_person": 0}, {"take_requests_per_agent": 51}, {"distribution_units": 9}):
        with pytest.raises(DomainError) as caught:
            WorkLimits(**bad)
        assert caught.value.slug is ProblemType.VALIDATION


def test_one_open_take_request_per_requester_and_unit() -> None:
    open_one = uuid.UUID(int=7)
    error = refused(
        ProblemType.RATE_LIMITED,
        lambda: require_take_limits(
            as_person(ANA), open_for_unit=[open_one], open_in_project=[open_one], limits=WorkLimits()
        ),
    )
    assert error.extensions["open_requests"] == [open_one]


def test_an_agent_has_fewer_open_take_requests_than_a_person() -> None:
    three = [uuid.UUID(int=n) for n in (3, 1, 2)]
    require_take_limits(as_person(ANA), open_for_unit=[], open_in_project=three, limits=WorkLimits())
    error = refused(
        ProblemType.RATE_LIMITED,
        lambda: require_take_limits(
            as_agent(ANA, ANA_AGENT), open_for_unit=[], open_in_project=three, limits=WorkLimits()
        ),
    )
    assert error.extensions["open_requests"] == sorted(three)
    assert error.status == 429


def test_the_organizations_limit_replaces_the_default() -> None:
    two = [uuid.UUID(int=1), uuid.UUID(int=2)]
    refused(
        ProblemType.RATE_LIMITED,
        lambda: require_take_limits(
            as_person(ANA), open_for_unit=[], open_in_project=two, limits=WorkLimits(take_requests_per_person=2)
        ),
    )


# An accepted handoff (R54.7): work in progress changes hands by handing it over


def test_an_accepted_handoff_moves_locked_work_to_the_receiver_with_no_reason_and_keeps_the_lock() -> None:
    locked = item(Holder.person(BEN), lock_holder=BEN)
    result = decide(as_person(CARLA), locked, Change(responsible=person(CARLA), via=Via.HANDOFF))
    assert (result.responsible, result.previous_responsible, result.via) == (
        Holder.person(CARLA),
        Holder.person(BEN),
        Via.HANDOFF,
    )
    assert (result.reason, result.release_lock) == (None, False)


def test_an_accepted_handoff_moves_a_step_a_live_session_runs() -> None:
    running = step(Holder.person(BEN), running_session=OTHER_SESSION)
    result = decide(as_person(CARLA), running, Change(responsible=person(CARLA), via=Via.HANDOFF))
    assert result.responsible == Holder.person(CARLA)


def test_an_accepting_agent_takes_the_work_for_its_person() -> None:
    result = decide(
        as_agent(CARLA, BEN_AGENT), item(Holder.person(BEN)), Change(responsible=person(CARLA), via=Via.HANDOFF)
    )
    assert result.responsible == Holder.person(CARLA)


@pytest.mark.parametrize(
    "change",
    [
        Change(responsible=person(ANA), via=Via.HANDOFF),
        Change(responsible=person(CARLA), consulted_add=(person(ANA),), via=Via.HANDOFF),
        Change(responsible=None, via=Via.HANDOFF),
    ],
    ids=["to someone else", "with other roles", "to nobody"],
)
def test_a_handoff_gives_the_receiver_the_work_and_nothing_else(change: Change) -> None:
    refused(ProblemType.FORBIDDEN, lambda: decide(as_person(CARLA), item(Holder.person(BEN), lock_holder=BEN), change))


def test_a_handoff_receiver_who_may_not_work_in_the_project_is_refused() -> None:
    refused(
        ProblemType.VALIDATION,
        lambda: decide(
            as_person(CARLA),
            item(Holder.person(BEN)),
            Change(responsible=person(CARLA, may_work=False), via=Via.HANDOFF),
        ),
    )
