"""Lease classes beyond the session: parked claims after an accepted handoff (ADR 0029) and connector claims of chat
sessions (ADR 0040), and the verified fields every claim entry carries (ADR 0035)."""

import dataclasses
import datetime as dt
import uuid

from baton_server.coordination.domain.claims import ClaimState, Holder, LeaseClass
from baton_server.coordination.domain.policy import CoordinationPolicy
from baton_server.coordination.domain.scope import Outcome, decide_request, due
from packages.server.tests.unit.coordination.builders import START, path_claim, request, session

ANA = session("ana")
BEN = session("ben")
BEN_LAPTOP = session("ben-laptop", member="ben")
HANDOFF = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0ff")
POLICY = CoordinationPolicy()
HOUR = dt.timedelta(hours=1)


def parked_for(member: Holder, lease_end: dt.datetime) -> object:
    claim = path_claim(ANA, "src/api/**")
    successor = claim.successor_for(
        claim_id=uuid.uuid4(), holder=Holder(None, member.member_id), lease_class=LeaseClass.PARKED, now=START
    )
    successor.park(token=99, now=START, lease_end=lease_end, handoff_id=HANDOFF)
    return successor


def test_a_parked_claim_blocks_every_session_its_receivers_own_included() -> None:
    parked = parked_for(BEN, START + 8 * HOUR)
    for asker in (BEN_LAPTOP, ANA):
        decision = decide_request(request(asker, "src/api/users.py"), [parked], now=START, policy=POLICY, wait=False)  # type: ignore[list-item]
        assert decision.outcome is Outcome.DENY


def test_parking_draws_a_new_token_and_keeps_no_session_or_lane() -> None:
    parked = parked_for(BEN, START + 8 * HOUR)
    assert parked.state is ClaimState.GRANTED  # type: ignore[attr-defined]
    assert parked.holder == Holder(None, BEN.member_id)  # type: ignore[attr-defined]
    assert (parked.fencing_token, parked.lease_end, parked.hold_until) == (99, START + 8 * HOUR, None)  # type: ignore[attr-defined]
    assert parked.parked_from_handoff_id == HANDOFF  # type: ignore[attr-defined]


def test_a_parked_claim_lapses_at_its_lease_end_as_the_handoff_window() -> None:
    parked = parked_for(BEN, START + HOUR)
    assert due([parked], START + HOUR - dt.timedelta(seconds=1)) == []  # type: ignore[list-item]
    assert due([parked], START + HOUR) == [(parked, "handoff_window")]  # type: ignore[list-item]


def test_adoption_keeps_the_hold_set_at_the_acceptance() -> None:
    """AC-195 (in part: the warning): Adoption keeps the end set at the acceptance."""
    lapse = START + 8 * HOUR
    parked = parked_for(BEN, lapse)
    adopted = parked.successor_for(  # type: ignore[attr-defined]
        claim_id=uuid.uuid4(), holder=BEN_LAPTOP, lease_class=LeaseClass.SESSION, now=START + 2 * HOUR
    )
    adopted.grant(token=100, now=START + 2 * HOUR, max_hold=8 * HOUR, lock_time=None, via="adoption", hold_until=lapse)
    assert adopted.hold_until == lapse
    assert adopted.predecessor_claim_id == parked.id  # type: ignore[attr-defined]


def connector_claim(lease: dt.timedelta = HOUR) -> object:
    claim = request(ANA, "src/api/**")
    claim.lease_class = LeaseClass.CONNECTOR
    claim.grant(token=7, now=START, max_hold=8 * HOUR, lock_time=None, via="request", connector_lease=lease)
    claim.session_lease_end = START + dt.timedelta(minutes=10)
    return claim


def test_a_connector_claim_outlives_its_sessions_lease_until_its_own_lease_end() -> None:
    claim = connector_claim()
    assert claim.lease_end == START + HOUR  # type: ignore[attr-defined]
    assert claim.live(START + dt.timedelta(minutes=30))  # type: ignore[attr-defined]
    assert due([claim], START + HOUR) == [(claim, "lease")]  # type: ignore[list-item]


def test_a_connector_claim_ends_at_its_maximum_hold_whatever_its_renewals() -> None:
    claim = connector_claim()
    claim.lease_end = START + 9 * HOUR  # type: ignore[attr-defined]
    assert due([claim], START + 8 * HOUR) == [(claim, "max_hold")]  # type: ignore[list-item]


def test_a_connector_claim_is_renewed_by_a_call_only_when_less_than_half_its_lease_is_left() -> None:
    claim = connector_claim()
    assert claim.renew_connector(now=START + dt.timedelta(minutes=29), lease=HOUR) is None  # type: ignore[attr-defined]
    entry = claim.renew_connector(now=START + dt.timedelta(minutes=31), lease=HOUR)  # type: ignore[attr-defined]
    assert entry is not None
    assert entry.payload["via"] == "connector_call"
    assert claim.lease_end == START + dt.timedelta(minutes=91)  # type: ignore[attr-defined]
    assert claim.renew_connector(now=START + 9 * HOUR, lease=HOUR) is None  # type: ignore[attr-defined]


def test_a_stale_connector_session_keeps_its_waiting_requests_until_it_ends() -> None:
    waiter = path_claim(ANA, "docs/**", state=ClaimState.WAITING)
    waiter.lease_class = LeaseClass.CONNECTOR
    waiter.session_live, waiter.session_state = False, "stale"
    assert due([waiter], START) == []
    waiter.session_state = "ended"
    assert due([waiter], START) == [(waiter, "session_stale")]
    coding = dataclasses.replace(waiter, lease_class=LeaseClass.SESSION, session_state="stale")
    assert due([coding], START) == [(coding, "session_stale")]


def test_every_claim_entry_carries_the_verified_fields_after_the_change() -> None:
    fresh = request(ANA, "src/api/**")
    fresh.stored = False
    granted = fresh.grant(token=11, now=START, max_hold=8 * HOUR, lock_time=None, via="request")
    after = granted.payload["after"]
    assert (after["state"], after["fencing_token"], after["version"]) == ("granted", 11, 1)
    assert after["holder_session"] == ANA.session_id
    stored = path_claim(BEN, "docs/**")
    stored.version = 4
    released = stored.release(now=START)
    assert (released.payload["after"]["state"], released.payload["after"]["version"]) == ("released", 5)
    assert released.payload["after"]["ended_reason"] == "released"
