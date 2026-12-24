"""Work items (R23, R24, R25): ids, the state machine, reasons for changes of scope, criteria, hierarchy, locks."""

import datetime as dt
import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.assignment import Actor as Actor_
from baton_server.shared.kernel.assignment import (
    Assignment,
    Candidate,
    Change,
    Channel,
    Holder,
    How,
    Unit,
    UnitKind,
    Via,
    decide,
)
from baton_server.shared.kernel.errors import (
    Conflict,
    Forbidden,
    StaleVersion,
    TransitionNotAllowed,
    ValidationFailed,
)
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.principal import ProjectRole
from baton_server.work.domain.ids import EPOCH, new_human_id
from baton_server.work.domain.items import (
    Actor,
    Criterion,
    ItemChanges,
    ItemEvent,
    ItemState,
    ItemType,
    LockAction,
    WorkItem,
)
from baton_server.work.domain.values import UNSET

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-bbbbbbbbbbbb")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")
NOW = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC)
WHY = "the customer asked for it on the call"

contributor = Actor(ANA, ProjectRole.CONTRIBUTOR)
other = Actor(BEN, ProjectRole.CONTRIBUTOR)
maintainer = Actor(BEN, ProjectRole.MAINTAINER)
system = Actor.system()


def text(value: str, field: str = "reason") -> TextField:
    return TextField(field, value, ANA, text_id=uuid.uuid4())


def item(item_type: ItemType = ItemType.TASK, *, state: str = "ready", criteria: int = 0) -> WorkItem:
    created, _ = WorkItem.create(
        id=uuid.uuid4(),
        org_id=ORG,
        human_id=new_human_id(item_type, NOW, random_part="abcdef"),
        type=item_type,
        project_id=PROJECT,
        initiative_id=None,
        title="Export invoices",
        state=state,
        actor=contributor,
        now=NOW,
        criteria=[Criterion(text(f"criterion {n}", "criterion"), False) for n in range(criteria)],
    )
    return created


def started(**kwargs: object) -> WorkItem:
    work = item(**kwargs)  # type: ignore[arg-type]
    work.transition(ItemEvent.START, actor=contributor, lock_holder=None, branch="feat/export", based_on=1, now=NOW)
    return work


# Ids ---------------------------------------------------------------------------------------------------------------


def test_human_ids_are_devkit_ids_prefixed_by_type() -> None:
    """AC-243 (in part: import keeps the ids and types): devkit items keep their types and prefixes."""
    at = dt.datetime.fromtimestamp(EPOCH + 30 * 86400, dt.UTC)
    assert new_human_id(ItemType.BUG, at, random_part="zzzzzz") == "B-i1jk00zzzzzz"
    assert new_human_id(ItemType.SPIKE, at)[0:2] == "S-"


def test_human_ids_sort_by_time() -> None:
    first = new_human_id(ItemType.TASK, NOW, random_part="zzzzzz")
    later = new_human_id(ItemType.TASK, NOW + dt.timedelta(seconds=1), random_part="000000")
    assert first < later


# Creation ----------------------------------------------------------------------------------------------------------


def test_a_new_item_is_ready_by_default_at_version_one() -> None:
    created, events = WorkItem.create(
        id=uuid.uuid4(),
        org_id=ORG,
        human_id="T-i1jhs0abcdef",
        type=ItemType.TASK,
        project_id=PROJECT,
        initiative_id=None,
        title="Export",
        actor=contributor,
        now=NOW,
    )
    assert (created.state, created.version, created.bucket.value) == (ItemState.READY, 1, "next")
    assert events[0].type == "item.created"
    assert events[0].payload["human_id"] == "T-i1jhs0abcdef"
    assert events[0].payload["parent"] is None


def test_a_new_item_cannot_start_in_progress() -> None:
    with pytest.raises(ValidationFailed):
        item(state="in_progress")


def test_a_description_holds_only_the_sections_of_its_type() -> None:
    with pytest.raises(ValidationFailed) as raised:
        WorkItem.create(
            id=uuid.uuid4(),
            org_id=ORG,
            human_id="T-i1jhs0abcdef",
            type=ItemType.TASK,
            project_id=PROJECT,
            initiative_id=None,
            title="Export",
            actor=contributor,
            now=NOW,
            description={"symptom": text("it crashes", "symptom")},
        )
    assert raised.value.extensions["errors"][0]["pointer"] == "/description/symptom"


def test_an_item_belongs_to_a_project_or_an_initiative() -> None:
    with pytest.raises(ValidationFailed):
        WorkItem.create(
            id=uuid.uuid4(),
            org_id=ORG,
            human_id="T-i1jhs0abcdef",
            type=ItemType.TASK,
            project_id=None,
            initiative_id=None,
            title="Export",
            actor=contributor,
            now=NOW,
        )


