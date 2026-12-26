"""A handoff's carried claims on accept (claims.md P10: targets, parking), their adoption by the receiver's next
session (P16), their lapse in the sweeper (P7, P8), and connector claims renewed by calls (ADR 0040)."""

import dataclasses
import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from typing import cast

import pytest
from pyfly.container import Provider

from baton_protocol.ids import encode
from baton_server.coordination.application.claims import SESSION_END_BATCH, AdoptingSession, ClaimSpec
from baton_server.coordination.application.revocations import DeviceRevocations
from baton_server.coordination.domain.claims import ClaimState, Holder, LeaseClass, ResourceKind
from baton_server.coordination.domain.events import CarriedClaimsReleased, HolderNotice
from baton_server.coordination.domain.scope import Outcome
from baton_server.identity.domain.events import DeviceRevoked
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from packages.server.tests.unit.coordination.builders import ORG, PROJECT, SOURCE
from packages.server.tests.unit.coordination.test_claim_service import BEN, World, console, principal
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


async def test_carrying_journals_each_claims_handoff_window_and_after_so_its_state_verifies() -> None:
    world = World()
    handoff, (first, second) = await carried(world, path_spec("drafts/**"), named_spec("launch-plan"))

    entries = [entry for chain in world.journal_store.entries_by_chain.values() for entry in chain]
    carries = [entry for entry in entries if entry.type == "claim.carried"]
    assert [entry.subject_id for entry in carries] == [str(first), str(second)]
    for entry in carries:
        row = world.store.rows[uuid.UUID(entry.subject_id)]
        assert entry.payload["handoff"] == str(handoff)
        assert entry.payload["until"] == "2026-12-22T02:00:00.000000Z", "the handoff's expiry, its lease's end"
        assert (entry.payload["after"]["carried_by"], entry.payload["after"]["version"]) == (str(handoff), row.version)
    assert entries[-1].type == "claim.carried", "carrying journals nothing else"


async def test_a_handoff_sent_from_the_console_carries_a_claim_its_members_laptop_session_holds() -> None:
    world = World()
    laptop = (await world.service.request(BEN, path_spec("drafts/**"))).claim.id
    handoff = uuid.uuid4()
    await world.service.carry(console("ben"), [laptop], handoff, START + dt.timedelta(hours=16))
    assert world.store.rows[laptop].carried_by_handoff_id == handoff
    assert world.types()[-1] == "claim.carried"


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


async def test_an_accept_naming_no_session_gives_folder_paths_to_the_cowork_session_working_in_their_source() -> None:
    """D384: an accept that names no session (the CLI without --session, an agent without claims_session, a removed
    member's successor) gives claims that are no git path, all of one source, to the receiver's chat or Cowork session
    working in that source, with the connector lease, though a coding session of theirs is live and more recent."""
    world = World()
    world.store.source_kind = "folder"
    ana_cowork = principal("ana-cowork", member="ana")
    world.store.add_session(ana_cowork, "mcp:cowork", state="idle", source=SOURCE)
    world.clock.advance(minutes=5)
    world.store.add_session(ANA_CODE, "claude_code")
    handoff, claims = await carried(world, path_spec("reports/q4/**"))

    (moved,) = (await accept(world, handoff, claims)).claims

    assert (moved.holder.session_id, moved.lease_class) == (ana_cowork.session_id, LeaseClass.CONNECTOR)


async def test_the_next_coding_session_adopts_after_the_locks_and_keeps_the_hold_of_the_acceptance() -> None:
    """AC-260 (in part: the accept on the chat board): the next coding session holds the parked path, newly fenced."""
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


