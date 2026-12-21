"""A handoff's carried claims on accept (claims.md P10: targets, parking), their adoption by the receiver's next
session (P16), their lapse in the sweeper (P7, P8), and connector claims renewed by calls (ADR 0040)."""

import dataclasses
import datetime as dt
import uuid
from typing import cast

from pyfly.container import Provider

from baton_server.coordination.application.claims import AdoptingSession, ClaimSpec
from baton_server.coordination.domain.claims import ClaimState, Holder, LeaseClass, ResourceKind
from baton_server.coordination.domain.scope import Outcome
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel
from packages.server.tests.unit.coordination.builders import ORG, PROJECT, SOURCE
from packages.server.tests.unit.coordination.test_claim_service import BEN, World, principal
from packages.server.tests.unit.shared.clock import START

ANA_CODE = principal("ana-code", member="ana")
ANA_CHAT = principal("ana-chat", member="ana")
ANA_MEMBER = ANA_CODE.member_id or uuid.uuid4()
SYSTEM = Attribution.system(ORG)


async def carried(world: World, *specs: ClaimSpec) -> tuple[uuid.UUID, list[uuid.UUID]]:
    handoff = uuid.uuid4()
    claims = [(await world.service.request(BEN, spec)).claim.id for spec in specs]
    await world.service.carry(BEN, claims, handoff, START + dt.timedelta(hours=16))
    return handoff, claims


def path_spec(*patterns: str) -> ClaimSpec:
    return ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=patterns)


def named_spec(name: str) -> ClaimSpec:
    return ClaimSpec(kind=ResourceKind.NAMED, named_kind="deliverable", named_name=name, project_id=PROJECT)


async def accept(world: World, handoff: uuid.UUID, claims: list[uuid.UUID], *, calling: uuid.UUID | None = None):
    return await world.service.accept(
        ORG,
        claims,
        handoff,
        member_id=ANA_MEMBER,
        project_id=PROJECT,
        calling_session_id=calling,
        named_session_id=None,
        sender_session_id=BEN.session_id,
        attribution=SYSTEM,
    )


async def test_without_an_eligible_coding_session_the_claims_park_for_the_receiver_with_new_tokens() -> None:
    world = World()
    handoff, (path_claim,) = await carried(world, path_spec("src/**"))
    old_token = world.store.rows[path_claim].fencing_token or 0
    acceptance = await accept(world, handoff, [path_claim])
    (parked,) = acceptance.parked
    assert parked.lease_class is LeaseClass.PARKED
    assert parked.holder == Holder(None, ANA_MEMBER)
    assert (parked.fencing_token or 0) > old_token
    assert parked.lease_end == START + world.store.policy.max_hold
    assert acceptance.parked_until == parked.lease_end
    assert acceptance.accepting_session_id is None
    assert world.store.rows[path_claim].state is ClaimState.TRANSFERRED
    assert "claim.parked" in world.types()


async def test_a_parked_claim_denies_the_receivers_own_chat_session() -> None:
    world = World()
    handoff, claims = await carried(world, path_spec("src/**"))
    await accept(world, handoff, claims)
    world.store.add_session(ANA_CHAT, "mcp:claude.ai")
    attempt = await world.claim(ANA_CHAT, "src/a.py")
    assert attempt.outcome is Outcome.DENY


async def test_git_paths_and_other_claims_go_to_their_own_targets() -> None:
    world = World()
    world.store.add_session(ANA_CODE, "claude_code")
    world.clock.advance(seconds=5)
    world.store.add_session(ANA_CHAT, "mcp:claude.ai")
    handoff, (path_claim, named_claim) = await carried(world, path_spec("src/**"), named_spec("q4-report"))
    acceptance = await accept(world, handoff, [path_claim, named_claim], calling=ANA_CHAT.session_id)
    by_kind = {claim.kind: claim for claim in acceptance.claims}
    assert by_kind[ResourceKind.PATH].holder.session_id == ANA_CODE.session_id
    assert by_kind[ResourceKind.PATH].lease_class is LeaseClass.SESSION
    assert by_kind[ResourceKind.NAMED].holder.session_id == ANA_CHAT.session_id
    assert by_kind[ResourceKind.NAMED].lease_class is LeaseClass.CONNECTOR
    assert acceptance.accepting_session_id == ANA_CHAT.session_id


async def test_the_next_coding_session_adopts_after_the_locks_and_keeps_the_hold_of_the_acceptance() -> None:
    world = World()
    handoff, claims = await carried(world, path_spec("src/**"))
    (parked,) = (await accept(world, handoff, claims)).parked
    world.clock.advance(hours=2)
    order: list[str] = []

    async def start(at: dt.datetime) -> None:
        order.append(f"start after {len(world.store.locked)} locks at {at.isoformat()}")
        world.store.add_session(ANA_CODE, "claude_code")

    adoption = await world.service.adopt_parked(
        ORG,
        ANA_MEMBER,
        PROJECT,
        AdoptingSession(ANA_CODE.session_id or uuid.uuid4(), "claude_code", SOURCE),
        attribution=SYSTEM,
        start=start,
    )
    (adopted,) = adoption.claims
    locks_before_start = int(order[0].split()[2])
    assert world.store.locked[-2:] == [[f"park:{ANA_MEMBER}:{PROJECT}"], [parked.scope]]
    assert locks_before_start == len(world.store.locked)
    assert adopted.holder.session_id == ANA_CODE.session_id
    assert adopted.hold_until == parked.lease_end
    assert (adopted.fencing_token or 0) > (parked.fencing_token or 0)
    assert world.store.rows[parked.id].state is ClaimState.TRANSFERRED
    assert world.types()[-1] == "handoff.claims_adopted"


