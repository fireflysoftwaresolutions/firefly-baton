"""What orders the inbox (D196): since when someone waits on the reader (``waiting_since``) and when the item ends
(``ends_at``), written where items are created by the same rules as revision 0045's backfill, cleared once an item is
done, and a lock warning closed when its lock is renewed, so the inbox never shows an end that no longer holds."""

import datetime as dt
import uuid

import pytest
from pyfly.container import Provider

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.coordination.domain.events import ItemLockRenewed
from baton_server.execution.application.gateways import InboxDecisions
from baton_server.execution.domain.work import Decision, RunMode
from baton_server.inbox.application.api import Decider, DeciderBasis, InboxApi, PassedOver, PassReason, TakeFor
from baton_server.inbox.domain.inbox import InboxItem, InboxKind
from baton_server.shared.kernel.events import TextField
from packages.server.tests.unit.inbox.test_inbox_services import ANA, BEN, CARL, ORG, Harness, principal
from packages.server.tests.unit.inbox.test_step_approvals import STEP, state

CLAIM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-c1a100000001")
OTHER_CLAIM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-c1a100000002")
ITEM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-17e000000001")


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    return built


def only(harness: Harness, member: uuid.UUID, kind: InboxKind) -> InboxItem:
    (item,) = [item for item in harness.inbox.of(member) if item.kind is kind]
    return item


async def lock_warning(harness: Harness, claim: uuid.UUID, lease_end: dt.datetime, human_id: str) -> InboxItem:
    """The notice work sends an hour before an item lock runs out (``on_item_lock_expiring``)."""
    (item,) = await harness.api.notify(
        ORG,
        member_ids=[BEN],
        kind="lock_expiring",
        ref_type="item",
        ref_id=human_id,
        summary=f"Your lock on {human_id} ends in an hour",
        project_id=harness.project,
        group_key=f"lock:{claim}:{format_time(lease_end)}",
    )
    return item


async def test_a_question_ends_when_it_is_due_and_nobody_waits_on_it(harness: Harness) -> None:
    view = await harness.service.create_request(principal(ANA), kind="question", to_member_id=BEN, text="Which mode?")
    item = only(harness, BEN, InboxKind.REQUEST)
    assert (item.waiting_since, item.ends_at) == (None, view.request.due_at)
    assert item.ends_at == harness.clock.current + dt.timedelta(hours=24)


async def test_a_handoff_asked_of_the_readers_claims_waits_since_it_was_asked_and_ends_when_due(
    harness: Harness,
) -> None:
    asked_at = harness.clock.current
    view = await harness.service.create_request(
        principal(ANA), kind="handoff", to_member_id=BEN, text="May I have the survey chapter?"
    )
    item = only(harness, BEN, InboxKind.REQUEST)
    assert (item.waiting_since, item.ends_at) == (asked_at, view.request.due_at)


async def test_a_take_request_ends_when_due_for_its_decider_and_for_the_next_one_it_passes_to(
    harness: Harness,
) -> None:
    request = await harness.api.open_take(
        principal(BEN),
        unit="item:T-ihu5cyodam75",
        title="Interview five distributors",
        project_id=harness.project,
        decider=Decider(ANA, DeciderBasis.PLAN_OWNER),
        take_for=TakeFor.PERSON,
        note="I know the region",
    )
    first = only(harness, ANA, InboxKind.REQUEST)
    assert (first.waiting_since, first.ends_at) == (None, request.due_at)
    moved = await harness.api.pass_take_on(
        ORG, request.id, Decider(CARL, DeciderBasis.MAINTAINER, (PassedOver(ANA, PassReason.AWAY),))
    )
    passed = only(harness, CARL, InboxKind.REQUEST)
    assert (passed.waiting_since, passed.ends_at) == (None, moved.due_at)


async def test_a_step_approval_ends_when_its_request_is_due(harness: Harness) -> None:
    harness.facts.steps[STEP] = state(harness, owner_member_id=BEN, requester_member_id=BEN)
    opened = await harness.api.open_step_approval_requests(ORG, STEP)
    assert opened.opened
    for request_id in opened.opened:
        request = harness.requests.rows[request_id]
        (item,) = [item for item in harness.inbox.rows.values() if item.ref_id == encode("req", request_id)]
        assert (item.kind, item.waiting_since, item.ends_at) == (InboxKind.APPROVAL, None, request.due_at)


