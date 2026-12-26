"""The claim procedures inside one scope: modes, holders, exemptions, grant, queue, deny, upgrade, promotion,
expiry and checks (claims.md P1, P2, P6, P7, P8)."""

import datetime as dt

import pytest

from baton_protocol.paths import parse_pattern, path_key
from baton_server.coordination.domain.claims import Claim, ClaimState, Holder, Mode, compatible
from baton_server.coordination.domain.policy import MAX_WAITERS, CoordinationPolicy, Enforcement
from baton_server.coordination.domain.scope import (
    Outcome,
    PathAnswer,
    PathCheck,
    check_path,
    decide_request,
    due,
    promotions,
)
from baton_server.shared.kernel.errors import TransitionNotAllowed
from packages.server.tests.unit.coordination.builders import START, path_claim, request, session

ANA = session("ana")
ANA_OTHER = session("ana-laptop", member="ana")
BEN = session("ben")
CAI = session("cai")
POLICY = CoordinationPolicy()


@pytest.mark.parametrize(
    ("requested", "held", "expected"),
    [
        (Mode.EXCLUSIVE, Mode.EXCLUSIVE, False),
        (Mode.EXCLUSIVE, Mode.SHARED, False),
        (Mode.EXCLUSIVE, Mode.INTENT, True),
        (Mode.SHARED, Mode.EXCLUSIVE, False),
        (Mode.SHARED, Mode.SHARED, True),
        (Mode.SHARED, Mode.INTENT, True),
        (Mode.INTENT, Mode.EXCLUSIVE, True),
        (Mode.INTENT, Mode.SHARED, True),
        (Mode.INTENT, Mode.INTENT, True),
    ],
)
def test_the_compatibility_table(requested: Mode, held: Mode, expected: bool) -> None:
    assert compatible(requested, held) is expected


def test_a_free_resource_is_granted() -> None:
    decision = decide_request(request(ANA, "src/api/**"), [], now=START, policy=POLICY, wait=False)
    assert decision.outcome is Outcome.GRANT


def test_another_holder_on_an_overlapping_pattern_denies() -> None:
    held = path_claim(BEN, "src/api/**")
    decision = decide_request(request(ANA, "src/api/users.py"), [held], now=START, policy=POLICY, wait=False)
    assert decision.outcome is Outcome.DENY
    assert decision.conflicts == (held,)
    assert decision.deny_reason == "conflict"


def test_claims_of_another_session_of_the_same_member_conflict() -> None:
    held = path_claim(ANA_OTHER, "src/api/**")
    assert (
        decide_request(request(ANA, "src/api/x.py"), [held], now=START, policy=POLICY, wait=False).outcome
        is Outcome.DENY
    )


def test_lanes_of_one_session_share_its_claims() -> None:
    held = path_claim(ANA, "src/api/**")
    lane = Holder(ANA.session_id, ANA.member_id, lane_id=BEN.session_id)
    assert (
        decide_request(request(lane, "src/api/x.py"), [held], now=START, policy=POLICY, wait=False).outcome
        is Outcome.COVERED
    )


def test_an_identical_request_renews_without_a_new_claim() -> None:
    held = path_claim(ANA, "src/api/**")
    decision = decide_request(request(ANA, "src/api"), [held], now=START, policy=POLICY, wait=False)
    assert decision.outcome is Outcome.RENEWED
    assert decision.existing is held


def test_a_broader_claim_of_the_holder_covers_a_narrower_request() -> None:
    held = path_claim(ANA, "src/**")
    decision = decide_request(
        request(ANA, "src/api/*.py", mode=Mode.SHARED), [held], now=START, policy=POLICY, wait=False
    )
    assert decision.outcome is Outcome.COVERED


def test_a_weaker_claim_does_not_cover_a_stronger_request() -> None:
    held = path_claim(ANA, "src/**", mode=Mode.SHARED)
    decision = decide_request(request(ANA, "src/api/x.py"), [held], now=START, policy=POLICY, wait=False)
    assert decision.outcome is Outcome.GRANT


def test_shared_upgrades_to_exclusive_when_it_is_alone() -> None:
    held = path_claim(ANA, "docs/**", mode=Mode.SHARED)
    decision = decide_request(request(ANA, "docs/**"), [held], now=START, policy=POLICY, wait=False)
    assert decision.outcome is Outcome.UPGRADE


def test_an_upgrade_beside_another_shared_holder_queues() -> None:
    mine = path_claim(ANA, "docs/**", mode=Mode.SHARED)
    theirs = path_claim(BEN, "docs/**", mode=Mode.SHARED)
    decision = decide_request(request(ANA, "docs/**"), [mine, theirs], now=START, policy=POLICY, wait=True)
    assert decision.outcome is Outcome.QUEUE
    assert decision.position == 1