async def test_a_chat_session_adopts_only_the_parked_claims_that_are_not_git_paths() -> None:
    world = World()
    handoff, claims = await carried(world, path_spec("src/**"), named_spec("q4-report"))
    await accept(world, handoff, claims)
    world.store.add_session(ANA_CHAT, "mcp:cowork")
    adoption = await world.service.adopt_parked(
        ORG,
        ANA_MEMBER,
        PROJECT,
        AdoptingSession(ANA_CHAT.session_id or uuid.uuid4(), "mcp:cowork", None),
        attribution=SYSTEM,
    )
    assert [claim.kind for claim in adoption.claims] == [ResourceKind.NAMED]
    assert adoption.claims[0].lease_class is LeaseClass.CONNECTOR
    still_parked = await world.store.parked_of(ORG, ANA_MEMBER, PROJECT)
    assert [claim.kind for claim in still_parked] == [ResourceKind.PATH]


async def test_an_unadopted_parked_claim_lapses_and_its_first_waiter_is_granted() -> None:
    world = World()
    handoff, claims = await carried(world, path_spec("src/**"))
    (parked,) = (await accept(world, handoff, claims)).parked
    lapse = parked.lease_end or START
    world.clock.current = lapse - dt.timedelta(minutes=5)
    waiter = await world.claim(principal("cai"), "src/a.py", wait=True)
    assert waiter.outcome is Outcome.QUEUE
    world.clock.current = lapse + dt.timedelta(seconds=1)
    for scope in await world.service.due_scopes(ORG, 500):
        await world.service.sweep_scope(ORG, scope, SYSTEM)
    assert world.store.rows[parked.id].state is ClaimState.EXPIRED
    assert world.store.rows[parked.id].ended_reason == "handoff_window"
    assert world.store.rows[waiter.claim.id].state is ClaimState.GRANTED


async def test_a_connector_sessions_calls_renew_its_non_file_claims_at_half_life() -> None:
    world = World()
    chat = principal("ben-chat", member="ben")
    chat = chat.__class__(**{**{f: getattr(chat, f) for f in chat.__slots__}, "device_label": DeviceLabel.CONNECTOR})
    granted = await world.service.request(chat, named_spec("deck"))
    assert granted.claim.lease_class is LeaseClass.CONNECTOR
    assert granted.claim.lease_end == START + dt.timedelta(minutes=60)
    world.clock.advance(minutes=20)
    assert await world.service.renew_connector_claims(ORG, chat.session_id or uuid.uuid4(), SYSTEM) == 0
    world.clock.advance(minutes=15)
    assert await world.service.renew_connector_claims(ORG, chat.session_id or uuid.uuid4(), SYSTEM) == 1
    assert world.store.rows[granted.claim.id].lease_end == world.clock.current + dt.timedelta(minutes=60)
    assert await world.service.connector_lease_end(
        ORG, chat.session_id or uuid.uuid4()
    ) == world.clock.current + dt.timedelta(minutes=60)
    assert world.types()[-1] == "claim.renewed"


async def returned(world: World, handoff: uuid.UUID, claims: list[uuid.UUID], *, expired: bool = False):
    return await world.service.return_to_sender(ORG, claims, handoff, expired=expired, attribution=SYSTEM)


async def test_a_return_gives_the_claim_back_while_the_senders_session_is_live_and_releases_it_once_ended() -> None:
    world = World()
    handoff, (claim,) = await carried(world, path_spec("src/a.py"))
    old = world.store.rows[claim].fencing_token or 0
    (back,) = await returned(world, handoff, [claim])
    assert (back.holder.session_id, back.state) == (BEN.session_id, ClaimState.GRANTED)
    assert (back.fencing_token or 0) > old
    assert world.store.rows[claim].ended_reason == "returned"

    world = World()
    handoff, (claim,) = await carried(world, path_spec("src/a.py"))
    assert BEN.session_id is not None
    world.store.ended_sessions.add(BEN.session_id)
    assert await returned(world, handoff, [claim]) == []
    assert world.store.rows[claim].state is ClaimState.RELEASED, "the session ended after the carry: released"


async def test_a_return_at_the_window_end_expires_the_claim_of_a_sender_whose_lease_ran_out() -> None:
    world = World()
    handoff, (claim,) = await carried(world, path_spec("src/a.py"))
    world.clock.advance(minutes=30)  # the sender's 10-minute session lease ran out; the carry kept the claim
    assert await returned(world, handoff, [claim], expired=True) == []
    assert (world.store.rows[claim].state, world.store.rows[claim].ended_reason) == (
        ClaimState.EXPIRED,
        "handoff_window",
    )