# State machine -----------------------------------------------------------------------------------------------------


def test_start_moves_to_in_progress_in_now_and_asks_for_the_lock() -> None:
    work = item(state="backlog")
    outcome = work.transition(
        ItemEvent.START, actor=contributor, lock_holder=None, branch="feat/x", based_on=1, now=NOW
    )
    assert (work.state, work.bucket.value, work.linked_branch) == (ItemState.IN_PROGRESS, "now", "feat/x")
    assert outcome.lock is LockAction.TAKE
    assert outcome.events[0].payload == {
        "version": 2,
        "event": "start",
        "from": "backlog",
        "to": "in_progress",
        "branch": "feat/x",
        "unchecked_criteria": None,
        "evidence": None,
        "lock_holder": None,
    }


def test_start_is_refused_while_another_member_holds_the_lock() -> None:
    work = item()
    with pytest.raises(Conflict) as raised:
        work.transition(ItemEvent.START, actor=contributor, lock_holder=BEN, branch=None, based_on=1, now=NOW)
    assert raised.value.slug is ProblemType.ITEM_LOCKED


def test_an_event_the_state_does_not_allow_lists_the_allowed_ones() -> None:
    with pytest.raises(TransitionNotAllowed) as raised:
        item().transition(ItemEvent.SUBMIT, actor=contributor, lock_holder=None, based_on=1, now=NOW)
    assert raised.value.allowed == ("block", "cancel", "defer", "start")


def test_only_the_holder_submits_for_review() -> None:
    work = started()
    with pytest.raises(Forbidden):
        work.transition(ItemEvent.SUBMIT, actor=other, lock_holder=ANA, based_on=2, now=NOW)
    work.transition(ItemEvent.SUBMIT, actor=contributor, lock_holder=ANA, based_on=2, now=NOW)
    assert work.state is ItemState.IN_REVIEW


def test_block_needs_a_reason_and_keeps_the_lock() -> None:
    work = started()
    with pytest.raises(ValidationFailed) as raised:
        work.transition(ItemEvent.BLOCK, actor=contributor, lock_holder=ANA, reason=text("wait"), based_on=2, now=NOW)
    assert raised.value.slug is ProblemType.REASON_REQUIRED
    outcome = work.transition(
        ItemEvent.BLOCK, actor=contributor, lock_holder=ANA, reason=text(WHY), based_on=2, now=NOW
    )
    assert (work.state, outcome.lock) == (ItemState.BLOCKED, None)


def test_unblock_returns_to_in_progress_only_while_the_lock_is_held() -> None:
    held, free = started(), started()
    for work, holder, expected in ((held, ANA, ItemState.IN_PROGRESS), (free, None, ItemState.READY)):
        work.transition(ItemEvent.BLOCK, actor=contributor, lock_holder=holder, reason=text(WHY), based_on=2, now=NOW)
        work.transition(ItemEvent.UNBLOCK, actor=contributor, lock_holder=holder, based_on=3, now=NOW)
        assert work.state is expected


def test_done_needs_every_criterion_checked_or_a_reason_naming_the_unchecked_ones() -> None:
    """AC-90: Done checks the done-when criteria."""
    work = started(criteria=3)
    work.criteria[0] = Criterion(work.criteria[0].text, True)
    with pytest.raises(ValidationFailed) as raised:
        work.transition(ItemEvent.DONE, actor=contributor, lock_holder=ANA, based_on=2, now=NOW)
    assert raised.value.slug is ProblemType.CRITERIA_UNCHECKED
    assert raised.value.extensions["unchecked"] == [1, 2]
    with pytest.raises(ValidationFailed):
        work.transition(
            ItemEvent.DONE, actor=contributor, lock_holder=ANA, reason=text(WHY), unchecked_ok=[1], based_on=2, now=NOW
        )
    outcome = work.transition(
        ItemEvent.DONE, actor=contributor, lock_holder=ANA, reason=text(WHY), unchecked_ok=[1, 2], based_on=2, now=NOW
    )
    assert (work.state, work.closed_at, outcome.lock) == (ItemState.DONE, NOW, LockAction.RELEASE)
    assert outcome.events[0].payload["unchecked_criteria"] == [1, 2]


def test_a_parent_is_done_with_open_children_only_when_the_reason_names_them() -> None:
    """AC-98 (in part: the refusal naming T-8): A parent with open children cannot be done."""
    work = started()
    with pytest.raises(Conflict) as raised:
        work.transition(
            ItemEvent.DONE, actor=contributor, lock_holder=ANA, open_children=["T-i1jhs0zzzzzz"], based_on=2, now=NOW
        )
    assert raised.value.slug is ProblemType.CHILDREN_OPEN
    work.transition(
        ItemEvent.DONE,
        actor=contributor,
        lock_holder=ANA,
        open_children=["T-i1jhs0zzzzzz"],
        reason=text("T-i1jhs0zzzzzz moves to the next release"),
        based_on=2,
        now=NOW,
    )
    assert work.state is ItemState.DONE


