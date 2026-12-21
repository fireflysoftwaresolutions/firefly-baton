"""Handoff use cases on the real claim service (claims.md P10, R35.5 to R35.11, UC-8): every transition's effect on
the carried claims, the journal, the inbox and the fact other contexts react to."""

import datetime as dt
import uuid

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.coordination.application.api import ClaimSpec, HeldToken
from baton_server.coordination.domain.claims import ClaimState, LeaseClass, ResourceKind
from baton_server.handoffs.application.services import HandoffFilter, HandoffSpec, ReceiverSpec
from baton_server.handoffs.domain.handoffs import HandoffState, ReceiverKind
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, TransitionNotAllowed, ValidationFailed
from packages.server.tests.unit.coordination.builders import ORG, PROJECT
from packages.server.tests.unit.handoffs.world import (
    ADMIN,
    ANA,
    BEN,
    BEN_CONSOLE,
    CAI,
    DIA,
    World,
    member,
    session,
)
from packages.server.tests.unit.shared.clock import START

SYSTEM = Attribution.system(ORG)


async def test_a_proposal_carries_the_senders_claims_with_their_tokens_and_tells_the_receiver() -> None:
    world = World()
    held = await world.claim(ANA, "src/api/**")
    handoff = await world.hand(ANA, to=BEN, claims=(held.claim.id,))
    carried = world.claims.store.rows[held.claim.id]
    assert (carried.state, carried.carried_by_handoff_id) == (ClaimState.GRANTED, handoff.id)
    assert carried.fencing_token == held.claim.fencing_token, "carrying draws no new token (R35.5)"
    assert carried.effective_end() == START + dt.timedelta(hours=16), "its lease follows the handoff's window"
    assert (handoff.project_id, handoff.sender.session_id) == (PROJECT, session(ANA))
    (proposed,) = world.entries("handoff.proposed")
    assert proposed.payload["claims"] == [str(held.claim.id)]
    assert [field for field, _, _ in proposed.text_refs] == ["next_steps"]
    (delivered,) = world.inbox.of(member(BEN))
    assert (delivered.kind, delivered.ref_id) == ("handoff", encode("hof", handoff.id))


async def test_carried_claims_survive_the_senders_session_end_until_the_window_ends() -> None:
    world = World()
    held = await world.claim(ANA, "src/api/**")
    await world.hand(ANA, to=BEN, claims=(held.claim.id,))
    await world.claims.service.end_session(
        world.claims.store.rows[held.claim.id].org_id, session(ANA), reason="end", attribution=ANA.attribution()
    )
    world.clock.advance(minutes=20)
    stored = world.claims.store.rows[held.claim.id]
    assert stored.state is ClaimState.GRANTED, "AC-125: still granted to Ana with its old token"
    assert stored.live(world.clock.current)


async def test_a_handoff_cannot_carry_someone_elses_claim() -> None:
    world = World()
    world.live(BEN, "claude-code")
    bens = await world.claim(BEN, "docs/**")
    with pytest.raises(Conflict) as refused:
        await world.hand(ANA, to=CAI, claims=(bens.claim.id,))
    assert refused.value.slug is ProblemType.CLAIM_NO_LONGER_HELD


async def test_a_stale_token_is_refused_before_anything_is_written() -> None:
    world = World()
    held = await world.claim(ANA, "src/**")
    spec = HandoffSpec(
        receiver=ReceiverSpec(ReceiverKind.MEMBER, member_id=member(BEN)),
        context={},
        claims=(HeldToken(held.claim.id, (held.claim.fencing_token or 0) + 1),),
    )
    with pytest.raises(Conflict) as refused:
        await world.service.propose(ANA, spec)
    assert refused.value.slug is ProblemType.CLAIM_NO_LONGER_HELD
    assert world.handoffs.rows == {}
    assert world.claims.store.rows[held.claim.id].carried_by_handoff_id is None


async def test_a_claim_of_another_project_is_refused_before_anything_is_written() -> None:
    world = World()
    held = await world.claim(ANA, "src/**")
    other = uuid.uuid4()
    world.projects.visible.add(other)
    with pytest.raises(ValidationFailed) as refused:
        await world.hand(ANA, to=BEN, claims=(held.claim.id,), project_id=other)
    assert refused.value.extensions["errors"][0]["pointer"] == "/claims/0"
    assert world.handoffs.rows == {}


