"""The handoff state machine (requirements, "State machines: Handoff"; R35.2, R35.3, R35.4, R35.8): each transition,
its journal entry with the verified fields, and the refusals with the events still allowed."""

import datetime as dt
import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.handoffs.domain.handoffs import (
    Evidence,
    Handoff,
    HandoffState,
    Receiver,
    ReceiverKind,
    SenderKind,
    validate_context,
    validate_reason,
    window_of,
)
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import Conflict, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import TextField

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-bbbbbbbbbbbb")
ANA = uuid.uuid5(uuid.NAMESPACE_URL, "member:ana")
BEN = uuid.uuid5(uuid.NAMESPACE_URL, "member:ben")
ANA_SESSION = uuid.uuid5(uuid.NAMESPACE_URL, "session:ana")
BEN_SESSION = uuid.uuid5(uuid.NAMESPACE_URL, "session:ben")
TEAM = uuid.uuid5(uuid.NAMESPACE_URL, "team:payments")
START = dt.datetime(2026, 12, 21, 18, 0, tzinfo=dt.UTC)
CLAIM_B = uuid.UUID(int=2)
CLAIM_A = uuid.UUID(int=1)
ITEM = uuid.UUID(int=7)
RUN = uuid.UUID(int=9)


def text(field: str, body: str) -> TextField:
    return TextField(field, body, ANA, text_id=uuid.uuid5(uuid.NAMESPACE_URL, f"text:{field}"), commitment=b"c")


def proposed(
    receiver: Receiver | None = None, *, window: dt.timedelta = dt.timedelta(hours=16)
) -> tuple[Handoff, dict[str, object]]:
    handoff, entry = Handoff.propose(
        id=uuid.UUID(int=100),
        org_id=ORG,
        project_id=PROJECT,
        sender_kind=SenderKind.SESSION,
        sender=Attribution(ORG, TrustLevel.DEVICE_HOOK, member_id=ANA, session_id=ANA_SESSION),
        receiver=receiver or Receiver(ReceiverKind.MEMBER, member_id=BEN),
        context={"next_steps": text("next_steps", "finish the refund tests")},
        evidence=(Evidence("pull_request", "https://example.test/pr/12"),),
        claim_ids=(CLAIM_B, CLAIM_A),
        item_ids=(ITEM,),
        run_ids=(RUN,),
        now=START,
        window=window,
    )
    assert entry.type == "handoff.proposed"
    return handoff, dict(entry.payload)


def test_a_proposal_is_pending_until_its_window_ends_and_journals_what_it_carries_with_its_context_as_texts() -> None:
    handoff, payload = proposed()
    assert handoff.state is HandoffState.PROPOSED
    assert handoff.expires_at == START + dt.timedelta(hours=16)
    assert handoff.next_reminder_at == START + dt.timedelta(hours=4)
    assert payload["receiver_kind"] == "member"
    assert payload["receiver"] == BEN
    assert payload["claims"] == [CLAIM_A, CLAIM_B], "ids are sorted, so the entry does not depend on the request order"
    assert (payload["items"], payload["runs"], payload["expires_at"]) == ([ITEM], [RUN], handoff.expires_at)
    assert payload["after"] == {
        "state": "proposed",
        "sender_session": ANA_SESSION,
        "receiver_member": BEN,
        "receiver_team": None,
        "accepting_session": None,
        "claims": [CLAIM_A, CLAIM_B],
        "items": [ITEM],
        "claims_parked_until": None,
        "version": 1,
    }
    assert "next_steps" in handoff.context


def test_the_context_travels_as_texts_never_in_the_payload() -> None:
    handoff, entry = Handoff.propose(
        id=uuid.UUID(int=101),
        org_id=ORG,
        project_id=PROJECT,
        sender_kind=SenderKind.MEMBER,
        sender=Attribution(ORG, TrustLevel.CONSOLE, member_id=ANA),
        receiver=Receiver(ReceiverKind.MEMBER, member_id=BEN),
        context={"gotchas": text("gotchas", "the staging key rotates at noon")},
        evidence=(),
        claim_ids=(),
        item_ids=(),
        run_ids=(),
        now=START,
        window=dt.timedelta(hours=1),
    )
    assert [field.field for field in entry.texts] == ["gotchas"]
    assert "the staging key" not in repr(entry.payload)
    assert handoff.context == {"gotchas": text("gotchas", "").text_id}
    assert handoff.next_reminder_at is None, "a reminder after the window ends would never be sent"


def test_a_receiver_names_who_it_is_and_refuses_a_kind_without_its_id() -> None:
    assert Receiver(ReceiverKind.TEAM, team_id=TEAM).ref_id == TEAM
    assert Receiver(ReceiverKind.SESSION, member_id=BEN, session_id=BEN_SESSION).ref_id == BEN_SESSION
    assert Receiver(ReceiverKind.NEXT_SESSION, member_id=ANA).ref_id == ANA
    with pytest.raises(ValidationFailed) as missing:
        Receiver(ReceiverKind.SESSION, member_id=BEN)
    assert missing.value.extensions["errors"][0]["pointer"] == "/receiver/session"
    with pytest.raises(ValidationFailed):
        Receiver(ReceiverKind.TEAM, member_id=BEN)


