"""Requests (R37.2, R37.7), inbox items (R37.1, R37.5) and mention parsing (R37.4)."""

import datetime as dt
import uuid

import pytest

from baton_server.inbox.domain.inbox import InboxItem, InboxKind
from baton_server.inbox.domain.mentions import mention_handles
from baton_server.inbox.domain.requests import Addressee, Request, RequestKind, RequestState
from baton_server.shared.kernel.errors import Forbidden, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import TextField

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")
TEAM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000aa")
AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e170000001")
NOW = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC)


def words(value: str, author: uuid.UUID = ANA) -> TextField:
    return TextField("text", value, author, text_id=uuid.uuid4())


def request(kind: RequestKind = RequestKind.QUESTION, to: Addressee | None = None) -> Request:
    created, _ = Request.send(
        id=uuid.uuid4(),
        org_id=ORG,
        kind=kind,
        project_id=None,
        subject_ref="item:T-i1jk00abcdef",
        from_member_id=ANA,
        from_session_id=None,
        from_agent_id=None,
        to=to or Addressee(member_id=BEN),
        text=words("Can you review the export?"),
        due_at=NOW + dt.timedelta(hours=24),
        now=NOW,
    )
    return created


# Requests ----------------------------------------------------------------------------------------------------------


def test_a_request_names_exactly_one_addressee() -> None:
    with pytest.raises(ValidationFailed):
        Addressee(member_id=BEN, team_id=TEAM)
    with pytest.raises(ValidationFailed):
        Addressee()


def test_sending_records_the_kind_the_addressee_and_the_due_time() -> None:
    _, events = Request.send(
        id=uuid.uuid4(),
        org_id=ORG,
        kind=RequestKind.REVIEW,
        project_id=None,
        subject_ref=None,
        from_member_id=ANA,
        from_session_id=None,
        from_agent_id=None,
        to=Addressee(team_id=TEAM),
        text=words("Review please"),
        due_at=NOW + dt.timedelta(hours=4),
        now=NOW,
    )
    assert events[0].type == "request.sent"
    assert events[0].payload == {
        "kind": "review",
        "to_kind": "team",
        "to": str(TEAM),
        "subject_ref": None,
        "due_at": "2026-12-21T14:00:00.000000Z",
    }


def test_the_addressee_answers_and_the_request_closes() -> None:
    asked = request()
    events = asked.answer(words("Looks good", BEN), by_member_id=BEN, by_agent_id=None, in_team=False, now=NOW)
    assert (asked.state, asked.answered_by_member_id, events[0].payload) == (
        RequestState.ANSWERED,
        BEN,
        {"by": str(BEN)},
    )
    with pytest.raises(TransitionNotAllowed):
        asked.answer(words("again", BEN), by_member_id=BEN, by_agent_id=None, in_team=False, now=NOW)


def test_someone_else_cannot_answer() -> None:
    with pytest.raises(Forbidden):
        request().answer(words("me too"), by_member_id=ANA, by_agent_id=None, in_team=False, now=NOW)


def test_a_team_request_is_answered_by_any_member_of_the_team() -> None:
    asked = request(to=Addressee(team_id=TEAM))
    asked.answer(words("done", BEN), by_member_id=BEN, by_agent_id=None, in_team=True, now=NOW)
    assert asked.state is RequestState.ANSWERED


def test_an_agent_answers_a_question_for_its_member_but_never_an_approval() -> None:
    question = request()
    question.answer(words("yes", BEN), by_member_id=BEN, by_agent_id=AGENT, in_team=False, now=NOW)
    assert question.answered_by_agent_id == AGENT
    approval = request(RequestKind.APPROVAL)
    with pytest.raises(Forbidden):
        approval.answer(words("approved", BEN), by_member_id=BEN, by_agent_id=AGENT, in_team=False, now=NOW)


def test_only_the_sender_withdraws_and_a_decline_needs_a_reason() -> None:
    asked = request()
    with pytest.raises(Forbidden):
        asked.withdraw(by_member_id=BEN)
    with pytest.raises(ValidationFailed):
        asked.decline(None, by_member_id=BEN, by_agent_id=None, in_team=False, now=NOW)
    asked.decline(words("not mine", BEN), by_member_id=BEN, by_agent_id=None, in_team=False, now=NOW)
    assert asked.state is RequestState.DECLINED


def test_a_request_expires_only_after_its_due_time() -> None:
    asked = request()
    assert asked.expire(NOW + dt.timedelta(hours=23)) == []
    assert asked.expire(NOW + dt.timedelta(hours=24))[0].type == "request.expired"
    assert asked.state is RequestState.EXPIRED


# Inbox items -------------------------------------------------------------------------------------------------------


def test_inbox_items_offer_the_actions_of_their_kind() -> None:
    item = InboxItem.new(
        org_id=ORG,
        member_id=BEN,
        kind=InboxKind.TEAM_ASSIGNMENT,
        ref_type="item",
        ref_id="T-i1jk00abcdef",
        summary="T-i1jk00abcdef assigned to your team",
        project_id=None,
        group_key="item:x:team:y",
        now=NOW,
    )
    assert item.actions() == ["open", "take", "done"]
    request_item = InboxItem.new(
        org_id=ORG,
        member_id=BEN,
        kind=InboxKind.REQUEST,
        ref_type="request",
        ref_id="req_x",
        summary="question",
        project_id=None,
        now=NOW,
    )
    assert request_item.actions() == ["open", "answer", "decline", "done"]


def test_taking_a_team_assignment_marks_who_took_it() -> None:
    item = InboxItem.new(
        org_id=ORG,
        member_id=BEN,
        kind=InboxKind.TEAM_ASSIGNMENT,
        ref_type="item",
        ref_id="T-i1jk00abcdef",
        summary="s",
        project_id=None,
        group_key="g",
        now=NOW,
    )
    item.take(BEN, NOW)
    assert (item.taken_by_member_id, item.done_at) == (BEN, None)
    other = InboxItem.new(
        org_id=ORG,
        member_id=ANA,
        kind=InboxKind.TEAM_ASSIGNMENT,
        ref_type="item",
        ref_id="T-i1jk00abcdef",
        summary="s",
        project_id=None,
        group_key="g",
        now=NOW,
    )
    other.taken_elsewhere(BEN, NOW)
    assert (other.taken_by_member_id, other.done_at) == (BEN, NOW)


def test_only_a_team_assignment_can_be_taken() -> None:
    item = InboxItem.new(
        org_id=ORG,
        member_id=BEN,
        kind=InboxKind.MENTION,
        ref_type="item",
        ref_id="x",
        summary="s",
        project_id=None,
        now=NOW,
    )
    with pytest.raises(TransitionNotAllowed):
        item.take(BEN, NOW)


def test_a_summary_is_at_most_300_characters() -> None:
    with pytest.raises(ValidationFailed):
        InboxItem.new(
            org_id=ORG,
            member_id=BEN,
            kind=InboxKind.NOTICE,
            ref_type="item",
            ref_id="x",
            summary="x" * 301,
            project_id=None,
            now=NOW,
        )


# Mentions ----------------------------------------------------------------------------------------------------------


def test_mentions_are_handles_after_an_at_sign_once_each() -> None:
    text = "@ben and @Payments-Team, please look; mail me@example.com, not @ben again. (@carl.d)"
    assert mention_handles(text) == ["ben", "payments-team", "carl.d"]


def test_mentions_inside_code_are_not_mentions() -> None:
    assert mention_handles("run `npm i @angular/core` then ask @ana\n```\n@nobody\n```") == ["ana"]