async def test_a_parked_claim_warns_its_receiver_ten_minutes_before_its_maximum_hold_and_lapses_by_name() -> None:
    """AC-194: a parked claim has no session to hear in, so its receiver's member is warned 10 minutes before its
    maximum hold (the warning job's window) and told when it lapses, both naming the resource."""
    world = World()
    handoff, claims = await carried(world, path_spec("src/api/**"))
    (parked,) = (await accept(world, handoff, claims)).parked
    lapse = parked.lease_end or START
    world.seen.clear()

    warned = await world.service.warn_ending(ORG, lapse - dt.timedelta(minutes=10), dt.timedelta(seconds=30))
    world.clock.current = lapse
    await world.service.sweep_scope(ORG, parked.scope, SYSTEM)

    notices = [fact for fact in world.seen if isinstance(fact, HolderNotice)]
    assert warned == 1
    assert [(n.kind, n.session_id, n.member_id, n.ends_at, n.resource) for n in notices] == [
        ("max_hold_warning", None, ANA_MEMBER, lapse, "src/api/**"),
        ("lapsed", None, ANA_MEMBER, None, "src/api/**"),
    ]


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


async def test_others_read_a_parked_claim_as_parked_for_its_receivers_next_session_in_the_project() -> None:
    """D413, AC-193: the conflict answer names a parked claim with the glossary's word, the receiver's name, the
    project's name and the end, and no pronoun: "parked for Ana Ruiz's next session in Payments, until 16:00"; the
    ``Conflict`` body names the project too, and a claim a session holds names none."""
    from baton_server.coordination.application.bodies import conflict_body
    from baton_server.coordination.application.views import ClaimViews
    from packages.server.tests.unit.coordination.fakes import MemoryItems
    from packages.server.tests.web.support import FakeReferences

    world = World()
    references = FakeReferences()
    references.person(ANA_MEMBER, "Ana Ruiz")
    assert BEN.member_id is not None
    references.person(BEN.member_id, "Ben")
    views = ClaimViews(references, world.store, MemoryItems(), world.clock, projects=world.store)
    handoff, claims = await carried(world, path_spec("src/api/**"))
    (parked,) = (await accept(world, handoff, claims)).parked
    world.store.add_session(ANA_CHAT, "mcp:claude.ai")

    outcome = await views.outcome(ANA_CHAT, await world.claim(ANA_CHAT, "src/api/users.py"))

    assert outcome.outcome == "denied"
    assert outcome.text.startswith(
        "baton: src/api/users.py is parked for Ana Ruiz's next session in Payments, until "
        f"{parked.lease_end:%H:%M} UTC."
    ), outcome.text
    assert [word for word in (" reserved ", " his ", " her ") if word in outcome.text] == [], "no pronoun, D413"
    assert outcome.text.endswith(" Options: wait (you would be 1st) or pick other work."), "it was handed over already"
    (conflict,) = outcome.conflicts
    assert conflict_body(conflict)["parked_project"] == {"id": encode("prj", PROJECT), "name": "Payments"}
    held = await views.outcome(BEN, await world.claim(BEN, "docs/guide.md"))
    other = await views.outcome(ANA_CHAT, await world.claim(ANA_CHAT, "docs/guide.md"))
    assert held.outcome == "granted"
    assert [conflict_body(view)["parked_project"] for view in other.conflicts] == [None]


async def test_a_parked_claim_names_its_project_only_to_a_reader_who_may_see_that_project() -> None:
    """D185 with D413: in a source two projects share, a claim parked in Billing conflicts with a request from
    Payments; the receiver reads "…'s next session in Billing", a reader whose token is limited to Payments reads
    "…'s next session" and its ``Conflict`` body names no project."""
    from baton_server.coordination.application.bodies import conflict_body
    from baton_server.coordination.application.views import ClaimViews
    from packages.server.tests.unit.coordination.fakes import MemoryItems
    from packages.server.tests.web.support import FakeReferences

    billing = uuid.uuid5(uuid.NAMESPACE_URL, "project:billing")
    cai = dataclasses.replace(principal("cai-code", member="cai"), project_ids=frozenset({PROJECT}))
    world = World()
    references = FakeReferences()
    references.person(ANA_MEMBER, "Ana Ruiz")
    views = ClaimViews(references, world.store, MemoryItems(), world.clock, projects=world.store)
    handoff, claims = await carried(world, path_spec("src/api/**"))
    (parked,) = (await accept(world, handoff, claims)).parked
    world.store.rows[parked.id].project_id = billing
    world.store.project_names[billing] = "Billing"
    world.store.add_session(ANA_CHAT, "mcp:claude.ai")
    until = f"until {parked.lease_end:%H:%M} UTC."

    receiver = await views.outcome(ANA_CHAT, await world.claim(ANA_CHAT, "src/api/users.py"))
    other = await views.outcome(cai, await world.claim(cai, "src/api/users.py"))

    assert receiver.text.startswith(
        f"baton: src/api/users.py is parked for Ana Ruiz's next session in Billing, {until}"
    )
    assert [conflict_body(view)["parked_project"] for view in receiver.conflicts] == [
        {"id": encode("prj", billing), "name": "Billing"}
    ]
    assert other.outcome == "denied"
    assert other.text.startswith(f"baton: src/api/users.py is parked for Ana Ruiz's next session, {until}"), other.text
    assert "Billing" not in other.text
    assert [conflict_body(view)["parked_project"] for view in other.conflicts] == [None]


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


