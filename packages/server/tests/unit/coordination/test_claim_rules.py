"""The claim aggregate's own rules, with no service around it: which states end a claim, what a lapsed claim has
left, why a due claim ends, which claims overlap or cover each other, and the transitions it refuses."""

import dataclasses
import datetime as dt
import uuid

import pytest

from baton_server.coordination.domain.claims import (
    Claim,
    ClaimState,
    Holder,
    LeaseClass,
    Mode,
    ResourceKind,
)
from baton_server.coordination.domain.resources import Overlap
from baton_server.shared.kernel.errors import TransitionNotAllowed
from packages.server.tests.unit.coordination.builders import ORG, START, path_claim, session

ANA = session("ana")
BEN = session("ben")
OTHER_SOURCE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000501f")
MINUTE = dt.timedelta(minutes=1)


def document(holder: Holder, uri: str, *, part: str | None = None) -> Claim:
    return Claim(
        org_id=ORG,
        id=uuid.uuid4(),
        kind=ResourceKind.DOC_PART if part is not None else ResourceKind.DOC,
        scope="doc:drive",
        lease_class=LeaseClass.SESSION,
        holder=holder,
        mode=Mode.EXCLUSIVE,
        state=ClaimState.GRANTED,
        requested_at=START,
        doc_uri=uri,
        part_scheme="heading" if part is not None else None,
        part_value=part,
        session_lease_end=START + 10 * MINUTE,
        hold_until=START + dt.timedelta(hours=8),
    )


def member_lock(lease_end: dt.datetime) -> Claim:
    lock = path_claim(Holder(None, ANA.member_id), "src/api/**")
    lock.lease_class = LeaseClass.MEMBER
    lock.lease_end = lease_end
    return lock


def test_only_a_waiting_or_a_granted_claim_is_still_open() -> None:
    assert {state for state in ClaimState if not state.terminal} == {ClaimState.WAITING, ClaimState.GRANTED}


def test_a_lapsed_claim_has_no_seconds_left_and_a_live_one_counts_down_to_its_lease_end() -> None:
    claim = path_claim(ANA, "src/api/**", lease=10 * MINUTE)
    assert claim.seconds_remaining(START + 4 * MINUTE) == 360
    assert claim.seconds_remaining(START + 15 * MINUTE) == 0


def test_a_hold_that_ends_with_the_session_lease_is_due_for_the_maximum_hold() -> None:
    held_to_the_end = path_claim(ANA, "src/api/**", lease=dt.timedelta(hours=8))
    assert held_to_the_end.hold_until == held_to_the_end.session_lease_end
    assert held_to_the_end.due_reason(START + dt.timedelta(hours=8)) == "max_hold"
    lapsed_first = path_claim(ANA, "src/api/**", lease=10 * MINUTE)
    assert lapsed_first.due_reason(START + 10 * MINUTE) == "lease"


def test_path_claims_on_the_same_pattern_in_two_sources_never_overlap() -> None:
    mine = path_claim(ANA, "src/api/**")
    theirs = path_claim(BEN, "src/api/**")
    assert mine.overlap_with(theirs) is Overlap.CERTAIN
    theirs.source_id = OTHER_SOURCE
    assert mine.overlap_with(theirs) is Overlap.NONE
    assert not mine.conflicts_with(theirs)


def test_a_document_overlaps_no_part_of_another_document_whose_name_starts_with_its_own() -> None:
    report = document(ANA, "drive:lib/report")
    assert report.overlap_with(document(BEN, "drive:lib/report-2", part="Summary")) is Overlap.NONE
    folder = document(ANA, "drive:lib/")
    assert folder.overlap_with(document(BEN, "drive:lib/report-2", part="Summary")) is Overlap.CERTAIN


def test_a_claim_on_a_branch_covers_a_claim_on_that_branch_and_not_on_another() -> None:
    on_main = path_claim(ANA, "src/**", branch="main")
    assert on_main.covers_claim(path_claim(ANA, "src/api/users.py", branch="main"))
    assert not on_main.covers_claim(path_claim(ANA, "src/api/users.py", branch="dev"))


def test_parking_refuses_a_successor_that_a_session_holds() -> None:
    claim = path_claim(ANA, "src/api/**")
    successor = claim.successor_for(claim_id=uuid.uuid4(), holder=BEN, lease_class=LeaseClass.PARKED, now=START)
    with pytest.raises(TransitionNotAllowed):
        successor.park(token=7, now=START, lease_end=START + dt.timedelta(hours=1), handoff_id=uuid.uuid4())
    assert successor.state is ClaimState.WAITING
    assert successor.fencing_token is None


def test_only_a_shared_claim_upgrades_to_exclusive() -> None:
    exclusive = path_claim(ANA, "src/api/**", mode=Mode.EXCLUSIVE)
    token = exclusive.fencing_token
    with pytest.raises(TransitionNotAllowed):
        exclusive.upgrade(token=500)
    assert exclusive.fencing_token == token
    shared = path_claim(ANA, "src/api/**", mode=Mode.SHARED)
    shared.upgrade(token=501)
    assert (shared.mode, shared.fencing_token) == (Mode.EXCLUSIVE, 501)


def test_a_lock_past_its_lease_end_is_never_renewed() -> None:
    lapsed = member_lock(START - MINUTE)
    with pytest.raises(TransitionNotAllowed):
        lapsed.renew_lock(now=START, lock_time=dt.timedelta(hours=2))
    assert lapsed.lease_end == START - MINUTE
    live = member_lock(START + MINUTE)
    live.renew_lock(now=START, lock_time=dt.timedelta(hours=2))
    assert live.lease_end == START + dt.timedelta(hours=2)


def test_a_lock_a_service_account_took_without_a_member_is_the_same_holder_as_another_of_its_sessions() -> None:
    robot = uuid.uuid4()
    lock = dataclasses.replace(member_lock(START + MINUTE), holder=Holder(None, None, robot))
    assert lock.same_holder(Holder(uuid.uuid4(), None, robot))


@pytest.mark.parametrize(
    ("taken_by", "caller"),
    [
        ("robot", Holder(uuid.uuid4(), ANA.member_id, uuid.uuid5(uuid.NAMESPACE_URL, "service-account:robot"))),
        (None, Holder(uuid.uuid4(), None, None)),
    ],
    ids=["the account's session for a person", "a lock no account took"],
)
def test_a_service_accounts_lock_is_not_held_by(taken_by: str | None, caller: Holder) -> None:
    account = uuid.uuid5(uuid.NAMESPACE_URL, f"service-account:{taken_by}") if taken_by else None
    lock = dataclasses.replace(member_lock(START + MINUTE), holder=Holder(None, None, account))
    assert not lock.same_holder(caller)


def test_an_item_lock_taken_by_one_service_account_is_not_held_by_another() -> None:
    robot, other_robot = uuid.uuid4(), uuid.uuid4()
    lock = dataclasses.replace(member_lock(START + MINUTE), holder=Holder(uuid.uuid4(), None, robot))
    assert not lock.same_holder(Holder(uuid.uuid4(), None, other_robot))
