"""The Inbox's standing asks (D493): the lessons a project's agents wrote wait for a person, so each member who may
confirm them keeps one item that says how many wait and since when; baton restates it and closes it, and nobody
marks it done."""

import datetime as dt
import uuid

import pytest

from baton_server.inbox.application.asks import StandingAsks
from baton_server.inbox.domain.inbox import InboxItem, InboxKind
from baton_server.shared.kernel.errors import TransitionNotAllowed, ValidationFailed
from packages.server.tests.unit.inbox.fakes import MemoryInbox
from packages.server.tests.unit.shared.clock import FixedClock

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-bbbbbbbbbbbb")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")
REF = "lessons:prj_01jfb0q4z6x8n2m4k6h8g0f2d4"
FIRST_WAITED = dt.datetime(2026, 12, 18, 9, 30, tzinfo=dt.UTC)
LATER_WAITED = dt.datetime(2026, 12, 20, 14, 5, tzinfo=dt.UTC)


def ask(member_id: uuid.UUID = ANA, created_at: dt.datetime = FIRST_WAITED) -> InboxItem:
    return InboxItem.new(
        org_id=ORG,
        member_id=member_id,
        kind=InboxKind.NOTICE,
        ref_type="lessons",
        ref_id=REF,
        summary="Confirm 2 agent lessons for Payments",
        project_id=PROJECT,
        now=created_at,
    )


class Asks:
    def __init__(self) -> None:
        self.inbox = MemoryInbox()
        self.clock = FixedClock()
        self.asks = StandingAsks(self.inbox, self.clock)

    async def keep(self, members: set[uuid.UUID], summary: str, since: dt.datetime) -> None:
        await self.asks.keep(
            ORG, ref_type="lessons", ref_id=REF, project_id=PROJECT, member_ids=members, summary=summary, since=since
        )

    def open(self) -> list[tuple[uuid.UUID, str, dt.datetime]]:
        return sorted(
            (item.member_id, item.summary, item.created_at) for item in self.inbox.rows.values() if not item.done
        )


@pytest.fixture
def asks() -> Asks:
    return Asks()


def test_a_lessons_ask_offers_only_open_and_refuses_a_persons_done() -> None:
    item = ask()
    assert item.actions() == ["open"]
    with pytest.raises(TransitionNotAllowed):
        item.mark_done(dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC))
    assert item.done_at is None


def test_a_restated_ask_keeps_a_summary_of_1_to_300_characters() -> None:
    item = ask()
    for summary in ("", "x" * 301):
        with pytest.raises(ValidationFailed):
            item.restate(summary, LATER_WAITED)
    assert (item.summary, item.created_at) == ("Confirm 2 agent lessons for Payments", FIRST_WAITED)


async def test_keeping_an_ask_gives_each_member_one_item_dated_when_the_wait_began(asks: Asks) -> None:
    await asks.keep({ANA, BEN}, "Confirm 2 agent lessons for Payments", FIRST_WAITED)
    assert asks.open() == [
        (ANA, "Confirm 2 agent lessons for Payments", FIRST_WAITED),
        (BEN, "Confirm 2 agent lessons for Payments", FIRST_WAITED),
    ]
    (item, *_) = asks.inbox.rows.values()
    assert (item.kind, item.ref_type, item.ref_id, item.project_id) == (InboxKind.NOTICE, "lessons", REF, PROJECT)
    assert (item.waiting_since, item.ends_at) == (None, None)  # no due time: it sorts with the rest (D69)


async def test_keeping_it_again_restates_each_members_item_instead_of_adding_one(asks: Asks) -> None:
    await asks.keep({ANA, BEN}, "Confirm 2 agent lessons for Payments", FIRST_WAITED)
    await asks.keep({ANA, BEN}, "Confirm 1 agent lesson for Payments", LATER_WAITED)
    await asks.keep({ANA, BEN}, "Confirm 1 agent lesson for Payments", LATER_WAITED)
    assert len(asks.inbox.rows) == 2
    assert asks.open() == [
        (ANA, "Confirm 1 agent lesson for Payments", LATER_WAITED),
        (BEN, "Confirm 1 agent lesson for Payments", LATER_WAITED),
    ]


async def test_a_member_left_out_of_the_ask_has_their_item_closed(asks: Asks) -> None:
    await asks.keep({ANA, BEN}, "Confirm 2 agent lessons for Payments", FIRST_WAITED)
    await asks.keep({ANA}, "Confirm 2 agent lessons for Payments", FIRST_WAITED)
    assert asks.open() == [(ANA, "Confirm 2 agent lessons for Payments", FIRST_WAITED)]
    (closed,) = [item for item in asks.inbox.rows.values() if item.member_id == BEN]
    assert closed.done_at == asks.clock.current


async def test_ending_an_ask_closes_every_open_item(asks: Asks) -> None:
    await asks.keep({ANA, BEN}, "Confirm 1 agent lesson for Payments", FIRST_WAITED)
    await asks.asks.end(ORG, ref_type="lessons", ref_id=REF)
    assert asks.open() == []
    assert {item.done_at for item in asks.inbox.rows.values()} == {asks.clock.current}


async def test_a_second_open_item_of_one_member_is_closed_when_the_ask_is_kept(asks: Asks) -> None:
    for item in (ask(ANA), ask(ANA, LATER_WAITED)):
        await asks.inbox.add(item)
    await asks.keep({ANA}, "Confirm 2 agent lessons for Payments", FIRST_WAITED)
    assert asks.open() == [(ANA, "Confirm 2 agent lessons for Payments", FIRST_WAITED)]
    assert len(asks.inbox.rows) == 2