def test_a_renewal_lists_the_compatible_claims_of_others_as_a_grant_does() -> None:
    """AC-20, R5.8: compatible claims of others are shown to both holders, so Ana's repeated intent claim on the guide
    lists Ben's, as her first one would have had he claimed first."""
    mine = path_claim(ANA, "docs/guide.md", mode=Mode.INTENT)
    theirs = path_claim(BEN, "docs/guide.md", mode=Mode.INTENT)
    decision = decide_request(
        request(ANA, "docs/guide.md", mode=Mode.INTENT), [mine, theirs], now=START, policy=POLICY, wait=False
    )
    assert (decision.outcome, decision.existing, decision.listed) == (Outcome.RENEWED, mine, (theirs,))


def test_a_covered_request_lists_the_compatible_claims_of_others_as_a_grant_does() -> None:
    """R5.8: Ana's intent claim on the docs covers her intent request on the guide, and the answer still shows her
    Ben's intent claim on that guide."""
    mine = path_claim(ANA, "docs/**", mode=Mode.INTENT)
    theirs = path_claim(BEN, "docs/guide.md", mode=Mode.INTENT)
    decision = decide_request(
        request(ANA, "docs/guide.md", mode=Mode.INTENT), [mine, theirs], now=START, policy=POLICY, wait=False
    )
    assert (decision.outcome, decision.existing, decision.listed) == (Outcome.COVERED, mine, (theirs,))


def test_compatible_holders_are_listed() -> None:
    theirs = path_claim(BEN, "docs/**", mode=Mode.INTENT)
    decision = decide_request(request(ANA, "docs/a.md"), [theirs], now=START, policy=POLICY, wait=False)
    assert decision.outcome is Outcome.GRANT
    assert decision.listed == (theirs,)


def test_waiters_are_served_first_come_first_served_without_overtaking() -> None:
    held = path_claim(BEN, "src/**")
    earlier = path_claim(CAI, "src/a.py", state=ClaimState.WAITING, at=START)
    decision = decide_request(
        request(ANA, "src/a.py", at=START + dt.timedelta(seconds=1)),
        [held, earlier],
        now=START,
        policy=POLICY,
        wait=True,
    )
    assert decision.outcome is Outcome.QUEUE
    assert decision.position == 2


def test_a_claim_that_waits_queues_behind_its_own_holders_earlier_waiter_which_never_makes_it_wait_alone() -> None:
    """AC-206, D519: a request that waits anyway counts its holder's own earlier overlapping waiter in its position
    and its blockers; that waiter alone never makes a claim wait, since a session's claims never conflict (R5.2)."""
    held = path_claim(CAI, "src/a.py")
    own = path_claim(BEN, "src/a.py", state=ClaimState.WAITING, at=START)
    later = START + dt.timedelta(seconds=1)
    decision = decide_request(request(BEN, "src/**", at=later), [held, own], now=later, policy=POLICY, wait=True)
    assert (decision.outcome, decision.position, decision.blocked_by) == (Outcome.QUEUE, 2, (held, own))
    shared = path_claim(CAI, "src/a.py", mode=Mode.SHARED)
    alone = decide_request(
        request(BEN, "src/**", mode=Mode.SHARED, at=later), [shared, own], now=later, policy=POLICY, wait=True
    )
    assert alone.outcome is Outcome.GRANT, "only the holder's own waiter is in the way"


def test_a_shared_file_claim_makes_an_exclusive_directory_claim_wait_first_in_line_until_its_release() -> None:
    """AC-17 (in part: the 1-second bound): Ben's shared claim on src/api/users.py puts Ana's exclusive request on
    src/api/** at position 1, and his release grants it."""
    shared = path_claim(BEN, "src/api/users.py", mode=Mode.SHARED)
    decision = decide_request(request(ANA, "src/api/**"), [shared], now=START, policy=POLICY, wait=True)
    assert (decision.outcome, decision.position, decision.blocked_by) == (Outcome.QUEUE, 1, (shared,))
    waiting = path_claim(ANA, "src/api/**", state=ClaimState.WAITING)

    shared.release(now=START)

    assert promotions([shared, waiting], START) == [waiting]