def test_a_closed_item_changes_only_through_reopen_by_its_closer_or_a_maintainer() -> None:
    """AC-91 (in part: the answer naming reopen): A closed item keeps its state."""
    work = started()
    work.transition(ItemEvent.DONE, actor=contributor, lock_holder=ANA, based_on=2, now=NOW)
    with pytest.raises(TransitionNotAllowed):
        work.transition(ItemEvent.BLOCK, actor=contributor, lock_holder=None, reason=text(WHY), based_on=3, now=NOW)
    with pytest.raises(Forbidden):
        work.transition(ItemEvent.REOPEN, actor=other, lock_holder=None, reason=text(WHY), based_on=3, now=NOW)
    work.transition(ItemEvent.REOPEN, actor=contributor, lock_holder=None, reason=text(WHY), based_on=3, now=NOW)
    assert (work.state, work.closed_at, work.version) == (ItemState.READY, None, 4)


def test_cancel_by_the_creator_is_allowed_only_before_work_starts() -> None:
    work = item()
    work.transition(ItemEvent.CANCEL, actor=contributor, lock_holder=None, reason=text(WHY), based_on=1, now=NOW)
    assert work.state is ItemState.CANCELED
    busy = started()
    with pytest.raises(Forbidden):
        busy.transition(ItemEvent.CANCEL, actor=other, lock_holder=ANA, reason=text(WHY), based_on=2, now=NOW)
    outcome = busy.transition(
        ItemEvent.CANCEL, actor=maintainer, lock_holder=ANA, reason=text(WHY), based_on=2, now=NOW
    )
    assert outcome.lock is LockAction.RELEASE


def test_an_expired_lock_returns_an_in_progress_item_to_ready_and_leaves_a_blocked_one() -> None:
    running, blocked = started(), started()
    blocked.transition(ItemEvent.BLOCK, actor=contributor, lock_holder=ANA, reason=text(WHY), based_on=2, now=NOW)
    events = running.lock_expired(holder=ANA, now=NOW)
    assert running.state is ItemState.READY
    assert events[0].payload["event"] == "lock_expired"
    assert events[0].payload["lock_holder"] == str(ANA)
    assert blocked.lock_expired(holder=ANA, now=NOW) == []
    assert blocked.state is ItemState.BLOCKED


def test_every_transition_names_the_version_it_was_based_on() -> None:
    work = item()
    with pytest.raises(StaleVersion):
        work.transition(ItemEvent.DEFER, actor=contributor, lock_holder=None, reason=text(WHY), based_on=7, now=NOW)


def test_allowed_transitions_follow_the_state() -> None:
    assert started().allowed_events() == ["block", "cancel", "done", "release", "submit"]


# Changes -----------------------------------------------------------------------------------------------------------


def test_a_change_of_scope_needs_a_reason_of_ten_characters() -> None:
    """AC-89 (in part: the changelog line): A change of scope needs a reason."""
    work = item()
    with pytest.raises(ValidationFailed) as raised:
        work.change(
            ItemChanges(title="Export invoices as CSV"), actor=contributor, lock_holder=None, based_on=1, now=NOW
        )
    assert raised.value.slug is ProblemType.REASON_REQUIRED
    events = work.change(
        ItemChanges(title="Export invoices as CSV", priority="high"),
        actor=contributor,
        lock_holder=None,
        reason=text(WHY),
        based_on=1,
        now=NOW,
    )
    assert events[0].payload == {"version": 2, "changed": ["priority", "title"], "priority": "high"}


def test_priority_and_due_date_are_not_changes_of_scope() -> None:
    work = item()
    events = work.change(
        ItemChanges(priority="low", due_date=dt.date(2027, 1, 15)),
        actor=contributor,
        lock_holder=None,
        based_on=1,
        now=NOW,
    )
    assert events[0].payload["due_date"] == "2027-01-15"


def test_another_members_lock_refuses_edits_but_not_labels_or_links() -> None:
    work = started()
    with pytest.raises(Conflict) as raised:
        work.change(ItemChanges(priority="high"), actor=other, lock_holder=ANA, based_on=2, now=NOW)
    assert raised.value.slug is ProblemType.ITEM_LOCKED
    label = uuid.uuid4()
    events = work.change(ItemChanges(labels=frozenset({label})), actor=other, lock_holder=ANA, based_on=2, now=NOW)
    assert [event.type for event in events] == ["item.changed", "item.labeled"]
    assert events[1].payload == {"label": str(label)}