async def test_the_senders_lock_on_a_carried_item_travels_with_it() -> None:
    world = World()
    item = world.items.add("T-ihu5cyodam75", PROJECT)
    lock = await world.coordination.lock_item(ANA, item_id=item, project_id=PROJECT, branch=None)
    handoff = await world.hand(ANA, to=BEN, items=("T-ihu5cyodam75",))
    assert handoff.item_ids == (item,)
    assert handoff.claim_ids == (lock.claim_id,)
    assert world.claims.store.rows[lock.claim_id].carried_by_handoff_id == handoff.id


async def test_accepting_moves_the_claims_to_the_receivers_coding_session_with_new_tokens() -> None:
    world = World()
    world.live(BEN, "claude-code")
    held = await world.claim(ANA, "src/api/**")
    run = world.run(ANA)
    handoff = await world.hand(ANA, to=BEN, claims=(held.claim.id,), runs=(run,))
    accepted = await world.service.accept(BEN, handoff.id, None)
    old = world.claims.store.rows[held.claim.id]
    assert old.state is ClaimState.TRANSFERRED, "the sender's token stops working (R4.8)"
    new = world.claims.store.rows[old.successor_claim_id or uuid.uuid4()]
    assert (new.holder.session_id, new.state) == (session(BEN), ClaimState.GRANTED)
    assert (new.fencing_token or 0) > (held.claim.fencing_token or 0)
    assert (accepted.state, accepted.accepting_session_id, accepted.decided_by_member_id) == (
        HandoffState.ACCEPTED,
        session(BEN),
        member(BEN),
    )
    assert world.handoffs.rows[handoff.id].state is HandoffState.ACCEPTED
    (entry,) = world.entries("handoff.accepted")
    assert entry.payload["new_claims"] == [str(new.id)]
    assert entry.attribution.member_id == member(BEN)
    (fact,) = world.accepted
    assert (fact.from_member_id, fact.to_member_id, fact.session_id, fact.run_ids) == (
        member(ANA),
        member(BEN),
        session(BEN),
        (run,),
    )
    assert world.inbox.closed == {encode("hof", handoff.id): None}
    assert [item.summary for item in world.inbox.of(member(ANA))] == ["Your handoff was accepted."]


async def test_accepted_from_the_console_with_no_coding_session_the_claims_park_and_the_receiver_is_told() -> None:
    world = World()
    held = await world.claim(ANA, "src/api/**")
    handoff = await world.hand(ANA, to=BEN, claims=(held.claim.id,))
    accepted = await world.service.accept(BEN_CONSOLE, handoff.id, None)
    successor = world.claims.store.rows[world.claims.store.rows[held.claim.id].successor_claim_id or uuid.uuid4()]
    assert (successor.lease_class, successor.holder.session_id, successor.holder.member_id) == (
        LeaseClass.PARKED,
        None,
        member(BEN),
    )
    assert accepted.accepting_session_id is None
    assert accepted.claims_parked_until == START + world.claims.store.policy.max_hold
    (entry,) = world.entries("handoff.accepted")
    assert entry.payload["parked_claims"] == [str(successor.id)]
    notices = [item.summary for item in world.inbox.of(member(BEN)) if item.kind == "notice"]
    assert notices == [
        "1 handed-off claim(s) are parked for your next session in the project until 2026-12-21 18:00 UTC."
    ]


async def test_the_first_acceptance_of_a_team_handoff_wins_and_names_who_took_it() -> None:
    world = World()
    world.live(BEN, "claude-code")
    world.live(CAI, "codex")
    held = await world.claim(ANA, "src/api/**")
    handoff = await world.hand(ANA, kind=ReceiverKind.TEAM, claims=(held.claim.id,))
    assert sorted(item.member_id for item in world.inbox.items) == sorted([member(BEN), member(CAI)])
    assert {item.group_key for item in world.inbox.items} == {f"handoff:{handoff.id}"}
    await world.service.accept(CAI, handoff.id, None)
    with pytest.raises(Conflict) as second:
        await world.service.accept(BEN, handoff.id, None)
    assert second.value.slug is ProblemType.ALREADY_ACCEPTED
    assert second.value.extensions["holder"]["member"]["display_name"] == "Cai"
    assert next(iter(world.inbox.closed.values())) == member(CAI), "the others see it as taken (R35.9)"


