"""Properties 8, 9 and 10 of docs/architecture/claims.md as a stateful test through the claim service.

Several sessions (two of one member) request, release, withdraw, upgrade, break and end, while the clock moves
past leases, wait times and the maximum hold. After every step: no two live granted claims of different holders
overlap in incompatible modes (8); every grant's token is greater than every earlier token of any claim it
overlaps (9); no waiter was granted while an earlier, still-waiting, conflicting waiter existed (10).
"""

import asyncio
import uuid

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from baton_server.coordination.application.claims import ClaimService, ClaimSpec
from baton_server.coordination.domain.claims import Claim, ClaimState, Mode, ResourceKind, compatible
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import DomainError
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.unit.coordination.builders import ORG, SOURCE
from packages.server.tests.unit.coordination.fakes import MemoryClaims
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import FixedClock

PATTERNS = ("a/**", "a/x.py", "a/*.py", "b/**", "**/*.py", "a/b/c", "b/x.py")
SESSIONS = (("s1", "ana"), ("s2", "ana"), ("s3", "ben"), ("s4", "cai"))


def principal(session: str, member: str, *, admin: bool = False) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS}),
        trust=TrustLevel.DEVICE_HOOK,
        surface=Surface.LOCAL,
        member_id=uuid.uuid5(uuid.NAMESPACE_URL, member),
        session_id=uuid.uuid5(uuid.NAMESPACE_URL, session),
        org_role=OrgRole.ADMIN if admin else OrgRole.MEMBER,
    )


PRINCIPALS = [principal(session, member) for session, member in SESSIONS]
ADMIN = principal("s9", "ada", admin=True)


class ClaimMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.loop = asyncio.new_event_loop()
        self.clock = FixedClock()
        self.store = MemoryClaims(self.clock)
        journal_store = MemoryJournal()
        journal = Journal(
            journal_store, self.clock, reader=journal_store, texts=journal_store, text_writer=journal_store
        )
        self.service = ClaimService(self.store, self.store, self.store, self.store, journal, FactBus(), self.clock)
        self.grants: list[tuple[int, Claim]] = []
        self.seen_tokens: dict[uuid.UUID, int | None] = {}

    def teardown(self) -> None:
        self.loop.close()

    def run(self, coroutine):
        try:
            return self.loop.run_until_complete(coroutine)
        except DomainError:
            return None

    def _record_new_grants(self) -> None:
        for claim in self.store.rows.values():
            previous = self.seen_tokens.get(claim.id)
            if claim.fencing_token is not None and claim.fencing_token != previous:
                self._check_fifo(claim)
                self.grants.append((claim.fencing_token, claim))
            self.seen_tokens[claim.id] = claim.fencing_token

    def _check_fifo(self, granted: Claim) -> None:
        if granted.queued_at is None:
            return
        for other in self.store.rows.values():
            if (
                other.state is ClaimState.WAITING
                and other.queued_at is not None
                and (other.queued_at, other.id) < (granted.queued_at, granted.id)
                and other.overlaps(granted)
                and not other.same_holder(granted.holder)
                and not compatible(granted.mode, other.mode)
            ):
                raise AssertionError(f"{granted.id} overtook the earlier waiter {other.id}")

    @rule(
        who=st.sampled_from(PRINCIPALS),
        patterns=st.lists(st.sampled_from(PATTERNS), min_size=1, max_size=2, unique=True),
        mode=st.sampled_from(list(Mode)),
        wait=st.booleans(),
    )
    def request(self, who: Principal, patterns: list[str], mode: Mode, wait: bool) -> None:
        spec = ClaimSpec(kind=ResourceKind.PATH, mode=mode, source_id=SOURCE, patterns=tuple(patterns), wait=wait)
        self.run(self.service.request(who, spec))
        self._record_new_grants()

    @rule(index=st.integers(min_value=0, max_value=50))
    def release(self, index: int) -> None:
        granted = [claim for claim in self.store.rows.values() if claim.state is ClaimState.GRANTED]
        if granted:
            claim = granted[index % len(granted)]
            who = next(p for p in PRINCIPALS if p.session_id == claim.holder.session_id)
            self.run(self.service.release(who, claim.id, claim.fencing_token))
            self._record_new_grants()

    @rule(index=st.integers(min_value=0, max_value=50))
    def withdraw(self, index: int) -> None:
        waiting = [claim for claim in self.store.rows.values() if claim.state is ClaimState.WAITING]
        if waiting:
            claim = waiting[index % len(waiting)]
            who = next(p for p in PRINCIPALS if p.session_id == claim.holder.session_id)
            self.run(self.service.withdraw(who, claim.id))
            self._record_new_grants()

    @rule(index=st.integers(min_value=0, max_value=50))
    def break_one(self, index: int) -> None:
        granted = [claim for claim in self.store.rows.values() if claim.state is ClaimState.GRANTED]
        if granted:
            claim = granted[index % len(granted)]
            self.run(
                self.service.break_claim(
                    ADMIN, claim.id, reason="released by an admin for the test", confirm_active=True
                )
            )
            self._record_new_grants()

    @rule(who=st.sampled_from(PRINCIPALS))
    def end_session(self, who: Principal) -> None:
        assert who.session_id is not None
        self.run(
            self.service.end_session(ORG, who.session_id, reason="session_end", attribution=Attribution.system(ORG))
        )
        self.store.ended_sessions.discard(who.session_id)
        self._record_new_grants()

    @rule(minutes=st.sampled_from([1, 4, 9, 11, 31, 240]))
    def time_passes(self, minutes: int) -> None:
        self.clock.advance(minutes=minutes)

    @rule()
    def sweep(self) -> None:
        for scope in self.run(self.store.due_scopes(ORG, 100)) or []:
            self.run(self.service.sweep_scope(ORG, scope, Attribution.system(ORG)))
        self._record_new_grants()

    @invariant()
    def no_incompatible_overlap(self) -> None:
        now = self.clock.current
        live = [self.store._hydrate(claim) for claim in self.store.rows.values()]
        live = [claim for claim in live if claim.live(now)]
        for index, first in enumerate(live):
            for second in live[index + 1 :]:
                assert not first.conflicts_with(second), (first.id, second.id)

    @invariant()
    def tokens_grow_for_overlapping_grants(self) -> None:
        for index, (token, claim) in enumerate(self.grants):
            for earlier_token, earlier in self.grants[:index]:
                if earlier.overlaps(claim) and earlier.id != claim.id:
                    assert token > earlier_token


ClaimMachine.TestCase.settings = settings(max_examples=120, stateful_step_count=30, deadline=None)
test_claims_keep_mutual_exclusion = ClaimMachine.TestCase
