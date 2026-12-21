"""A member who leaves a team or is deactivated hands their claims over as one accepted handoff (R59.4, UC-22,
claims.md P13): every live claim of theirs in the projects concerned ends ``transferred`` (``member_removed``) to a
successor claim of the receiver with a new token, or parks for the receiver without an eligible session; their
parked claims go too, their waiting requests are withdrawn, and claims in other projects stay theirs."""

import dataclasses
import datetime as dt
import uuid

from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.domain.claims import ClaimState, Holder, LeaseClass, ResourceKind
from packages.server.tests.unit.coordination.builders import ORG, PROJECT, SOURCE
from packages.server.tests.unit.coordination.test_claim_service import BEN, World, principal
from packages.server.tests.unit.coordination.test_handoff_claims import SYSTEM
from packages.server.tests.unit.shared.clock import START

ANA_CODE = principal("ana-code", member="ana")
ANA = ANA_CODE.member_id or uuid.uuid4()
BEN_MEMBER = BEN.member_id or uuid.uuid4()
CAI = principal("cai")
OTHER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-cccccccccccc")


def path_spec(*patterns: str) -> ClaimSpec:
    return ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=patterns)


def named_spec(name: str, project: uuid.UUID = PROJECT) -> ClaimSpec:
    return ClaimSpec(kind=ResourceKind.NAMED, named_kind="deliverable", named_name=name, project_id=project)


async def hand_over(world: World, projects: tuple[uuid.UUID, ...] | None = (PROJECT,)):
    return await world.service.hand_over_member(
        ORG,
        BEN_MEMBER,
        ANA,
        uuid.uuid4(),
        project_ids=projects,
        expires_at=START + dt.timedelta(hours=16),
        attribution=SYSTEM,
    )


async def test_the_members_claims_go_to_the_receivers_session_with_new_tokens_as_member_removed() -> None:
    world = World()
    world.store.add_session(ANA_CODE, "claude-code")
    held = (await world.service.request(BEN, path_spec("src/**"))).claim
    old_token = held.fencing_token or 0

    handover = await hand_over(world)

    (successor,) = handover.claims
    assert successor.holder == Holder(ANA_CODE.session_id, ANA)
    assert (successor.fencing_token or 0) > old_token
    assert successor.state is ClaimState.GRANTED
    old = world.store.rows[held.id]
    assert (old.state, old.successor_claim_id) == (ClaimState.TRANSFERRED, successor.id)
    entries = [e for chain in world.journal_store.entries_by_chain.values() for e in chain]
    transferred = [e for e in entries if e.type == "claim.transferred"]
    assert [entry.payload["reason"] for entry in transferred] == ["member_removed"]
    assert handover.parked == ()


async def test_without_an_eligible_session_the_claims_park_for_the_receiver() -> None:
    world = World()
    await world.service.request(BEN, path_spec("docs/**"))
    handover = await hand_over(world)
    (parked,) = handover.parked
    assert (parked.lease_class, parked.holder) == (LeaseClass.PARKED, Holder(None, ANA))
    assert handover.parked_until == parked.lease_end


async def test_the_members_waiting_requests_are_withdrawn() -> None:
    world = World()
    world.store.add_session(ANA_CODE, "claude-code")
    await world.service.request(CAI, path_spec("src/**"))
    waiting = (await world.service.request(BEN, dataclasses.replace(path_spec("src/a.py"), wait=True))).claim
    assert waiting.state is ClaimState.WAITING

    handover = await hand_over(world)

    assert handover.claims == ()
    assert world.store.rows[waiting.id].state is ClaimState.RELEASED
    assert world.store.rows[waiting.id].ended_reason == "member_removed"


async def test_claims_in_projects_the_handover_does_not_name_stay_with_the_member() -> None:
    world = World()
    world.store.add_session(ANA_CODE, "claude-code")
    elsewhere = (await world.service.request(BEN, named_spec("pricing-brief", OTHER))).claim
    here = (await world.service.request(BEN, named_spec("market-sizing"))).claim

    handover = await hand_over(world)

    assert [claim.resource_key() for claim in handover.claims] == [here.resource_key()]
    assert world.store.rows[elsewhere.id].state is ClaimState.GRANTED


async def test_a_deactivation_names_no_projects_and_takes_the_claims_of_every_project() -> None:
    world = World()
    await world.service.request(BEN, named_spec("pricing-brief", OTHER))
    await world.service.request(BEN, named_spec("market-sizing"))
    handover = await hand_over(world, projects=None)
    assert sorted(str(claim.project_id) for claim in handover.parked) == sorted([str(OTHER), str(PROJECT)])
    assert all(
        claim.state is not ClaimState.GRANTED
        for claim in world.store.rows.values()
        if claim.holder.member_id == BEN_MEMBER
    )