async def test_a_named_session_of_another_member_is_not_eligible_and_nothing_changes() -> None:
    world = World()
    held = await world.claim(ANA, "src/api/**")
    handoff = await world.hand(ANA, to=BEN, claims=(held.claim.id,))
    with pytest.raises(Conflict) as refused:
        await world.service.accept(BEN_CONSOLE, handoff.id, session(ANA))
    assert refused.value.slug is ProblemType.SESSION_NOT_ELIGIBLE
    assert world.handoffs.rows[handoff.id].state is HandoffState.PROPOSED


async def test_a_decline_returns_the_claims_to_the_live_sender_with_new_tokens_and_tells_the_sender() -> None:
    world = World()
    held = await world.claim(ANA, "src/a.py")
    handoff = await world.hand(ANA, to=BEN, claims=(held.claim.id,))
    with pytest.raises(ValidationFailed):
        await world.service.decline(BEN_CONSOLE, handoff.id, "no time ")
    declined = await world.service.decline(BEN_CONSOLE, handoff.id, "no time this week")
    old = world.claims.store.rows[held.claim.id]
    back = world.claims.store.rows[old.successor_claim_id or uuid.uuid4()]
    assert (back.holder.session_id, back.state) == (session(ANA), ClaimState.GRANTED)
    assert (back.fencing_token or 0) > (held.claim.fencing_token or 0), "AC-126: a token greater than before"
    assert declined.state is HandoffState.DECLINED
    assert declined.decline_reason_text_id in world.claims.journal_store.texts
    (entry,) = world.entries("handoff.declined")
    assert (entry.payload["returned_claims"], entry.payload["released_claims"]) == ([str(held.claim.id)], [])
    assert [i.summary for i in world.inbox.of(member(ANA))] == [
        "Your handoff was declined; the reason is on the handoff."
    ]


async def test_a_withdrawal_after_the_sender_left_releases_the_claims_and_grants_the_waiter() -> None:
    world = World()
    world.live(CAI, "codex")
    held = await world.claim(ANA, "src/a.py")
    handoff = await world.hand(ANA, to=BEN, claims=(held.claim.id,))
    waiter = await world.claim(CAI, "src/a.py", wait=True)
    world.end(ANA)
    with pytest.raises(Forbidden):
        await world.service.withdraw(BEN_CONSOLE, handoff.id)
    withdrawn = await world.service.withdraw(ANA, handoff.id)
    assert withdrawn.state is HandoffState.WITHDRAWN
    assert world.claims.store.rows[held.claim.id].state is ClaimState.RELEASED
    assert world.claims.store.rows[waiter.claim.id].state is ClaimState.GRANTED
    (entry,) = world.entries("handoff.withdrawn")
    assert entry.payload["released_claims"] == [str(held.claim.id)]
    assert [i.summary for i in world.inbox.of(member(BEN)) if i.kind == "notice"] == ["A handoff to you was withdrawn."]


async def test_an_admin_may_withdraw_and_a_stranger_does_not_even_see_it() -> None:
    world = World()
    handoff = await world.hand(ANA, to=BEN)
    with pytest.raises(NotFound):
        await world.service.get(DIA, handoff.id)
    with pytest.raises(NotFound):
        await world.service.accept(DIA, handoff.id, None)
    assert (await world.service.withdraw(ADMIN, handoff.id)).state is HandoffState.WITHDRAWN