def test_acknowledging_marks_it_seen_once_and_a_second_look_writes_nothing() -> None:
    handoff, _ = proposed()
    entry = handoff.acknowledge(by_member_id=BEN, now=START + dt.timedelta(minutes=5))
    assert entry is not None
    assert (entry.type, entry.payload["by"]) == ("handoff.acknowledged", BEN)
    assert (handoff.state, handoff.acknowledged_at, handoff.version) == (
        HandoffState.ACKNOWLEDGED,
        START + dt.timedelta(minutes=5),
        2,
    )
    assert handoff.acknowledge(by_member_id=BEN, now=START + dt.timedelta(minutes=9)) is None
    assert (handoff.acknowledged_at, handoff.version) == (START + dt.timedelta(minutes=5), 2)


def test_accepting_records_the_receiving_session_and_the_parked_lapse_and_ends_the_reminders() -> None:
    handoff, _ = proposed()
    handoff.acknowledge(by_member_id=BEN, now=START)
    parked_until = START + dt.timedelta(hours=9)
    new_claim, parked_claim = uuid.UUID(int=31), uuid.UUID(int=32)
    entry = handoff.accept(
        by_member_id=BEN,
        now=START + dt.timedelta(hours=1),
        session_id=BEN_SESSION,
        new_claims=(new_claim,),
        parked_claims=(parked_claim,),
        parked_until=parked_until,
    )
    assert entry.type == "handoff.accepted"
    assert entry.payload["by"] == BEN
    assert entry.payload["session"] == BEN_SESSION
    assert (entry.payload["new_claims"], entry.payload["parked_claims"]) == ([new_claim], [parked_claim])
    assert entry.payload["parked_until"] == parked_until
    assert entry.payload["after"]["accepting_session"] == BEN_SESSION
    assert entry.payload["after"]["claims_parked_until"] == parked_until
    assert handoff.state is HandoffState.ACCEPTED
    assert (handoff.decided_at, handoff.decided_by_member_id) == (START + dt.timedelta(hours=1), BEN)
    assert handoff.next_reminder_at is None
    assert handoff.version == 3


def test_a_second_accept_answers_already_accepted_naming_who_took_it() -> None:
    handoff, _ = proposed(Receiver(ReceiverKind.TEAM, team_id=TEAM))
    handoff.accept(by_member_id=BEN, now=START, session_id=None, new_claims=(), parked_claims=(), parked_until=None)
    with pytest.raises(Conflict) as again:
        handoff.accept(by_member_id=ANA, now=START, session_id=None, new_claims=(), parked_claims=(), parked_until=None)
    assert again.value.slug is ProblemType.ALREADY_ACCEPTED
    assert handoff.accepted_by(again.value) == BEN
    assert handoff.decided_by_member_id == BEN


@pytest.mark.parametrize(
    ("end", "state", "decided_by"),
    [
        ("decline", HandoffState.DECLINED, BEN),
        ("withdraw", HandoffState.WITHDRAWN, ANA),
        ("expire", HandoffState.EXPIRED, None),
    ],
)
def test_a_pending_handoff_ends_declined_withdrawn_or_expired_with_the_claims_it_returned_and_released(
    end: str, state: HandoffState, decided_by: uuid.UUID | None
) -> None:
    handoff, _ = proposed()
    at = START + dt.timedelta(hours=2)
    if end == "decline":
        reason = text("reason", "no time this week")
        entry = handoff.decline(by_member_id=BEN, reason=reason, now=at, returned=(CLAIM_B,), released=(CLAIM_A,))
        assert entry.texts == (reason,)
        assert handoff.decline_reason_text_id == reason.text_id
    elif end == "withdraw":
        entry = handoff.withdraw(by_member_id=ANA, now=at, returned=(CLAIM_B,), released=(CLAIM_A,))
    else:
        entry = handoff.expire(now=at, returned=(CLAIM_B,), released=(CLAIM_A,))
    assert entry.type == f"handoff.{state.value}"
    assert (entry.payload["returned_claims"], entry.payload["released_claims"]) == ([CLAIM_B], [CLAIM_A])
    assert entry.payload["after"]["state"] == state.value
    assert (handoff.state, handoff.decided_at, handoff.decided_by_member_id) == (state, at, decided_by)
    assert handoff.next_reminder_at is None
    with pytest.raises(TransitionNotAllowed) as refused:
        handoff.withdraw(by_member_id=ANA, now=at, returned=(), released=())
    assert refused.value.allowed == ()