def test_a_new_assignee_is_an_assignment_entry() -> None:
    work = item()
    events = work.change(ItemChanges(assignee_member_id=BEN), actor=contributor, lock_holder=None, based_on=1, now=NOW)
    assert [event.type for event in events] == ["item.changed", "item.assigned"]
    assert events[1].payload == {"version": 2, "to_member": str(BEN), "to_team": None, "to_agent": None}


def test_checking_a_criterion_is_not_a_change_of_scope_but_rewording_it_is() -> None:
    work = item(criteria=1)
    checked = [Criterion(work.criteria[0].text, True)]
    work.change(ItemChanges(criteria=checked), actor=contributor, lock_holder=None, based_on=1, now=NOW)
    assert work.criteria[0].checked
    with pytest.raises(ValidationFailed):
        work.change(
            ItemChanges(criteria=[Criterion(text("other", "criterion"), True)]),
            actor=contributor,
            lock_holder=None,
            based_on=2,
            now=NOW,
        )


def test_setting_a_parent_records_the_depth() -> None:
    work = item()
    parent = uuid.uuid4()
    events = work.change(
        ItemChanges(parent_id=parent, depth=3), actor=contributor, lock_holder=None, based_on=1, now=NOW
    )
    assert events[-1].type == "item.parent_set"
    assert events[-1].payload == {"parent": str(parent), "depth": 3}
    with pytest.raises(ValidationFailed):
        work.change(
            ItemChanges(parent_id=uuid.uuid4(), depth=5), actor=contributor, lock_holder=None, based_on=2, now=NOW
        )


def test_an_item_cannot_be_its_own_parent() -> None:
    work = item()
    with pytest.raises(ValidationFailed):
        work.change(ItemChanges(parent_id=work.id, depth=1), actor=contributor, lock_holder=None, based_on=1, now=NOW)


def test_a_viewer_cannot_change_an_item() -> None:
    with pytest.raises(Forbidden):
        item().change(
            ItemChanges(priority="high"), actor=Actor(BEN, ProjectRole.VIEWER), lock_holder=None, based_on=1, now=NOW
        )


def test_leaving_a_field_out_keeps_it() -> None:
    work = item()
    work.change(ItemChanges(due_date=dt.date(2027, 1, 1)), actor=contributor, lock_holder=None, based_on=1, now=NOW)
    work.change(ItemChanges(due_date=UNSET, priority="low"), actor=contributor, lock_holder=None, based_on=2, now=NOW)
    assert work.due_date == dt.date(2027, 1, 1)


def _decided(work: WorkItem, to: Holder | None, *, lock_holder: uuid.UUID | None, via: Via) -> Assignment:
    unit = Unit(UnitKind.ITEM, How("/items/x"), responsible=work.responsible, lock_holder=lock_holder)
    candidate = Candidate(to, teammate=True) if to is not None else None
    return decide(
        Actor_(ANA, Channel.PERSON, maintainer=True), unit, Change(responsible=candidate, reason=WHY, via=via)
    )


def test_handing_work_over_under_the_holders_lock_releases_it_and_returns_the_item_to_ready() -> None:
    work = started()
    assignment = _decided(work, Holder.person(BEN), lock_holder=ANA, via=Via.DELEGATE)
    outcome = work.assign(assignment, based_on=2, now=NOW, reason=text(WHY))
    assert (work.assignee_member_id, work.state, outcome.lock) == (BEN, ItemState.READY, LockAction.RELEASE)
    assert [event.type for event in outcome.events] == ["item.delegated", "item.transitioned"]
    assert (outcome.events[0].payload["to_member"], outcome.events[0].payload["via"]) == (str(BEN), "delegate")
    assert outcome.events[1].payload["event"] == "delegate"


def test_an_agent_holds_work_with_its_person_and_a_closed_item_is_reopened_first() -> None:
    work = item()
    agent = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e170000001")
    assignment = _decided(work, Holder.agent(agent, person=BEN), lock_holder=None, via=Via.ASSIGN)
    outcome = work.assign(assignment, based_on=1, now=NOW)
    assert (work.assignee_agent_id, work.assignee_member_id, outcome.lock) == (agent, BEN, None)
    assert (outcome.events[0].payload["to_agent"], outcome.events[0].payload["to_member"]) == (str(agent), str(BEN))
    work.transition(ItemEvent.CANCEL, actor=contributor, lock_holder=None, based_on=2, now=NOW, reason=text(WHY))
    with pytest.raises(TransitionNotAllowed):
        work.assign(_decided(work, Holder.person(ANA), lock_holder=None, via=Via.ASSIGN), based_on=3, now=NOW)