async def test_an_unanswered_handoff_expires_at_its_window_frees_its_claims_and_tells_both() -> None:
    world = World()
    world.live(CAI, "codex")
    held = await world.claim(ANA, "src/api/**")
    handoff = await world.hand(ANA, to=BEN, claims=(held.claim.id,))
    world.end(ANA)
    world.clock.advance(hours=15, minutes=50)
    waiter = await world.claim(CAI, "src/api/users.py", wait=True)
    world.clock.advance(minutes=9)
    assert not await world.service.expire(handoff.org_id, handoff.id), "not before its window ends"
    world.clock.advance(minutes=1)
    assert await world.service.expire(handoff.org_id, handoff.id)
    assert world.handoffs.rows[handoff.id].state is HandoffState.EXPIRED
    old = world.claims.store.rows[held.claim.id]
    assert (old.state, old.ended_reason) == (ClaimState.EXPIRED, "handoff_window")
    assert world.claims.store.rows[waiter.claim.id].state is ClaimState.GRANTED, "AC-28: Cara is granted"
    told = {i.member_id for i in world.inbox.items if i.summary == "A handoff expired with no answer."}
    assert told == {member(ANA), member(BEN)}
    assert not await world.service.expire(handoff.org_id, handoff.id), "a second replica finds nothing to do"
    (entry,) = world.entries("handoff.expired")
    assert entry.attribution.trust.value == "system"


async def test_a_pending_handoff_reminds_its_receiver_every_four_hours() -> None:
    world = World()
    handoff = await world.hand(ANA, to=BEN)
    assert not await world.service.remind(handoff.org_id, handoff.id)
    world.clock.advance(hours=4)
    assert await world.service.due(handoff.org_id) == ([], [handoff.id])
    assert await world.service.remind(handoff.org_id, handoff.id)
    assert not await world.service.remind(handoff.org_id, handoff.id), "one reminder per four hours"
    reminders = [i for i in world.inbox.of(member(BEN)) if i.summary == "Reminder: a handoff waits for you."]
    assert len(reminders) == 1
    assert world.handoffs.rows[handoff.id].version == 1, "a reminder is no new version"


async def test_acknowledging_is_the_receivers_and_marks_it_seen() -> None:
    world = World()
    handoff = await world.hand(ANA, to=BEN)
    with pytest.raises(Forbidden):
        await world.service.acknowledge(ANA, handoff.id)
    seen = await world.service.acknowledge(BEN_CONSOLE, handoff.id)
    assert seen.state is HandoffState.ACKNOWLEDGED
    assert (await world.service.acknowledge(BEN_CONSOLE, handoff.id)).version == 2, "a second look writes nothing"
    assert len(world.entries("handoff.acknowledged")) == 1


async def test_a_handoff_to_my_next_session_is_accepted_at_once_when_asked() -> None:
    world = World()
    ana_next = type(ANA)(**{**{f: getattr(ANA, f) for f in ANA.__slots__}, "session_id": uuid.uuid4()})
    world.live(ana_next, "claude-code")
    held = await world.claim(ANA, "src/api/**")
    handoff = await world.hand(ANA, kind=ReceiverKind.NEXT_SESSION, claims=(held.claim.id,), accept_now=True)
    assert handoff.state is HandoffState.ACCEPTED
    assert handoff.accepting_session_id == ana_next.session_id, "R35.10: the other session, not the sending one"
    with pytest.raises(ValidationFailed):
        await world.hand(ANA, to=BEN, accept_now=True)


async def test_the_list_holds_what_i_sent_and_what_my_team_receives() -> None:
    world = World()
    to_ben = await world.hand(ANA, to=BEN)
    to_team = await world.hand(ANA, kind=ReceiverKind.TEAM)
    from_ben = await world.hand(BEN, to=ANA)
    received = await world.service.list(CAI, HandoffFilter(direction="received"))
    assert [h.id for h in received.items] == [to_team.id]
    sent = await world.service.list(ANA, HandoffFilter(direction="sent"))
    assert {h.id for h in sent.items} == {to_ben.id, to_team.id}
    both = await world.service.list(BEN, HandoffFilter())
    assert {h.id for h in both.items} == {to_ben.id, to_team.id, from_ben.id}
    bens_received = await world.service.list(BEN, HandoffFilter(direction="received"))
    assert {h.id for h in bens_received.items} == {to_ben.id, to_team.id}, "what Ben sent is not received"
    with pytest.raises(NotFound):
        await world.service.list(BEN, HandoffFilter(project_id=uuid.uuid4()))