async def test_a_carried_item_lock_goes_back_to_the_senders_member_even_without_a_session() -> None:
    world = World()
    item = uuid.uuid4()
    lock = await world.service.lock_item(BEN, item_id=item, project_id=PROJECT, branch=None)
    handoff = uuid.uuid4()
    await world.service.carry(BEN, [lock.claim.id], handoff, START + dt.timedelta(hours=16))
    assert BEN.session_id is not None
    world.store.ended_sessions.add(BEN.session_id)
    (back,) = await returned(world, handoff, [lock.claim.id])
    assert (back.lease_class, back.holder.member_id) == (LeaseClass.MEMBER, BEN.member_id)
    assert (back.fencing_token or 0) > (lock.claim.fencing_token or 0)


async def test_a_carried_connector_claim_is_not_renewed_by_its_sender_and_returns_with_a_fresh_connector_lease() -> (
    None
):
    world = World()
    chat = principal("ben-chat", member="ben")
    chat = chat.__class__(**{**{f: getattr(chat, f) for f in chat.__slots__}, "device_label": DeviceLabel.CONNECTOR})
    world.store.add_session(chat, "mcp:claude-desktop")
    granted = await world.service.request(chat, named_spec("deck"))
    handoff = uuid.uuid4()
    await world.service.carry(chat, [granted.claim.id], handoff, START + dt.timedelta(hours=16))
    world.clock.advance(minutes=40)
    assert chat.session_id is not None
    assert await world.service.renew_connector_claims(ORG, chat.session_id, SYSTEM) == 0, "carried: not renewed"
    world.store.stale_sessions.add(chat.session_id)  # stale for presence, its connector claims stay
    (back,) = await returned(world, handoff, [granted.claim.id])
    assert back.lease_class is LeaseClass.CONNECTOR
    assert back.lease_end == world.clock.current + dt.timedelta(minutes=60)


async def test_the_api_renders_a_handoffs_claims_in_any_state_and_skips_unknown_ids() -> None:
    from baton_server.coordination.application.api import CoordinationApi
    from baton_server.coordination.application.views import ClaimViews
    from packages.server.tests.unit.coordination.fakes import MemoryItems
    from packages.server.tests.web.support import FakeReferences

    world = World()
    references = FakeReferences()
    assert BEN.member_id is not None
    references.person(BEN.member_id, "Ben")
    views = ClaimViews(references, world.store, MemoryItems(), world.clock)

    class Views:
        def get(self) -> ClaimViews:
            return views

    api = CoordinationApi(world.service, world.store, world.clock, views=cast("Provider[ClaimViews]", Views()))
    handoff, (claim,) = await carried(world, path_spec("src/api/**"))
    await accept(world, handoff, [claim])
    bodies = await api.claim_bodies(BEN, [claim, uuid.uuid4()])
    assert list(bodies) == [claim]
    assert bodies[claim]["state"] == "transferred"
    assert bodies[claim]["holder"]["member"]["display_name"] == "Ben"
    assert references.reads == 1, "one batch read of the references for every claim"


async def test_at_the_window_end_the_sweeper_gives_a_carried_claim_back_to_its_live_sender_ahead_of_waiters() -> None:
    world = World()
    _, (claim,) = await carried(world, path_spec("src/a.py"))
    world.clock.advance(hours=15, minutes=50)
    assert BEN.session_id is not None
    world.store.lease_ends[BEN.session_id] = world.clock.current + dt.timedelta(minutes=30)  # Ben keeps working
    waiter = await world.service.request(ANA_CODE, dataclasses.replace(path_spec("src/a.py"), wait=True))
    world.clock.advance(minutes=10)  # the window ends; the handoff's expiry has not run yet
    await world.service.sweep_scope(ORG, world.store.rows[claim].scope, SYSTEM)
    old = world.store.rows[claim]
    assert (old.state, old.ended_reason) == (ClaimState.TRANSFERRED, "returned"), "R35.7, not expired"
    back = world.store.rows[old.successor_claim_id or uuid.uuid4()]
    assert (back.holder.session_id, back.state) == (BEN.session_id, ClaimState.GRANTED)
    assert world.store.rows[waiter.claim.id].state is ClaimState.WAITING, "the waiter keeps waiting behind Ben"


async def test_a_request_at_the_window_end_sees_the_claim_that_went_back_to_its_live_sender() -> None:
    world = World()
    _, (claim,) = await carried(world, path_spec("src/a.py"))
    world.clock.advance(hours=16)
    assert BEN.session_id is not None
    world.store.lease_ends[BEN.session_id] = world.clock.current + dt.timedelta(minutes=10)
    world.store.add_session(ANA_CODE, "claude-code")
    denied = await world.service.request(ANA_CODE, path_spec("src/a.py"))
    assert denied.outcome is Outcome.DENY, "the request is decided on the returned claim, never past it"
    assert world.store.rows[claim].ended_reason == "returned"