BENS_LAPTOP = uuid.uuid5(uuid.NAMESPACE_URL, "device:ben-laptop")


async def carried_by_an_ended_session(world: World, *patterns: str) -> uuid.UUID:
    """Ben proposed a handoff of his claim on ``patterns`` from his laptop, and that session has ended since."""
    _, (claim,) = await carried(world, path_spec(*patterns))
    assert BEN.session_id is not None
    world.store.session_devices[BEN.session_id] = BENS_LAPTOP
    world.store.ended_sessions.add(BEN.session_id)
    return claim


@pytest.mark.parametrize("lost", [False, True])
async def test_revoking_a_device_releases_the_claims_its_ended_sessions_handoffs_carry(lost: bool) -> None:
    """AC-389 (in part: Raj granted, the handoff kept with its run and context, Cara's accept): Revoking a device
    releases the claims a pending handoff carries."""
    world = World()
    claim = await carried_by_an_ended_session(world, "src/api/**")
    handoff = world.store.rows[claim].carried_by_handoff_id

    released = await world.service.release_carried_of_device(ORG, BENS_LAPTOP, lost=lost, attribution=SYSTEM)

    assert released == 1
    row = world.store.rows[claim]
    assert (row.state, row.ended_reason) == (ClaimState.RELEASED, "device_lost"), "for either reason (events.md)"
    entries = [entry for chain in world.journal_store.entries_by_chain.values() for entry in chain]
    (entry,) = [entry for entry in entries if entry.type == "claim.released"]
    assert (entry.payload["reason"], entry.payload["device"], entry.payload["handoff"]) == (
        "device_lost",
        str(BENS_LAPTOP),
        str(handoff),
    )


async def test_a_request_waiting_behind_a_carried_claim_is_granted_once_its_device_is_revoked() -> None:
    world = World()
    claim = await carried_by_an_ended_session(world, "src/api/**")
    world.store.add_session(ANA_CODE, "claude-code")
    waiter = await world.service.request(ANA_CODE, dataclasses.replace(path_spec("src/api/users.py"), wait=True))
    assert waiter.outcome is Outcome.QUEUE

    await world.service.release_carried_of_device(ORG, BENS_LAPTOP, lost=False, attribution=SYSTEM)

    assert world.store.rows[claim].state is ClaimState.RELEASED
    assert world.store.rows[waiter.claim.id].state is ClaimState.GRANTED


async def test_revoking_a_device_leaves_the_claims_carried_for_another_devices_sessions() -> None:
    world = World()
    claim = await carried_by_an_ended_session(world, "src/api/**")

    released = await world.service.release_carried_of_device(
        ORG, uuid.uuid5(uuid.NAMESPACE_URL, "device:ben-desktop"), lost=False, attribution=SYSTEM
    )

    assert released == 0
    row = world.store.rows[claim]
    assert (row.state, row.carried_by_handoff_id is not None) == (ClaimState.GRANTED, True)