async def test_only_the_accepting_member_dismisses_and_a_pending_one_cannot_be_dismissed() -> None:
    world = World()
    handoff = await world.hand(ANA, to=BEN)
    with pytest.raises(TransitionNotAllowed):
        await world.service.dismiss(BEN_CONSOLE, handoff.id)
    await world.service.accept(BEN_CONSOLE, handoff.id, None)
    assert [h.id for h in await world.service.accepted_for(BEN_CONSOLE, PROJECT, 5)] == [handoff.id]
    with pytest.raises(Forbidden):
        await world.service.dismiss(ANA, handoff.id)
    await world.service.dismiss(BEN_CONSOLE, handoff.id)
    assert await world.service.accepted_for(BEN_CONSOLE, PROJECT, 5) == []
    assert world.entries("handoff.dismissed") == []


async def test_an_answer_that_lands_between_the_expirys_read_and_its_row_lock_wins() -> None:
    world = World()
    handoff = await world.hand(ANA, to=BEN)
    world.clock.advance(hours=16)
    read = world.handoffs.get

    async def answered_meanwhile(org_id: uuid.UUID, handoff_id: uuid.UUID):
        """The expiry's read sees it pending; Ben's accept commits before the expiry takes the row lock."""
        found = await read(org_id, handoff_id)
        stored = world.handoffs.rows[handoff_id]
        if stored.state.pending:
            stored.accept(
                by_member_id=member(BEN),
                now=world.clock.current,
                session_id=None,
                new_claims=(),
                parked_claims=(),
                parked_until=None,
            )
        return found

    world.handoffs.get = answered_meanwhile
    assert not await world.service.expire(handoff.org_id, handoff.id)
    assert world.handoffs.rows[handoff.id].state is HandoffState.ACCEPTED
    assert world.entries("handoff.expired") == []


async def test_when_the_sweeper_gives_the_claim_back_first_the_expiry_still_reports_it_returned() -> None:
    world = World()
    held = await world.claim(ANA, "src/a.py")
    handoff = await world.hand(ANA, to=BEN, claims=(held.claim.id,))
    world.clock.advance(hours=16)
    world.claims.store.lease_ends[session(ANA)] = world.clock.current + dt.timedelta(minutes=10)  # Ana still works
    await world.claims.service.sweep_scope(handoff.org_id, world.claims.store.rows[held.claim.id].scope, SYSTEM)
    assert await world.service.expire(handoff.org_id, handoff.id)
    (entry,) = world.entries("handoff.expired")
    assert (entry.payload["returned_claims"], entry.payload["released_claims"]) == ([str(held.claim.id)], [])
    back = world.claims.store.rows[world.claims.store.rows[held.claim.id].successor_claim_id or uuid.uuid4()]
    assert (back.holder.session_id, back.state) == (session(ANA), ClaimState.GRANTED)


async def test_a_handoff_without_a_project_is_accepted_with_no_receiving_session() -> None:
    world = World()
    world.sessions.sessions.pop(session(ANA))  # a console sender: no session, so no project to take
    handoff = await world.hand(BEN_CONSOLE, to=ANA)
    assert handoff.project_id is None
    accepted = await world.service.accept(ANA, handoff.id, None)
    assert (accepted.state, accepted.accepting_session_id) == (HandoffState.ACCEPTED, None)


async def test_a_receiver_who_parks_on_purpose_keeps_a_section_for_a_later_session_despite_a_live_chat() -> None:
    """ADR 0046: without park, a non-file claim goes to the receiver's live chat; with park it waits for them."""
    world = World()
    world.live(BEN, "mcp:claude-ai")
    section = ClaimSpec(kind=ResourceKind.NAMED, named_kind="section", named_name="market-sizing", project_id=PROJECT)
    held = await world.claims.service.request(ANA, section)
    handoff = await world.hand(ANA, to=BEN, claims=(held.claim.id,))
    with pytest.raises(ValidationFailed):
        await world.service.accept(BEN, handoff.id, session(BEN), park=True)
    accepted = await world.service.accept(BEN, handoff.id, None, park=True)
    successor = world.claims.store.rows[world.claims.store.rows[held.claim.id].successor_claim_id or uuid.uuid4()]
    assert (successor.lease_class, successor.holder.session_id, successor.holder.member_id) == (
        LeaseClass.PARKED,
        None,
        member(BEN),
    )
    assert accepted.accepting_session_id is None
    (entry,) = world.entries("handoff.accepted")
    assert entry.payload["parked_claims"] == [str(successor.id)]