def test_a_shared_request_waits_behind_an_earlier_exclusive_waiter_and_is_served_after_it() -> None:
    """AC-25: Ben shares docs/** and Ana waits for it exclusively; Cara's shared request on docs/guide.md, which
    Ben's claim alone would let in, waits behind Ana, and Ben's release grants Ana and not Cara."""
    shared = path_claim(BEN, "docs/**", mode=Mode.SHARED)
    ana = path_claim(ANA, "docs/**", state=ClaimState.WAITING, at=START)
    later = START + dt.timedelta(seconds=1)
    decision = decide_request(
        request(CAI, "docs/guide.md", mode=Mode.SHARED, at=later), [shared, ana], now=later, policy=POLICY, wait=True
    )
    assert (decision.outcome, decision.position) == (Outcome.QUEUE, 2)
    cara = path_claim(CAI, "docs/guide.md", mode=Mode.SHARED, state=ClaimState.WAITING, at=later)

    shared.release(now=later)

    assert promotions([shared, ana, cara], later) == [ana]


def test_an_earlier_conflicting_waiter_blocks_a_request_on_a_free_resource() -> None:
    earlier = path_claim(CAI, "src/a.py", state=ClaimState.WAITING)
    decision = decide_request(request(ANA, "src/a.py"), [earlier], now=START, policy=POLICY, wait=False)
    assert decision.outcome is Outcome.DENY


def test_the_queue_of_a_resource_holds_fifty_waiters() -> None:
    held = path_claim(BEN, "src/**")
    waiters = [path_claim(session(f"w{n}"), "src/x.py", state=ClaimState.WAITING) for n in range(MAX_WAITERS)]
    decision = decide_request(request(ANA, "src/x.py"), [held, *waiters], now=START, policy=POLICY, wait=True)
    assert decision.outcome is Outcome.DENY
    assert decision.deny_reason == "queue_full"


def test_an_automatic_claim_in_an_advise_project_becomes_intent_with_a_warning() -> None:
    """AC-34 (in part: the intent claim held, no second exclusive claim, the journal entry): Advise warns and lets
    the edit through."""
    held = path_claim(BEN, "src/**")
    decision = decide_request(request(ANA, "src/a.py", auto=True), [held], now=START, policy=POLICY, wait=False)
    assert decision.outcome is Outcome.WARN
    enforce = CoordinationPolicy(enforcement=Enforcement.ENFORCE)
    assert (
        decide_request(request(ANA, "src/a.py", auto=True), [held], now=START, policy=enforce, wait=False).outcome
        is Outcome.DENY
    )


def test_branch_scopes_that_do_not_overlap_do_not_conflict() -> None:
    held = path_claim(BEN, "docs/**", branch="main")
    asked = path_claim(ANA, "docs/guide.md", branch="feat/*", state=ClaimState.WAITING)
    asked.queued_at = asked.wait_until = None
    assert decide_request(asked, [held], now=START, policy=POLICY, wait=False).outcome is Outcome.GRANT


def test_an_exact_exempt_claim_conflicts_only_with_an_exact_claim_on_the_same_key() -> None:
    lock = path_claim(BEN, "uv.lock", exempt_exact=True)
    assert decide_request(request(ANA, "**"), [lock], now=START, policy=POLICY, wait=False).outcome is Outcome.GRANT
    exact = request(ANA, "uv.lock")
    exact.patterns = (type(exact.patterns[0])(exact.patterns[0].pattern, exempt_exact=True),)
    assert decide_request(exact, [lock], now=START, policy=POLICY, wait=False).outcome is Outcome.DENY


def test_a_claim_whose_session_lease_ended_blocks_nobody() -> None:
    held = path_claim(BEN, "src/**", lease=dt.timedelta(minutes=10))
    later = START + dt.timedelta(minutes=10)
    assert (
        decide_request(request(ANA, "src/a.py", at=later), [held], now=later, policy=POLICY, wait=False).outcome
        is Outcome.GRANT
    )
    assert due([held], later) == [(held, "lease")]


def test_the_maximum_hold_ends_a_claim_even_while_its_session_renews() -> None:
    """AC-18 (in part: no warning text or new claim): The maximum hold ends a claim even with heartbeats."""
    held = path_claim(BEN, "src/**", lease=dt.timedelta(hours=9))
    assert due([held], START + dt.timedelta(hours=8)) == [(held, "max_hold")]


def test_a_waiter_past_its_wait_time_is_due() -> None:
    waiter = path_claim(CAI, "src/a.py", state=ClaimState.WAITING)
    assert due([waiter], START + dt.timedelta(minutes=30)) == [(waiter, "wait_time")]
    waiter.session_live = False
    assert due([waiter], START) == [(waiter, "session_stale")]