async def test_revoking_a_device_leaves_a_carried_item_lock_with_its_member() -> None:
    world = World()
    lock = await world.service.lock_item(BEN, item_id=uuid.uuid4(), project_id=PROJECT, branch=None)
    await world.service.carry(BEN, [lock.claim.id], uuid.uuid4(), START + dt.timedelta(hours=16))
    assert BEN.session_id is not None
    world.store.session_devices[BEN.session_id] = BENS_LAPTOP  # the lock names the session that started the item

    released = await world.service.release_carried_of_device(ORG, BENS_LAPTOP, lost=False, attribution=SYSTEM)

    assert (released, world.store.rows[lock.claim.id].state) == (0, ClaimState.GRANTED), "member-bound (P12)"


async def test_a_lost_device_releases_its_carried_claims_as_lost_by_baton_itself_and_counts_them() -> None:
    """AC-389 (in part: Raj granted, the handoff kept with its run and context, Cara's accept): A lost device releases
    carried claims."""
    world = World()
    claim = await carried_by_an_ended_session(world, "src/api/**")
    fact = DeviceRevoked(org_id=ORG, device_id=BENS_LAPTOP, lost=True)

    await DeviceRevocations(world.service).on_device_revoked(fact)

    assert world.store.rows[claim].ended_reason == "device_lost"
    entries = [entry for chain in world.journal_store.entries_by_chain.values() for entry in chain]
    (released,) = [entry for entry in entries if entry.type == "claim.released"]
    assert released.attribution.trust is TrustLevel.SYSTEM
    assert [fact.lost for fact in world.seen if isinstance(fact, CarriedClaimsReleased)] == [True]  # its words
    assert fact.ended.claims_released == 1, "device.revoked counts it (events.md)"


async def test_the_release_tells_each_handoff_which_of_its_claims_went_and_why() -> None:
    world = World()
    _, (first, second) = await carried(world, path_spec("src/api/**"), path_spec("docs/**"))
    assert BEN.session_id is not None
    world.store.session_devices[BEN.session_id] = BENS_LAPTOP
    world.store.ended_sessions.add(BEN.session_id)
    handoff = world.store.rows[first].carried_by_handoff_id

    await world.service.release_carried_of_device(ORG, BENS_LAPTOP, lost=True, attribution=SYSTEM)

    told = [fact for fact in world.seen if isinstance(fact, CarriedClaimsReleased)]
    assert [(f.handoff_id, set(f.claim_ids), set(f.resources), f.reason, f.device_id, f.lost) for f in told] == [
        (handoff, {first, second}, {"src/api/**", "docs/**"}, "device_lost", BENS_LAPTOP, True)
    ]


async def test_the_devices_listener_leaves_a_live_sessions_carried_claims_to_that_sessions_end() -> None:
    """Whichever listener of device.revoked runs first, a live session's claims end in its own session end, so
    session.ended counts them all (ADR 0035: the same revocation journals the same counts)."""
    world = World()
    _, (claim,) = await carried(world, path_spec("src/api/**"))
    assert BEN.session_id is not None
    world.store.session_devices[BEN.session_id] = BENS_LAPTOP  # Ben's session is still live

    released = await world.service.release_carried_of_device(ORG, BENS_LAPTOP, lost=False, attribution=SYSTEM)

    row = world.store.rows[claim]
    assert (released, row.state, row.carried_by_handoff_id is not None) == (0, ClaimState.GRANTED, True)


BENS_TOKEN = uuid.uuid5(uuid.NAMESPACE_URL, "token:ben-session")


async def end_by_revocation(
    world: World, *, device: uuid.UUID | None = None, token: uuid.UUID | None = None
) -> tuple[int, int]:
    """Ben's session ends because its device or its token was revoked; a device revoked but not lost ends its
    sessions ``token_revoked``, as execution ends them, so only ``device`` may decide the claims' reason."""
    assert BEN.session_id is not None
    return await world.service.end_session(
        ORG, BEN.session_id, reason="token_revoked", attribution=SYSTEM, device_id=device, token_id=token
    )


def released_entries(world: World) -> dict[str, dict[str, object]]:
    """Each released claim's entry, without its ``after`` (the claim's verified state)."""
    entries = [entry for chain in world.journal_store.entries_by_chain.values() for entry in chain]
    return {
        entry.subject_id: {key: value for key, value in entry.payload.items() if key != "after"}
        for entry in entries
        if entry.type == "claim.released"
    }