async def test_a_lock_warning_ends_when_the_lease_it_warns_of_ends(harness: Harness) -> None:
    lease_end = dt.datetime(2026, 12, 22, 17, 30, 15, 250_000, tzinfo=dt.UTC)
    item = await lock_warning(harness, CLAIM, lease_end, "T-ihu5cyodam75")
    stored = harness.inbox.rows[item.id]
    assert (stored.waiting_since, stored.ends_at) == (None, lease_end)


class Resolved(Provider[InboxApi]):
    """The inbox as execution's gateway resolves it, without a container."""

    __slots__ = ("_api",)

    def __init__(self, api: InboxApi) -> None:
        self._api = api

    def get(self) -> InboxApi:
        return self._api


async def test_a_guided_decision_ends_in_its_addressees_inbox_at_the_deadline_it_was_asked_with(
    harness: Harness,
) -> None:
    """R28.15, R37.14 (D879): the deadline is the inbox item's end; nobody waits on the addressee for it."""
    due = harness.clock.current + dt.timedelta(days=4, hours=7)
    decision, _ = Decision.open(
        org_id=ORG,
        decision_id=uuid.UUID("0193e2a4-5b1c-7d2e-8f00-dec000000001"),
        question=TextField("question", "Which fee tier do we test first?", ANA),
        options=(("A", "One percent"), ("B", "Flat fee")),
        recommended="A",
        mode=RunMode.GUIDED,
        now=harness.clock.current,
        project_id=harness.project,
        addressee_member_id=BEN,
        due_at=due,
    )
    await InboxDecisions(Resolved(harness.api)).decision_waiting(decision, "A decision waits for you")
    item = only(harness, BEN, InboxKind.DECISION)
    assert (item.ref_id, item.waiting_since, item.ends_at) == (encode("dec", decision.id), None, due)


async def test_notices_mentions_and_decisions_neither_wait_nor_end(harness: Harness) -> None:
    for kind, ref_type in (("notice", "device"), ("mention", "item"), ("decision", "decision")):
        await harness.api.notify(
            ORG,
            member_ids=[BEN],
            kind=kind,
            ref_type=ref_type,
            ref_id=f"{ref_type}-1",
            summary=f"A {kind}",
            project_id=None,
            group_key="lock:not-a-lock-warning",
        )
    assert {(item.kind, item.waiting_since, item.ends_at) for item in harness.inbox.of(BEN)} == {
        (InboxKind.NOTICE, None, None),
        (InboxKind.MENTION, None, None),
        (InboxKind.DECISION, None, None),
    }


async def test_marking_an_item_done_clears_since_when_it_waits_and_when_it_ends(harness: Harness) -> None:
    await harness.service.create_request(principal(ANA), kind="handoff", to_member_id=BEN, text="May I have it?")
    item = only(harness, BEN, InboxKind.REQUEST)
    await harness.service.mark_done(principal(BEN), item.id)
    done = harness.inbox.rows[item.id]
    assert (done.done_at, done.waiting_since, done.ends_at) == (harness.clock.current, None, None)


async def test_answering_a_request_closes_its_copies_without_their_ends(harness: Harness) -> None:
    view = await harness.service.create_request(principal(ANA), kind="question", to_member_id=BEN, text="Which?")
    await harness.service.answer_request(principal(BEN), view.request.id, text="Half even.")
    copy_ = only(harness, BEN, InboxKind.REQUEST)
    assert (copy_.done, copy_.ends_at) == (True, None)


async def test_renewing_a_lock_closes_its_open_warning_and_leaves_other_locks_warnings_open(harness: Harness) -> None:
    lease_end = harness.clock.current + dt.timedelta(hours=1)
    renewed = await lock_warning(harness, CLAIM, lease_end, "T-ihu5cyodam75")
    earlier = await lock_warning(harness, CLAIM, lease_end - dt.timedelta(hours=8), "T-ihu5cyodam75")
    other = await lock_warning(harness, OTHER_CLAIM, lease_end, "T-ihu5cyodam76")
    await harness.api.on_item_lock_renewed(ItemLockRenewed(ORG, ITEM, CLAIM, "action", BEN))
    closed = [harness.inbox.rows[renewed.id], harness.inbox.rows[earlier.id]]
    assert [(item.done_at, item.ends_at) for item in closed] == [(harness.clock.current, None)] * 2
    still = harness.inbox.rows[other.id]
    assert (still.done, still.ends_at) == (False, lease_end)
