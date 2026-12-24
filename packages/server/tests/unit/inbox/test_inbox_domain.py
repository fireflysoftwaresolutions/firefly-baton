"""Requests (R37.2, R37.7), inbox items (R37.1, R37.5) and mention parsing (R37.4)."""

import datetime as dt
import uuid

import pytest

from baton_server.inbox.domain.inbox import InboxItem, InboxKind
from baton_server.inbox.domain.mentions import mention_handles
from baton_server.inbox.domain.requests import Addressee, Request, RequestKind, RequestState
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import Forbidden, PersonRequired, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import TextField

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")
TEAM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000aa")
AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e170000001")
NOW = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC)


def by(member: uuid.UUID, agent: uuid.UUID | None = None) -> Attribution:
    return Attribution(ORG, TrustLevel.DEVICE_CLI, member_id=member, agent_id=agent)


def words(value: str, author: uuid.UUID = ANA) -> TextField:
    return TextField("text", value, author, text_id=uuid.uuid4())


def request(kind: RequestKind = RequestKind.QUESTION, to: Addressee | None = None) -> Request:
    created, _ = Request.send(
        id=uuid.uuid4(),
        org_id=ORG,
        kind=kind,
        project_id=None,
        subject_ref="item:T-i1jk00abcdef",
        sender=by(ANA),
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
        sender=by(ANA),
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
    events = asked.answer(words("Looks good", BEN), by=by(BEN), in_team=False, as_person=True, now=NOW)
    assert (asked.state, asked.answered_by_member_id, events[0].payload) == (
        RequestState.ANSWERED,
        BEN,
        {"by": str(BEN)},
    )
    with pytest.raises(TransitionNotAllowed):
        asked.answer(words("again", BEN), by=by(BEN), in_team=False, as_person=True, now=NOW)


def test_someone_else_cannot_answer() -> None:
    with pytest.raises(Forbidden):
        request().answer(words("me too"), by=by(ANA), in_team=False, as_person=True, now=NOW)


def test_a_team_request_is_answered_by_any_member_of_the_team() -> None:
    asked = request(to=Addressee(team_id=TEAM))
    asked.answer(words("done", BEN), by=by(BEN), in_team=True, as_person=True, now=NOW)
    assert asked.state is RequestState.ANSWERED


def test_an_agent_answers_a_question_for_its_member_but_never_an_approval() -> None:
    question = request()
    question.answer(words("yes", BEN), by=by(BEN, AGENT), in_team=False, as_person=False, now=NOW)
    assert question.answered_by_agent_id == AGENT
    approval = request(RequestKind.APPROVAL)
    with pytest.raises(PersonRequired):
        approval.answer(words("approved", BEN), by=by(BEN, AGENT), in_team=False, as_person=False, now=NOW)


def test_an_approval_is_answered_only_as_the_person_though_the_caller_names_no_agent() -> None:
    """The device token without a used person confirmation names no agent, yet acts as one (ADR 0047)."""
    approval = request(RequestKind.APPROVAL)
    with pytest.raises(PersonRequired) as refused:
        approval.answer(words("approved", BEN), by=by(BEN), in_team=False, as_person=False, now=NOW)
    assert refused.value.extensions["how"] == {"console_path": "/inbox"}
    with pytest.raises(PersonRequired):
        approval.decline(words("not now", BEN), by=by(BEN), in_team=False, as_person=False, now=NOW)
    approval.answer(words("approved", BEN), by=by(BEN), in_team=False, as_person=True, now=NOW)
    assert approval.state is RequestState.ANSWERED


def test_only_the_sender_withdraws_and_a_decline_needs_a_reason() -> None:
    """AC-303 (in part: a take request, too short a reason): A decline needs a reason."""
    asked = request()
    with pytest.raises(Forbidden):
        asked.withdraw(by_member_id=BEN)
    with pytest.raises(ValidationFailed):
        asked.decline(None, by=by(BEN), in_team=False, as_person=True, now=NOW)
    asked.decline(words("not mine", BEN), by=by(BEN), in_team=False, as_person=True, now=NOW)
    assert asked.state is RequestState.DECLINED


def test_a_request_expires_only_after_its_due_time() -> None:
    asked = request()
    assert asked.expire(NOW + dt.timedelta(hours=23)) == []
    assert asked.expire(NOW + dt.timedelta(hours=24))[0].type == "request.expired"
    assert asked.state is RequestState.EXPIRED


def step_approval() -> Request:
    created, _ = Request.send(
        id=uuid.uuid4(),
        org_id=ORG,
        kind=RequestKind.APPROVAL,
        project_id=None,
        subject_ref="step:stp_01jfb0q4z6x8n2m4k6h8g0f2d4",
        sender=Attribution(ORG, TrustLevel.SYSTEM, member_id=ANA),
        to=Addressee(member_id=BEN),
        text=TextField("text", "Approve step 6. Review and approve of the market study run.", None),
        due_at=NOW + dt.timedelta(hours=24),
        now=NOW,
    )
    return created


def test_a_step_approver_approves_without_a_note_and_a_rejection_needs_a_reason_of_ten_characters() -> None:
    approved = step_approval()
    assert approved.is_step_approval
    events = approved.answer_approval(None, approve=True, by=by(BEN), as_person=True, now=NOW)
    assert (approved.state, approved.answer_text, events[0].type) == (RequestState.ANSWERED, None, "request.answered")
    rejected = step_approval()
    with pytest.raises(ValidationFailed) as short:
        rejected.answer_approval(words("too thin", BEN), approve=False, by=by(BEN), as_person=True, now=NOW)
    assert short.value.slug == "reason-required"
    rejected.answer_approval(
        words("The sizing cites a 2019 source.", BEN), approve=False, by=by(BEN), as_person=True, now=NOW
    )
    assert rejected.state is RequestState.ANSWERED


def test_an_agent_answers_a_step_approval_only_as_its_person_through_the_confirmed_tool() -> None:
    asked = step_approval()
    with pytest.raises(PersonRequired):
        asked.answer_approval(None, approve=True, by=by(BEN, AGENT), as_person=False, now=NOW)
    with pytest.raises(PersonRequired):
        asked.answer_approval(None, approve=True, by=by(BEN), as_person=False, now=NOW)  # a device token, unconfirmed
    with pytest.raises(Forbidden):
        asked.answer_approval(None, approve=True, by=by(ANA), as_person=True, now=NOW)  # not the approver
    asked.answer_approval(None, approve=True, by=by(BEN, AGENT), as_person=True, now=NOW)
    assert asked.answered_by_agent_id == AGENT


def test_baton_withdraws_a_step_approval_with_its_reason_and_an_answer_after_that_changes_nothing() -> None:
    asked = step_approval()
    (event,) = asked.withdraw_by_baton("step_approved")
    assert (asked.state, event.payload) == (RequestState.WITHDRAWN, {"by": None, "reason": "step_approved"})
    with pytest.raises(TransitionNotAllowed):
        asked.answer_approval(None, approve=True, by=by(BEN), as_person=False, now=NOW)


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
    """AC-132 (in part: assignee): A team assignment waits in every member's inbox until taken."""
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


def test_a_lock_about_to_expire_can_be_renewed_from_the_inbox_and_assignments_only_opened() -> None:
    def item(kind: str) -> InboxItem:
        return InboxItem.new(
            org_id=ORG,
            member_id=BEN,
            kind=InboxKind(kind),
            ref_type="item",
            ref_id="T-i1jk00abcdef",
            summary="the market sizing section",
            project_id=None,
            now=NOW,
        )

    assert item("lock_expiring").actions() == ["open", "renew", "done"]
    assert [item(kind).actions() for kind in ("assignment", "consulted", "informed")] == [["open", "done"]] * 3