async def test_a_revoked_devices_session_releases_every_claim_it_holds_carried_ones_too_as_device_lost() -> None:
    world = World()
    handoff, (carried_claim,) = await carried(world, path_spec("src/api/**"))
    kept = (await world.service.request(BEN, named_spec("q4-report"))).claim.id

    ended = await end_by_revocation(world, device=BENS_LAPTOP)

    assert ended == (2, 0)
    rows = {claim: world.store.rows[claim] for claim in (carried_claim, kept)}
    assert {claim: (row.state, row.ended_reason, row.carried_by_handoff_id) for claim, row in rows.items()} == {
        carried_claim: (ClaimState.RELEASED, "device_lost", None),
        kept: (ClaimState.RELEASED, "device_lost", None),
    }, "a revocation never ends a claim session_end (ADR 0052 decision 1)"
    assert released_entries(world) == {
        str(carried_claim): {"reason": "device_lost", "device": str(BENS_LAPTOP), "handoff": str(handoff)},
        str(kept): {"reason": "device_lost", "device": str(BENS_LAPTOP)},
    }
    (told,) = [fact for fact in world.seen if isinstance(fact, CarriedClaimsReleased)]
    assert (told.handoff_id, told.claim_ids, told.resources, told.reason, told.device_id, told.token_id) == (
        handoff,
        (carried_claim,),
        ("src/api/**",),
        "device_lost",
        BENS_LAPTOP,
        None,
    )


@pytest.mark.parametrize(("reason", "lost"), [("token_revoked", False), ("device_lost", True)])
async def test_the_handoff_hears_whether_the_device_was_reported_lost_from_its_sessions_end_reason(
    reason: str, lost: bool
) -> None:
    """Execution ends a lost device's sessions ``device_lost`` and a revoked one's ``token_revoked``."""
    world = World()
    await carried(world, path_spec("src/api/**"))
    assert BEN.session_id is not None

    await world.service.end_session(ORG, BEN.session_id, reason=reason, attribution=SYSTEM, device_id=BENS_LAPTOP)

    (told,) = [fact for fact in world.seen if isinstance(fact, CarriedClaimsReleased)]
    assert (told.reason, told.lost) == ("device_lost", lost)


async def test_a_revoked_tokens_session_releases_its_claims_as_token_revoked_naming_the_token() -> None:
    world = World()
    handoff, (claim,) = await carried(world, path_spec("src/api/**"))

    await end_by_revocation(world, token=BENS_TOKEN)

    assert (world.store.rows[claim].state, world.store.rows[claim].ended_reason) == (
        ClaimState.RELEASED,
        "token_revoked",
    )
    assert released_entries(world) == {
        str(claim): {"reason": "token_revoked", "token": str(BENS_TOKEN), "handoff": str(handoff)}
    }
    (told,) = [fact for fact in world.seen if isinstance(fact, CarriedClaimsReleased)]
    assert (told.reason, told.device_id, told.token_id) == ("token_revoked", None, BENS_TOKEN)


async def test_a_session_ended_by_a_revocation_of_many_tokens_still_releases_its_carried_claims() -> None:
    """A copied device token revokes its whole family, so no one token is named (C-BE-11)."""
    world = World()
    handoff, (claim,) = await carried(world, path_spec("src/api/**"))

    await end_by_revocation(world)

    assert world.store.rows[claim].state is ClaimState.RELEASED
    assert released_entries(world) == {str(claim): {"reason": "token_revoked", "handoff": str(handoff)}}