def test_promotion_grants_in_order_and_skips_blocked_waiters_without_overtaking() -> None:
    held = path_claim(BEN, "src/a.py")
    first = path_claim(CAI, "src/a.py", state=ClaimState.WAITING, at=START)
    second = path_claim(ANA, "src/b.py", state=ClaimState.WAITING, at=START + dt.timedelta(seconds=1))
    third = path_claim(session("dee"), "src/**", state=ClaimState.WAITING, at=START + dt.timedelta(seconds=2))
    assert promotions([held, first, second, third], START) == [second]
    held.release(now=START)
    assert promotions([held, first, second, third], START) == [first, second]


def test_promotion_keeps_a_waiter_behind_its_own_holders_earlier_waiter() -> None:
    """AC-206, D519: a waiter is not granted ahead of its holder's earlier overlapping waiter that still waits, the
    order its position promised; once that one is granted, both are."""
    shared = path_claim(CAI, "src/a.py", mode=Mode.SHARED)
    own = path_claim(BEN, "src/a.py", state=ClaimState.WAITING, at=START)
    other = path_claim(session("dee"), "src/b.py")
    later = path_claim(BEN, "src/**", mode=Mode.SHARED, state=ClaimState.WAITING, at=START + dt.timedelta(seconds=1))
    other.release(now=START)
    assert promotions([shared, own, other, later], START) == [], "Ben's own exclusive waiter is still ahead"
    shared.release(now=START)
    assert promotions([shared, own, other, later], START) == [own, later]


def test_a_waiter_with_several_patterns_is_granted_only_when_all_are_free() -> None:
    held = path_claim(BEN, "src/b.py")
    waiter = path_claim(CAI, "src/a.py", "src/b.py", state=ClaimState.WAITING)
    assert promotions([held, waiter], START) == []


def test_a_terminal_claim_never_changes_again() -> None:
    held = path_claim(BEN, "src/**")
    held.release(now=START)
    with pytest.raises(TransitionNotAllowed) as refused:
        held.release(now=START)
    assert refused.value.extensions == {"allowed_transitions": []}


def key(path: str) -> tuple[str, ...]:
    return path_key(path)


def check(
    path: str, candidates: list[Claim], caller: Holder = ANA, mode: Mode = Mode.EXCLUSIVE, branch: str | None = None
) -> PathCheck:
    exempt = CoordinationPolicy().exempt()
    branch_key = parse_pattern(branch, branch=True).key if branch else None
    return check_path(path, key(path), branch_key, candidates, caller=caller, mode=mode, exempt=exempt, now=START)


def test_check_answers() -> None:
    mine = path_claim(ANA, "src/api/**")
    theirs = path_claim(BEN, "docs/**")
    listed = path_claim(BEN, "web/**", mode=Mode.INTENT)
    assert check("src/api/x.py", [mine, theirs]).answer is PathAnswer.HELD
    assert check("docs/a.md", [mine, theirs]).answer is PathAnswer.CONFLICT
    assert check("web/a.ts", [listed]).answer is PathAnswer.LISTED
    assert check("README.md", [mine, theirs]).answer is PathAnswer.OK


def test_a_lockfile_under_a_whole_repository_claim_is_exempt_and_its_exact_claim_is_granted() -> None:
    """AC-35 (in part: the test marks the exact claim exempt itself).

    Ana holds ``**``; Ben's agent editing uv.lock (the default exempt list) meets no claim, and Ben's exact
    claim on uv.lock is granted beside hers."""
    everything = path_claim(ANA, "**")
    assert check("uv.lock", [everything], caller=BEN).answer is PathAnswer.EXEMPT
    exact = request(BEN, "uv.lock")
    exact.patterns = (type(exact.patterns[0])(exact.patterns[0].pattern, exempt_exact=True),)
    assert decide_request(exact, [everything], now=START, policy=POLICY, wait=False).outcome is Outcome.GRANT
    assert check("pyproject.toml", [everything], caller=BEN).answer is PathAnswer.CONFLICT  # not on the list


def test_an_exempt_path_is_exempt_unless_another_holder_claimed_it_exactly() -> None:
    broad = path_claim(BEN, "**")
    assert check("uv.lock", [broad]).answer is PathAnswer.EXEMPT
    exact = path_claim(BEN, "uv.lock", exempt_exact=True)
    answer = check("uv.lock", [broad, exact])
    assert answer.answer is PathAnswer.CONFLICT
    assert answer.claims == (exact,)


def test_a_check_names_one_branch_the_claim_must_cover() -> None:
    on_main = path_claim(BEN, "docs/**", branch="main")
    assert check("docs/a.md", [on_main], branch="feat/x").answer is PathAnswer.OK
    assert check("docs/a.md", [on_main], branch="main").answer is PathAnswer.CONFLICT