def test_an_accepted_handoff_can_only_be_dismissed_and_a_terminal_one_lists_what_it_still_allows() -> None:
    handoff, _ = proposed()
    handoff.accept(by_member_id=BEN, now=START, session_id=None, new_claims=(), parked_claims=(), parked_until=None)
    with pytest.raises(TransitionNotAllowed) as refused:
        handoff.decline(
            by_member_id=BEN, reason=text("reason", "too late now, sorry"), now=START, returned=(), released=()
        )
    assert refused.value.allowed == ("dismiss",)
    with pytest.raises(TransitionNotAllowed):
        handoff.acknowledge(by_member_id=BEN, now=START)


def test_dismissing_takes_it_out_of_the_briefing_which_otherwise_shows_it_for_seven_days() -> None:
    """AC-505: An accepted handoff's context shows for 7 days or until dismissed."""
    handoff, _ = proposed()
    with pytest.raises(TransitionNotAllowed):
        handoff.dismiss(now=START)
    handoff.accept(by_member_id=BEN, now=START, session_id=None, new_claims=(), parked_claims=(), parked_until=None)
    assert handoff.in_briefing(START + dt.timedelta(days=7) - dt.timedelta(seconds=1))
    assert not handoff.in_briefing(START + dt.timedelta(days=7))
    version = handoff.version
    handoff.dismiss(now=START + dt.timedelta(hours=1))
    assert handoff.dismissed_at == START + dt.timedelta(hours=1)
    assert not handoff.in_briefing(START + dt.timedelta(hours=2))
    assert handoff.version == version, "a dismissal is the receiver's own view, not a change of the verified state"


def test_a_reminder_is_due_every_four_hours_while_pending_and_never_past_the_window() -> None:
    handoff, _ = proposed(window=dt.timedelta(hours=10))
    assert not handoff.remind(now=START + dt.timedelta(hours=3))
    assert handoff.remind(now=START + dt.timedelta(hours=4))
    assert handoff.next_reminder_at == START + dt.timedelta(hours=8)
    assert handoff.remind(now=START + dt.timedelta(hours=8, minutes=1))
    assert handoff.next_reminder_at is None, "the next one (hour 12) would fall after the window ends at hour 10"
    assert not handoff.remind(now=START + dt.timedelta(hours=9))


def test_who_receives_and_who_sent() -> None:
    team_handoff, _ = proposed(Receiver(ReceiverKind.TEAM, team_id=TEAM))
    assert team_handoff.is_receiver(ANA, team_ids={TEAM})
    assert not team_handoff.is_receiver(BEN, team_ids=set())
    agent = uuid.UUID(int=55)
    agent_handoff, _ = proposed(Receiver(ReceiverKind.AGENT, member_id=BEN, agent_id=agent))
    assert agent_handoff.is_receiver(BEN, team_ids=set())
    member_handoff, _ = proposed()
    assert member_handoff.is_sender(ANA)
    assert not member_handoff.is_sender(BEN)
    assert member_handoff.is_receiver(BEN, team_ids=set())


def test_the_context_together_is_at_most_twenty_thousand_characters() -> None:
    validate_context({"current_state": "a" * 10_000, "next_steps": "b" * 10_000})
    with pytest.raises(ValidationFailed) as too_long:
        validate_context({"current_state": "a" * 10_000, "next_steps": "b" * 10_001})
    assert too_long.value.extensions["errors"][0]["pointer"] == "/context"
    with pytest.raises(ValidationFailed):
        validate_context({"mood": "fine"})


def test_a_decline_reason_has_ten_characters_at_least() -> None:
    assert validate_reason("  no time this week  ") == "no time this week"
    with pytest.raises(ValidationFailed):
        validate_reason("too busy ")


def test_the_window_is_one_hour_to_seven_days_and_sixteen_hours_by_default() -> None:
    assert window_of(None) == dt.timedelta(hours=16)
    assert window_of(1) == dt.timedelta(hours=1)
    assert window_of(168) == dt.timedelta(days=7)
    for hours in (0, 169):
        with pytest.raises(ValidationFailed):
            window_of(hours)


def test_claims_a_revocation_released_leave_what_it_carries_and_stay_named_as_released() -> None:
    """ADR 0052 (D323, D356): each revocation takes its claims out of what the pending handoff carries, so an accept
    moves only the rest, and adds them to the claims it released, which its receiver's Inbox row counts; an accept
    that committed first leaves nothing to release."""
    handoff, _ = proposed()

    handoff.release_claims([CLAIM_B], reason="device_lost", device_id=ANA_SESSION)
    handoff.release_claims([CLAIM_A, uuid.UUID(int=3)], reason="token_revoked", token_id=BEN_SESSION)

    assert (handoff.claim_ids, handoff.released_claim_ids) == ((), (CLAIM_A, CLAIM_B))
    assert handoff.release_claims([CLAIM_A], reason="device_lost") is None
    assert handoff.released_claim_ids == (CLAIM_A, CLAIM_B)