async def test_a_revocation_of_the_receivers_session_leaves_her_parked_claims_and_her_item_lock() -> None:
    world = World()
    world.store.add_session(ANA_CODE, "claude_code", state="stale")  # not eligible, so Ben's claims park for Ana
    handoff, claims = await carried(world, path_spec("src/**"))
    (parked,) = (await accept(world, handoff, claims)).parked
    lock = (await world.service.lock_item(ANA_CODE, item_id=uuid.uuid4(), project_id=PROJECT, branch=None)).claim.id
    assert ANA_CODE.session_id is not None

    ended = await world.service.end_session(
        ORG, ANA_CODE.session_id, reason="device_lost", attribution=SYSTEM, device_id=BENS_LAPTOP
    )

    assert ended == (0, 0)
    assert (world.store.rows[parked.id].state, world.store.rows[parked.id].lease_class) == (
        ClaimState.GRANTED,
        LeaseClass.PARKED,
    ), "a parked claim is the member's and has no session (R35.13)"
    assert world.store.rows[lock].state is ClaimState.GRANTED, "an item lock is the member's (P12)"


async def test_a_handoff_whose_claims_span_two_batches_hears_once_after_the_last_batch() -> None:
    world = World()
    chapters = [named_spec(f"chapter-{n:02}") for n in range(SESSION_END_BATCH + 1)]
    handoff, claims = await carried(world, *chapters)
    locks_when_told: list[int] = []

    async def told(fact: CarriedClaimsReleased) -> None:
        locks_when_told.append(len(world.store.locked))

    world.facts.subscribe(CarriedClaimsReleased, told)
    locks_before = len(world.store.locked)

    released, _ = await end_by_revocation(world, device=BENS_LAPTOP)

    assert released == SESSION_END_BATCH + 1
    facts = [fact for fact in world.seen if isinstance(fact, CarriedClaimsReleased)]
    assert [(fact.handoff_id, sorted(fact.claim_ids)) for fact in facts] == [(handoff, sorted(claims))]
    assert locks_when_told == [locks_before + 2], "told once both batches hold their scopes (D366)"


async def test_a_scope_a_revoked_session_gains_while_its_scopes_are_locked_is_locked_before_the_rows() -> None:
    """A claim that commits while the revocation waits for its first scope locks, in a scope it has not read: the
    revocation reads the scopes again once it holds them and locks the new one too, before any session row, so its
    check under the row locks passes without starting the unit again."""
    assert BEN.session_id is not None
    world = World()
    held = await world.service.request(BEN, path_spec("drafts/**"))
    sessions = [BEN.session_id]
    gained: list[str] = []
    opening = world.store.open

    async def a_claim_commits_meanwhile(org_id: uuid.UUID, scopes: Sequence[str]) -> Mapping[str, object]:
        found = await opening(org_id, scopes)
        if not gained:
            gained.append("")  # once: the claim below opens its own scope through here
            gained[0] = (await world.service.request(BEN, named_spec("launch-plan"))).claim.scope
        return found

    world.store.open = a_claim_commits_meanwhile  # type: ignore[method-assign]
    locked = await world.service.lock_scopes_of_sessions(ORG, sessions)
    await world.service.confirm_scopes_of_sessions(ORG, sessions, locked)  # nothing left to start again for

    assert locked == {held.claim.scope, gained[0]}


async def test_a_scope_a_revoked_session_gained_after_the_first_locks_makes_the_revocation_start_again() -> None:
    """D513: a revocation locks its sessions' scopes before their rows, then reads the scopes again under the row
    locks. A claim that committed in between, in a scope it has not locked, makes the unit start again rather than
    lock that scope after the rows; the retry's first locks take it."""
    from baton_server.shared.persistence.retryable import SerializationFailure

    assert BEN.session_id is not None
    world = World()
    held = await world.service.request(BEN, path_spec("drafts/**"))
    sessions = [BEN.session_id]

    locked = await world.service.lock_scopes_of_sessions(ORG, sessions)
    await world.service.confirm_scopes_of_sessions(ORG, sessions, locked)  # nothing new under the row locks

    gained = await world.service.request(BEN, named_spec("launch-plan"))
    locks_before = len(world.store.locked)
    with pytest.raises(SerializationFailure):
        await world.service.confirm_scopes_of_sessions(ORG, sessions, locked)

    assert locked == {held.claim.scope}
    assert len(world.store.locked) == locks_before, "the check locks nothing, so never a scope after the rows"
    assert await world.service.lock_scopes_of_sessions(ORG, sessions) == {held.claim.scope, gained.claim.scope}
