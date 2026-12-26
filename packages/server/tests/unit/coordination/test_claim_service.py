"""Claim use cases against in-memory ports: P1, P3, P4, P5, P9, P10, P11, P12, P13 and the sweeper."""

import dataclasses
import datetime as dt
import uuid

import pytest
from prometheus_client import REGISTRY
from pyfly.observability.metrics import MetricsRegistry

from baton_protocol.ids import encode
from baton_server.coordination.application.claims import ClaimService, ClaimSpec, DatasetSpec, HeldToken, PartSpec
from baton_server.coordination.application.ports import PathProject
from baton_server.coordination.domain.claims import ClaimState, Holder, Mode, ResourceKind
from baton_server.coordination.domain.events import (
    CarriedClaimsReleased,
    HolderNotice,
    ItemLockChanged,
    ItemLockExpired,
)
from baton_server.coordination.domain.policy import Enforcement
from baton_server.coordination.domain.scope import Outcome, PathAnswer
from baton_server.identity.application.authentication import SURFACE_OF_KIND, TRUST_OF_KIND, console_principal
from baton_server.identity.domain.console import ConsoleSession
from baton_server.identity.domain.tokens import TokenKind
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, ProjectRole, Scope, Surface
from baton_server.shared.observability.metrics import BatonMetrics
from packages.server.tests.unit.coordination.builders import ORG, PROJECT, SOURCE
from packages.server.tests.unit.coordination.fakes import MemoryClaims
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import START, FixedClock


def principal(
    name: str, member: str | None = None, *, role: OrgRole = OrgRole.MEMBER, session: bool = True
) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK}),
        trust=TrustLevel.DEVICE_HOOK,
        surface=Surface.LOCAL,
        member_id=uuid.uuid5(uuid.NAMESPACE_URL, f"member:{member or name}"),
        session_id=uuid.uuid5(uuid.NAMESPACE_URL, f"session:{name}") if session else None,
        org_role=role,
    )


ANA = principal("ana")
BEN = principal("ben")
CAI = principal("cai")


def console(member: str) -> Principal:
    """The member signed in to the console, built as identity builds it: the principal always names the console's
    own sign-in session, never a laptop's."""
    session, _, _ = ConsoleSession.open(
        org_id=ORG,
        session_id=uuid.uuid5(uuid.NAMESPACE_URL, f"console:{member}"),
        member_id=uuid.uuid5(uuid.NAMESPACE_URL, f"member:{member}"),
        baton_session_id=uuid.uuid5(uuid.NAMESPACE_URL, f"session:{member}-console"),
        now=START,
        auth_time=START,
    )
    return console_principal(session, OrgRole.MEMBER)


def delegated(member: str, session_id: uuid.UUID | None = None) -> Principal:
    """The service account Reporting's delegated token acting for the member, as identity builds it: the member's
    id with the account's, no device, and no session unless it acts in one it opened (``session_id``)."""
    member_id = uuid.uuid5(uuid.NAMESPACE_URL, f"member:{member}")
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK}),
        trust=TRUST_OF_KIND[TokenKind.DELEGATED],
        surface=SURFACE_OF_KIND[TokenKind.DELEGATED],
        member_id=member_id,
        service_account_id=uuid.uuid5(uuid.NAMESPACE_URL, "service-account:reporting"),
        session_id=session_id,
        token_id=uuid.uuid5(uuid.NAMESPACE_URL, f"token:{member}-delegated"),
        token_kind=TokenKind.DELEGATED.value,
        org_role=OrgRole.MEMBER,
        on_behalf_of=member_id,
    )


class World:
    def __init__(self) -> None:
        self.clock = FixedClock()
        self.store = MemoryClaims(self.clock)
        self.journal_store = MemoryJournal()
        self.journal = Journal(
            self.journal_store,
            self.clock,
            reader=self.journal_store,
            texts=self.journal_store,
            text_writer=self.journal_store,
        )
        self.facts = FactBus()
        self.seen: list[object] = []
        for fact in (HolderNotice, ItemLockExpired, ItemLockChanged, CarriedClaimsReleased):
            self.facts.subscribe(fact, self._seen)
        self.service = ClaimService(
            self.store, self.store, self.store, self.store, self.journal, self.facts, self.clock
        )

    async def _seen(self, fact: object) -> None:
        self.seen.append(fact)

    def types(self) -> list[str]:
        return [entry.type for entries in self.journal_store.entries_by_chain.values() for entry in entries]

    async def claim(
        self, who: Principal, *patterns: str, mode: Mode = Mode.EXCLUSIVE, wait: bool = False, reason: str | None = None
    ):
        spec = ClaimSpec(
            kind=ResourceKind.PATH, mode=mode, source_id=SOURCE, patterns=patterns, wait=wait, reason=reason
        )
        return await self.service.request(who, spec)


def checks_counted(operation: str, paths: str) -> float:
    """How many claim checks of ``operation`` and size ``paths`` the check duration histogram has counted."""
    labels = {"operation": operation, "paths": paths}
    return REGISTRY.get_sample_value("baton_claim_check_duration_seconds_count", labels) or 0.0


async def test_a_claim_request_and_each_check_count_once_in_the_check_duration_histogram_by_size() -> None:
    """AC-148 (in part: the metric): the check latency metric counts a claim request, and each check by its number of
    paths, so NFR-1's one-path p99 is read apart from a push's 10,000 paths."""
    world = World()
    world.service = ClaimService(
        world.store,
        world.store,
        world.store,
        world.store,
        world.journal,
        world.facts,
        world.clock,
        metrics=BatonMetrics(MetricsRegistry()),
    )
    before = [checks_counted("claim", "1"), checks_counted("check", "1"), checks_counted("check", "1000")]

    await world.claim(ANA, "src/a.py")
    await world.service.check(BEN, source_id=SOURCE, branch=None, paths=["src/a.py"])
    await world.service.check(BEN, source_id=SOURCE, branch=None, paths=[f"docs/{n}.md" for n in range(20)])

    after = [checks_counted("claim", "1"), checks_counted("check", "1"), checks_counted("check", "1000")]
    assert after == [count + 1 for count in before]


async def test_a_grant_draws_a_token_extends_the_session_lease_and_is_journaled_with_its_reason() -> None:
    world = World()
    result = await world.claim(ANA, "src/api/**", reason="refund refactor")
    assert result.outcome is Outcome.GRANT
    assert result.claim.fencing_token == 1
    assert world.store.rows[result.claim.id].state is ClaimState.GRANTED
    assert world.store.lease_ends[ANA.session_id] == START + dt.timedelta(minutes=10)  # type: ignore[index]
    (entry,) = world.journal_store.entries_by_chain[next(iter(world.journal_store.entries_by_chain))]
    assert entry.type == "claim.granted"
    assert entry.payload["patterns"] == ["src/api/**"]
    assert entry.text_refs[0][0] == "reason"
    assert entry.paths[0].role == "claimed"


async def test_a_conflict_is_denied_and_journaled_with_the_conflicting_claim() -> None:
    world = World()
    held = await world.claim(BEN, "src/**")
    result = await world.claim(ANA, "src/a.py")
    assert result.outcome is Outcome.DENY
    assert result.conflicts[0].id == held.claim.id
    assert world.types()[-1] == "claim.denied"
    assert world.store.rows[result.claim.id].state is ClaimState.DENIED


async def test_a_second_intent_claim_on_one_file_is_granted_and_its_answer_lists_the_first() -> None:
    """AC-20: Ana holds an intent claim on docs/guide.md; Ben's intent claim on it is granted beside hers, and his
    answer lists her claim (her answer is a Claim, which names no other holder)."""
    world = World()
    anas = await world.claim(ANA, "docs/guide.md", mode=Mode.INTENT)

    bens = await world.claim(BEN, "docs/guide.md", mode=Mode.INTENT)

    assert (anas.outcome, bens.outcome) == (Outcome.GRANT, Outcome.GRANT)
    assert [claim.id for claim in bens.listed] == [anas.claim.id]
    assert world.store.rows[anas.claim.id].state is ClaimState.GRANTED


async def test_a_research_question_queues_like_a_file_and_its_waiter_gets_a_larger_token() -> None:
    """AC-245: Ana holds question:eu-pricing-de exclusively; Ben's claim with wait is at position 1, and Ana's release
    grants it with a token greater than hers."""
    world = World()

    def question(wait: bool) -> ClaimSpec:
        return ClaimSpec(
            kind=ResourceKind.NAMED, named_kind="question", named_name="eu-pricing-de", project_id=PROJECT, wait=wait
        )

    held = await world.service.request(ANA, question(False))
    waiting = await world.service.request(BEN, question(True))
    assert (held.outcome, waiting.outcome, waiting.position) == (Outcome.GRANT, Outcome.QUEUE, 1)
    assert held.claim.fencing_token is not None

    await world.service.release(ANA, held.claim.id, held.claim.fencing_token)

    granted = world.store.rows[waiting.claim.id]
    assert granted.state is ClaimState.GRANTED
    assert granted.fencing_token is not None
    assert granted.fencing_token > held.claim.fencing_token


async def test_under_a_whole_repository_claim_a_lockfile_edit_meets_no_claim_and_its_exact_claim_is_granted() -> None:
    """AC-35: with the default exempt list and Ana holding ``**`` (a maintainer's claim), Ben's agent's edit of uv.lock
    is checked as exempt and claims nothing; Ben's exact claim on uv.lock is granted beside hers; a file the list does
    not name still meets her claim."""
    world = World()
    world.store.roles[ANA.member_id] = ProjectRole.MAINTAINER  # type: ignore[index]
    everything = await world.claim(ANA, "**")
    assert everything.outcome is Outcome.GRANT

    edit = await world.service.check(BEN, source_id=SOURCE, branch=None, paths=["uv.lock"], auto_claim=True)
    exact = await world.claim(BEN, "uv.lock")
    other = await world.claim(BEN, "pyproject.toml")

    assert ([answer.answer for answer in edit.paths], edit.claimed) == ([PathAnswer.EXEMPT], ())
    assert exact.outcome is Outcome.GRANT
    assert world.store.rows[everything.claim.id].state is ClaimState.GRANTED
    assert other.outcome is Outcome.DENY


async def test_a_release_promotes_the_waiter_with_a_new_larger_token_and_a_notice() -> None:
    world = World()
    held = await world.claim(BEN, "src/**")
    waiting = await world.claim(ANA, "src/a.py", wait=True)
    assert (waiting.outcome, waiting.position) == (Outcome.QUEUE, 1)
    await world.service.release(BEN, held.claim.id, held.claim.fencing_token)
    promoted = world.store.rows[waiting.claim.id]
    assert promoted.state is ClaimState.GRANTED
    assert promoted.fencing_token is not None
    assert held.claim.fencing_token is not None
    assert promoted.fencing_token > held.claim.fencing_token
    notices = [fact for fact in world.seen if isinstance(fact, HolderNotice) and fact.kind == "granted_from_queue"]
    assert [(fact.claim_id, fact.session_id, fact.resource) for fact in notices] == [
        (waiting.claim.id, ANA.session_id, "src/a.py")  # the waiter hears what it now holds (AC-51)
    ]
    assert world.types()[-2:] == ["claim.released", "claim.granted"]


async def test_a_directory_claim_waits_first_behind_a_shared_file_claim_and_is_granted_at_its_release() -> None:
    """AC-17: Ben shares src/api/users.py; Ana's exclusive claim on src/api/** with wait is at position 1 behind it,
    and Ben's release grants it in the release's own unit, at the release's instant."""
    world = World()
    shared = await world.claim(BEN, "src/api/users.py", mode=Mode.SHARED)
    waiting = await world.claim(ANA, "src/api/**", wait=True)
    assert (waiting.outcome, waiting.position, [c.id for c in waiting.conflicts]) == (
        Outcome.QUEUE,
        1,
        [shared.claim.id],
    )
    world.clock.advance(minutes=3)
    released_at = world.clock.current

    await world.service.release(BEN, shared.claim.id, shared.claim.fencing_token)

    granted = world.store.rows[waiting.claim.id]
    assert (granted.state, granted.mode) == (ClaimState.GRANTED, Mode.EXCLUSIVE)
    assert granted.granted_at is not None
    assert dt.timedelta(0) <= granted.granted_at - released_at <= dt.timedelta(seconds=1)


async def test_a_release_with_a_stale_token_is_refused_and_journaled_after_the_rollback() -> None:
    world = World()
    held = await world.claim(BEN, "src/**")
    with pytest.raises(Conflict) as refused:
        await world.service.release(BEN, held.claim.id, 999)
    assert refused.value.slug == "claim-no-longer-held"
    assert "claim.token_rejected" not in world.types()
    assert refused.value.aftermath is not None
    await refused.value.aftermath()
    assert world.types()[-1] == "claim.token_rejected"


async def test_another_member_cannot_release_a_claim() -> None:
    world = World()
    held = await world.claim(BEN, "src/**")
    with pytest.raises(Exception, match="No such claim"):
        await world.service.release(ANA, held.claim.id, held.claim.fencing_token)


async def test_the_console_releases_a_claim_its_members_laptop_session_holds() -> None:
    world = World()
    held = await world.claim(BEN, "src/**")
    await world.service.release(console("ben"), held.claim.id, held.claim.fencing_token)
    assert world.store.rows[held.claim.id].state is ClaimState.RELEASED
    assert world.types()[-1] == "claim.released"


async def test_the_console_renews_a_claim_its_members_laptop_session_holds_on_the_laptops_lease() -> None:
    world = World()
    held = await world.claim(BEN, "src/**")
    world.clock.advance(minutes=5)
    _, until = await world.service.renew(console("ben"), held.claim.id, held.claim.fencing_token or 0)
    assert until == START + dt.timedelta(minutes=15)
    assert world.store.lease_ends[BEN.session_id] == until  # type: ignore[index]
    assert console("ben").session_id not in world.store.lease_ends, "the console's own session gains no lease"
    assert world.types()[-1] == "claim.renewed"


@pytest.mark.parametrize("operation", ["release", "renew"])
@pytest.mark.parametrize(
    "caller",
    [delegated("ben"), console("ana"), principal("ben-cowork", "ben")],
    ids=["the-members-delegated-token", "another-members-console", "the-members-other-session"],
)
async def test_a_laptop_claim_is_neither_released_nor_renewed_by(caller: Principal, operation: str) -> None:
    world = World()
    held = await world.claim(BEN, "src/**")
    act = world.service.release if operation == "release" else world.service.renew
    with pytest.raises(NotFound, match="No such claim"):
        await act(caller, held.claim.id, held.claim.fencing_token or 0)
    assert world.store.rows[held.claim.id].state is ClaimState.GRANTED
    assert world.types()[-1] == "claim.granted"


async def test_a_delegated_token_releases_without_a_session_a_claim_it_made_in_the_session_it_opened() -> None:
    """Over REST a release names no session: the token reaches the claims its own service account holds."""
    world = World()
    reporting = delegated("ben", uuid.uuid5(uuid.NAMESPACE_URL, "session:reporting"))
    held = await world.claim(reporting, "reports/**")
    await world.service.release(delegated("ben"), held.claim.id, held.claim.fencing_token)
    assert world.store.rows[held.claim.id].state is ClaimState.RELEASED


def named_laptop(pattern: str) -> ClaimSpec:
    return ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=(pattern,), session_id=BEN.session_id)


async def test_a_device_token_claiming_for_its_members_session_journals_that_session_and_its_agent() -> None:
    """A REST claim from a token bound to no session that names one of its member's sessions is that session's
    claim: its journal entry names the session and the agent the session runs, so the trace shows which agent asked
    for it, as a claim made in the session would."""
    world = World()
    world.store.add_session(BEN, "claude-code")
    assert BEN.session_id is not None
    agent = uuid.uuid5(uuid.NAMESPACE_URL, "agent:ben-claude-code")
    world.store.session_agents[BEN.session_id] = agent

    await world.service.request(principal("ben", session=False), named_laptop("docs/**"))

    (granted,) = [
        e for chain in world.journal_store.entries_by_chain.values() for e in chain if e.type == "claim.granted"
    ]
    assert (granted.attribution.session_id, granted.attribution.agent_id) == (BEN.session_id, agent)


async def test_a_delegated_token_naming_its_members_laptop_session_claims_nothing_there() -> None:
    """D677: a delegated token names only a session its own service account opened; the person's laptop session
    answers as an unknown one, and nothing is claimed in it."""
    world = World()
    world.store.add_session(BEN, "claude-code")
    with pytest.raises(NotFound, match="No such session"):
        await world.service.request(delegated("ben"), named_laptop("docs/**"))
    assert [claim.patterns for claim in world.store.rows.values()] == []


async def test_a_delegated_token_naming_the_laptop_session_for_a_path_it_holds_moves_no_lease() -> None:
    world = World()
    world.store.add_session(BEN, "claude-code")
    await world.claim(BEN, "src/**")
    assert BEN.session_id is not None
    before = world.store.lease_ends[BEN.session_id]
    world.clock.advance(minutes=9)
    with pytest.raises(NotFound, match="No such session"):
        await world.service.request(delegated("ben"), named_laptop("src/a.py"))
    assert world.store.lease_ends[BEN.session_id] == before


async def test_a_delegated_token_names_the_session_its_own_account_opened() -> None:
    world = World()
    reporting = delegated("ben", uuid.uuid5(uuid.NAMESPACE_URL, "session:reporting"))
    world.store.add_session(reporting, "direct")
    spec = ClaimSpec(
        kind=ResourceKind.PATH, source_id=SOURCE, patterns=("reports/**",), session_id=reporting.session_id
    )
    held = await world.service.request(delegated("ben"), spec)
    assert (held.outcome, held.claim.holder.session_id) == (Outcome.GRANT, reporting.session_id)


async def test_a_service_accounts_own_token_names_no_session_even_one_of_its_account() -> None:
    """A session with no member is named by no token (D315, D677): the delegated rule narrows only delegated tokens and
    never widens what a service account's own token reaches."""
    world = World()
    account = uuid.uuid5(uuid.NAMESPACE_URL, "service-account:ci")
    session = uuid.uuid5(uuid.NAMESPACE_URL, "session:ci")
    world.store.service_sessions[session] = account
    ci = Principal(
        org_id=ORG,
        kind=PrincipalKind.SERVICE_ACCOUNT,
        scopes=frozenset({Scope.READ, Scope.CLAIMS}),
        trust=TrustLevel.SERVICE,
        surface=Surface.API_TOKENS,
        service_account_id=account,
        org_role=OrgRole.MEMBER,
    )
    spec = ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("build/**",), session_id=session)
    with pytest.raises(NotFound, match="No such session"):
        await world.service.request(ci, spec)


async def test_an_expired_claim_is_cleared_lazily_by_the_next_grant() -> None:
    world = World()
    held = await world.claim(BEN, "src/**")
    world.clock.advance(minutes=11)
    result = await world.claim(ANA, "src/a.py")
    assert result.outcome is Outcome.GRANT
    assert world.store.rows[held.claim.id].state is ClaimState.EXPIRED
    assert "claim.expired" in world.types()


async def test_a_renewal_never_revives_a_due_claim() -> None:
    world = World()
    held = await world.claim(BEN, "src/**")
    world.clock.advance(minutes=5)
    _, until = await world.service.renew(BEN, held.claim.id, held.claim.fencing_token or 0)
    assert until == START + dt.timedelta(minutes=15)
    world.clock.advance(minutes=11)
    with pytest.raises(Conflict):
        await world.service.renew(BEN, held.claim.id, held.claim.fencing_token or 0)


async def test_withdrawing_a_waiter_lets_a_later_waiter_through() -> None:
    world = World()
    held = await world.claim(BEN, "src/a.py")
    first = await world.claim(CAI, "src/**", wait=True)
    second = await world.claim(ANA, "src/b.py", wait=True)
    assert second.outcome is Outcome.QUEUE
    await world.service.withdraw(CAI, first.claim.id)
    assert world.store.rows[second.claim.id].state is ClaimState.GRANTED
    assert world.store.rows[held.claim.id].state is ClaimState.GRANTED


@pytest.mark.parametrize(
    "caller",
    [principal("ben-cowork", "ben"), delegated("ben")],
    ids=["the-members-other-session", "the-members-delegated-token"],
)
async def test_a_laptop_sessions_waiting_claim_is_not_withdrawn_by(caller: Principal) -> None:
    """A waiting claim is its session's, as a granted one is: another session's token or a delegated token of its
    member gets 404 and the claim keeps its place in the queue."""
    world = World()
    await world.claim(ANA, "src/a.py")
    waiting = await world.claim(BEN, "src/**", wait=True)
    with pytest.raises(NotFound, match="No such claim"):
        await world.service.withdraw(caller, waiting.claim.id)
    assert world.store.rows[waiting.claim.id].state is ClaimState.WAITING
    assert "claim.withdrawn" not in world.types()


async def test_the_console_withdraws_a_waiting_claim_of_its_members_laptop_session() -> None:
    world = World()
    await world.claim(ANA, "src/a.py")
    waiting = await world.claim(BEN, "src/**", wait=True)
    await world.service.withdraw(console("ben"), waiting.claim.id)
    assert (world.store.rows[waiting.claim.id].state, world.types()[-1]) == (ClaimState.RELEASED, "claim.withdrawn")


async def test_breaking_needs_a_maintainer_and_a_refusal_is_journaled_apart() -> None:
    """AC-31 (in part: Lea's 422 for a short reason): A break without the right is refused and recorded."""
    world = World()
    held = await world.claim(BEN, "src/**")
    with pytest.raises(Forbidden) as refused:
        await world.service.break_claim(ANA, held.claim.id, reason="blocking the release branch", confirm_active=True)
    assert refused.value.aftermath is not None
    await refused.value.aftermath()
    assert world.types()[-1] == "access.refused"
    world.store.roles[ANA.member_id] = ProjectRole.MAINTAINER  # type: ignore[index]
    world.store.active_sessions.add(BEN.session_id)  # type: ignore[arg-type]
    with pytest.raises(Conflict) as confirm:
        await world.service.break_claim(ANA, held.claim.id, reason="blocking the release branch", confirm_active=False)
    assert confirm.value.slug == "confirmation-required"
    broken = await world.service.break_claim(
        ANA, held.claim.id, reason="  blocking the release branch ", confirm_active=True
    )
    assert broken.state is ClaimState.BROKEN
    told = [
        (fact.member_id, fact.reason, fact.by_member_id, fact.resource)
        for fact in world.seen
        if isinstance(fact, HolderNotice)
    ]
    # The holder hears who broke which claim and the breaker's reason (P9).
    assert told == [(BEN.member_id, "blocking the release branch", ANA.member_id, "src/**")]


async def test_a_break_reason_is_ten_to_five_hundred_characters() -> None:
    """AC-31 (in part: the 403 and the answer's text): A break reason under 10 characters is refused."""
    world = World()
    held = await world.claim(BEN, "src/**")
    with pytest.raises(ValidationFailed):
        await world.service.break_claim(
            principal("ada", role=OrgRole.ADMIN), held.claim.id, reason="too short", confirm_active=True
        )


async def test_ending_a_session_releases_its_claims_and_promotes_waiters() -> None:
    world = World()
    held = await world.claim(BEN, "src/**")
    other = await world.claim(BEN, "docs/**")
    waiting = await world.claim(ANA, "src/a.py", wait=True)
    seen_end: list[dt.datetime] = []

    async def first_batch(at: dt.datetime) -> None:
        seen_end.append(at)

    assert BEN.session_id is not None
    released, removed = await world.service.end_session(
        ORG,
        BEN.session_id,
        reason="session_end",
        attribution=Attribution.system(ORG),
        first_batch=first_batch,
    )
    assert (released, removed) == (2, 0)
    assert seen_end == [START]
    assert world.store.rows[held.claim.id].state is ClaimState.RELEASED
    assert world.store.rows[other.claim.id].ended_reason == "session_end"
    assert world.store.rows[waiting.claim.id].state is ClaimState.GRANTED


async def test_a_handoff_carries_then_transfers_with_a_new_token() -> None:
    world = World()
    held = await world.claim(BEN, "src/**")
    handoff = uuid.uuid4()
    await world.service.carry(BEN, [held.claim.id], handoff, START + dt.timedelta(hours=24))
    world.clock.advance(minutes=30)
    blocked = await world.claim(ANA, "src/a.py")
    assert blocked.outcome is Outcome.DENY, "a carried claim follows the handoff's expiry, not the sender's lease"
    world.store.add_session(ANA, "claude_code")
    accepted = await world.service.accept(
        ORG,
        [held.claim.id],
        handoff,
        member_id=ANA.member_id or uuid.uuid4(),
        project_id=PROJECT,
        calling_session_id=ANA.session_id,
        named_session_id=None,
        sender_session_id=BEN.session_id,
        attribution=ANA.attribution(),
    )
    (new,) = accepted.claims
    assert world.store.rows[held.claim.id].state is ClaimState.TRANSFERRED
    assert world.store.rows[held.claim.id].successor_claim_id == new.id
    assert new.holder == Holder(ANA.session_id, ANA.member_id)
    assert accepted.accepting_session_id == ANA.session_id
    assert (new.fencing_token or 0) > (held.claim.fencing_token or 0)
    assert "claim.transferred" in world.types()


async def test_renewing_a_transferred_claim_names_its_successor_by_its_claim_id() -> None:
    world = World()
    held = await world.claim(BEN, "src/**")
    handoff = uuid.uuid4()
    await world.service.carry(BEN, [held.claim.id], handoff, START + dt.timedelta(hours=24))
    world.store.add_session(ANA, "claude_code")
    accepted = await world.service.accept(
        ORG,
        [held.claim.id],
        handoff,
        member_id=ANA.member_id or uuid.uuid4(),
        project_id=PROJECT,
        calling_session_id=ANA.session_id,
        named_session_id=None,
        sender_session_id=BEN.session_id,
        attribution=ANA.attribution(),
    )
    (new,) = accepted.claims
    with pytest.raises(Conflict) as refused:
        await world.service.renew(BEN, held.claim.id, held.claim.fencing_token or 0)
    assert refused.value.slug == "claim-no-longer-held"
    assert refused.value.context["successor_claim"] == encode("clm", new.id)
    assert refused.value.context["claim_state"] == "transferred"


async def test_a_claim_carried_by_one_handoff_cannot_be_carried_by_another() -> None:
    """AC-506 (in part: refusal names no claim): A handoff cannot carry another's claim or one already carried."""
    world = World()
    held = await world.claim(BEN, "src/**")
    await world.service.carry(BEN, [held.claim.id], uuid.uuid4(), START + dt.timedelta(hours=1))
    with pytest.raises(Conflict) as refused:
        await world.service.carry(BEN, [held.claim.id], uuid.uuid4(), START + dt.timedelta(hours=1))
    assert refused.value.slug == "carried-elsewhere"


async def test_a_declined_handoff_returns_the_claim_to_the_live_sender_with_a_new_token() -> None:
    world = World()
    held = await world.claim(BEN, "src/**")
    handoff = uuid.uuid4()
    await world.service.carry(BEN, [held.claim.id], handoff, START + dt.timedelta(hours=1))
    (returned,) = await world.service.return_to_sender(
        ORG, [held.claim.id], handoff, expired=False, attribution=Attribution.system(ORG)
    )
    assert returned.holder.session_id == BEN.session_id
    assert returned.fencing_token != held.claim.fencing_token


async def test_a_move_inside_the_holders_claim_extends_it_with_the_same_token() -> None:
    world = World()
    held = await world.claim(ANA, "src/api/**")
    extended = await world.service.extend_by_move(ANA, source_id=SOURCE, moves=[("src/api/old.py", "lib/new.py")])
    assert extended == [held.claim.id]
    stored = world.store.rows[held.claim.id]
    assert [p.text for p in stored.patterns] == ["src/api/**", "lib/new.py"]
    assert stored.fencing_token == held.claim.fencing_token
    assert world.types()[-1] == "claim.extended"


async def test_a_move_into_a_foreign_claim_is_not_extended() -> None:
    world = World()
    await world.claim(ANA, "src/api/**")
    await world.claim(BEN, "lib/**")
    assert await world.service.extend_by_move(ANA, source_id=SOURCE, moves=[("src/api/old.py", "lib/new.py")]) == []


async def test_checks_answer_per_path_and_report_lost_tokens() -> None:
    world = World()
    mine = await world.claim(ANA, "src/api/**")
    await world.claim(BEN, "docs/**")
    result = await world.service.check(
        ANA,
        source_id=SOURCE,
        branch="main",
        paths=["src/api/x.py", "docs/a.md", "README.md", "uv.lock"],
        held_tokens=[HeldToken(mine.claim.id, mine.claim.fencing_token or 0)],
    )
    assert [answer.answer for answer in result.paths] == [
        PathAnswer.HELD,
        PathAnswer.CONFLICT,
        PathAnswer.OK,
        PathAnswer.EXEMPT,
    ]
    assert result.lost == ()


async def test_a_check_of_a_path_in_a_folder_source_names_the_claim_another_person_holds_on_it() -> None:
    """AC-204 (R42.2), the server half: Ana holds ``pricing/eu.xlsx`` of the folder source; Ben's check of the same
    source path, which his device sends whatever local folder he maps it at, names Ana's claim; the local half is in
    packages/cli/tests/watch/test_commands.py."""
    world = World()
    held = await world.claim(ANA, "pricing/eu.xlsx")

    result = await world.service.check(BEN, source_id=SOURCE, branch=None, paths=["pricing/eu.xlsx"])

    ((answer, conflicts),) = [(found.answer, [claim.id for claim in found.claims]) for found in result.paths]
    assert (answer, conflicts) == (PathAnswer.CONFLICT, [held.claim.id])


async def test_a_check_of_a_source_bound_to_no_project_answers_not_coordinated_for_each_path() -> None:
    """A source bound to no project is not coordinated (R2.4): each path answers not_coordinated, never ok, even where
    a claim of the source would cover it."""
    world = World()
    await world.claim(ANA, "pricing/**")

    async def unbound(org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> None:
        return None

    world.store.project_of_path = unbound
    result = await world.service.check(BEN, source_id=SOURCE, branch=None, paths=["pricing/eu.xlsx", "notes.md"])

    assert [(found.path, found.answer.value, found.claims) for found in result.paths] == [
        ("pricing/eu.xlsx", "not_coordinated", ()),
        ("notes.md", "not_coordinated", ()),
    ]


LEDGER_DOCS = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000d0c5")
"""A second project bound to another prefix of the same source."""


def bound_by_prefix(world: World, prefixes: dict[str, uuid.UUID], advising: frozenset[uuid.UUID] = frozenset()) -> None:
    """The source bound by path prefixes (D949): a path takes the project of the longest prefix covering it, and a
    path no prefix covers belongs to no project."""

    async def by_prefix(org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> PathProject | None:
        covering = [prefix for prefix in prefixes if path == prefix or path.startswith(f"{prefix}/")]
        if not covering:
            return None
        project = prefixes[max(covering, key=len)]
        enforcement = Enforcement.ADVISE if project in advising else Enforcement.ENFORCE
        return PathProject(project, dataclasses.replace(world.store.policy, enforcement=enforcement))

    world.store.project_of_path = by_prefix


async def test_an_uncovered_first_path_leaves_the_next_paths_checked_under_their_own_projects_policy() -> None:
    """A root README.md that no binding covers answers not_coordinated, and Ana's exclusive claim on the enforcing
    project's path still conflicts for Ben, so the check denies (D949)."""
    world = World()
    bound_by_prefix(world, {"services/payments": PROJECT})
    held = await world.claim(ANA, "services/payments/**")

    result = await world.service.check(
        BEN, source_id=SOURCE, branch=None, paths=["README.md", "services/payments/api.py"]
    )

    assert [(found.answer, [claim.id for claim in found.claims]) for found in result.paths] == [
        (PathAnswer.NOT_COORDINATED, []),
        (PathAnswer.CONFLICT, [held.claim.id]),
    ]
    assert result.enforcement is Enforcement.ENFORCE


async def test_a_conflict_in_an_advising_project_warns_though_another_paths_project_enforces() -> None:
    world = World()
    bound_by_prefix(world, {"ledger": LEDGER_DOCS, "services/payments": PROJECT}, advising=frozenset({LEDGER_DOCS}))
    await world.claim(ANA, "ledger/**")

    paths = ["services/payments/api.py", "ledger/q4.md"]
    result = await world.service.check(BEN, source_id=SOURCE, branch=None, paths=paths)

    assert [found.answer for found in result.paths] == [PathAnswer.OK, PathAnswer.CONFLICT]
    assert result.enforcement is Enforcement.ADVISE


async def test_a_hidden_first_path_with_a_live_claim_tells_the_caller_nothing_of_that_claim() -> None:
    world = World()
    bound_by_prefix(world, {"ledger": LEDGER_DOCS, "services/payments": PROJECT})
    held = await world.claim(ANA, "ledger/**")
    world.store.hidden_projects.add(LEDGER_DOCS)

    paths = ["ledger/q4.md", "services/payments/api.py"]
    result = await world.service.check(BEN, source_id=SOURCE, branch=None, paths=paths)

    assert [(found.answer, found.claims) for found in result.paths] == [
        (PathAnswer.NOT_COORDINATED, ()),
        (PathAnswer.OK, ()),
    ]
    assert held.claim.id not in [claim.id for found in result.paths for claim in found.claims]


async def test_conflicts_in_an_advising_and_an_enforcing_project_enforce() -> None:
    world = World()
    bound_by_prefix(world, {"ledger": LEDGER_DOCS, "services/payments": PROJECT}, advising=frozenset({LEDGER_DOCS}))
    await world.claim(ANA, "ledger/**")
    await world.claim(ANA, "services/payments/**")

    paths = ["README.md", "ledger/q4.md", "services/payments/api.py"]
    result = await world.service.check(BEN, source_id=SOURCE, branch=None, paths=paths)

    assert [found.answer for found in result.paths] == [
        PathAnswer.NOT_COORDINATED,
        PathAnswer.CONFLICT,
        PathAnswer.CONFLICT,
    ]
    assert result.enforcement is Enforcement.ENFORCE


async def test_a_claim_whose_patterns_lie_in_two_projects_is_refused_naming_the_other_projects_pattern() -> None:
    """Ana claims a payments pattern and a ledger pattern at once: each pattern resolves to its own project, so the
    claim is refused at the ledger pattern and nothing is held."""
    world = World()
    bound_by_prefix(world, {"ledger": LEDGER_DOCS, "services/payments": PROJECT})

    with pytest.raises(ValidationFailed) as refused:
        await world.claim(ANA, "services/payments/**", "ledger/**")

    assert [error["pointer"] for error in refused.value.extensions["errors"]] == ["/resource/patterns/1"]
    assert world.store.rows == {}


async def test_a_move_into_another_project_does_not_extend_the_claim_there() -> None:
    world = World()
    bound_by_prefix(world, {"ledger": LEDGER_DOCS, "services/payments": PROJECT})
    await world.claim(ANA, "services/payments/**")

    moved = await world.service.extend_by_move(ANA, source_id=SOURCE, moves=[("services/payments/x.py", "ledger/x.py")])
    result = await world.service.check(BEN, source_id=SOURCE, branch=None, paths=["ledger/x.py"])

    assert (moved, [found.answer for found in result.paths]) == ([], [PathAnswer.OK])


async def test_a_first_path_in_a_project_the_caller_cannot_see_answers_not_coordinated_and_fails_nothing() -> None:
    world = World()
    bound_by_prefix(world, {"ledger": LEDGER_DOCS, "services/payments": PROJECT})
    world.store.hidden_projects.add(LEDGER_DOCS)

    result = await world.service.check(
        BEN, source_id=SOURCE, branch=None, paths=["ledger/q4.md", "services/payments/api.py"]
    )

    assert [(found.path, found.answer) for found in result.paths] == [
        ("ledger/q4.md", PathAnswer.NOT_COORDINATED),
        ("services/payments/api.py", PathAnswer.OK),
    ]


async def test_a_check_reports_the_callers_ended_claims_as_lost_and_nothing_about_others() -> None:
    world = World()
    released = await world.claim(ANA, "src/api/**")
    await world.service.release(ANA, released.claim.id, released.claim.fencing_token)
    expiring = await world.claim(ANA, "lib/**")
    foreign = await world.claim(BEN, "docs/**")
    world.store.lease_ends[ANA.session_id] = START + dt.timedelta(minutes=1)  # type: ignore[index]
    world.clock.advance(minutes=2)
    result = await world.service.check(
        ANA,
        source_id=SOURCE,
        branch="main",
        paths=["README.md"],
        held_tokens=[
            HeldToken(released.claim.id, released.claim.fencing_token or 0),
            HeldToken(expiring.claim.id, expiring.claim.fencing_token or 0),
            HeldToken(foreign.claim.id, foreign.claim.fencing_token or 0),
        ],
    )
    assert [(lost.claim_id, lost.reason) for lost in result.lost] == [
        (released.claim.id, "released"),
        (expiring.claim.id, "expired"),
        (foreign.claim.id, "released"),
    ]
    assert result.lost[2].successor is None


async def test_a_check_refuses_more_than_ten_thousand_paths_and_invalid_paths() -> None:
    world = World()
    with pytest.raises(ValidationFailed) as many:
        await world.service.check(ANA, source_id=SOURCE, branch=None, paths=["a"] * 10_001)
    assert many.value.slug == "too-many-paths"
    with pytest.raises(ValidationFailed) as invalid:
        await world.service.check(ANA, source_id=SOURCE, branch=None, paths=["../etc"])
    assert invalid.value.slug == "invalid-path"


async def test_auto_claim_claims_the_free_paths_of_a_check_and_only_intent_inside_anothers_claim() -> None:
    """R8.3: the project advises, so the path inside Ben's claim gets an intent claim, never a second exclusive one."""
    world = World()
    await world.claim(BEN, "docs/**")
    result = await world.service.check(
        ANA, source_id=SOURCE, branch=None, paths=["src/a.py", "docs/a.md"], auto_claim=True
    )
    assert [(claimed.outcome, claimed.claim.mode) for claimed in result.claimed] == [
        (Outcome.GRANT, Mode.EXCLUSIVE),
        (Outcome.WARN, Mode.INTENT),
    ]
    assert all(claimed.claim.auto for claimed in result.claimed)


async def test_more_than_one_hundred_patterns_are_refused() -> None:
    world = World()
    with pytest.raises(ValidationFailed) as refused:
        await world.claim(ANA, *[f"p{n}" for n in range(101)])
    assert refused.value.slug == "too-many-patterns"


async def test_a_claim_needs_a_session() -> None:
    world = World()
    with pytest.raises(ValidationFailed) as refused:
        await world.claim(principal("ana", session=False), "src/**")
    assert refused.value.slug == "session-required"


async def test_a_device_token_claiming_for_its_members_session_journals_the_grant_in_that_session() -> None:
    world = World()
    hook = principal("ana")  # the token Ana's agent's hooks hold, bound to her session
    world.store.add_session(hook, "claude-code")
    cli = dataclasses.replace(principal("ana", session=False), trust=TrustLevel.DEVICE_CLI)  # her device token
    spec = ClaimSpec(
        kind=ResourceKind.PATH,
        mode=Mode.EXCLUSIVE,
        source_id=SOURCE,
        patterns=("src/api/users.py",),
        session_id=hook.session_id,
    )

    result = await world.service.request(cli, spec)

    assert (result.outcome, result.claim.holder.session_id) == (Outcome.GRANT, hook.session_id)
    entries = [entry for chain in world.journal_store.entries_by_chain.values() for entry in chain]
    (granted,) = [entry for entry in entries if entry.type == "claim.granted"]
    who = granted.attribution
    assert (who.session_id, who.member_id, who.trust) == (hook.session_id, hook.member_id, TrustLevel.DEVICE_CLI)


async def test_item_locks_are_member_bound_and_their_expiry_is_a_fact() -> None:
    world = World()
    item = uuid.uuid4()
    lock = await world.service.lock_item(ANA, item_id=item, project_id=PROJECT, branch="feat/x")
    assert lock.claim.lease_end == START + dt.timedelta(hours=8)
    same_member = principal("ana-laptop", member="ana")
    again = await world.service.lock_item(same_member, item_id=item, project_id=PROJECT, branch="feat/x")
    assert again.outcome is Outcome.RENEWED
    with pytest.raises(Conflict) as locked:
        await world.service.lock_item(BEN, item_id=item, project_id=PROJECT, branch=None)
    assert locked.value.slug == "item-locked"
    world.clock.advance(hours=8)
    await world.service.sweep_scope(ORG, f"item:{item}", Attribution.system(ORG))
    assert any(isinstance(fact, ItemLockExpired) and fact.item_id == item for fact in world.seen)


async def test_a_waiter_promoted_inside_a_request_blocks_that_request() -> None:
    """The waiter granted by lazy expiry gets its session lease extended in the same transaction; the decision
    that follows must see it as live, or the request would be granted beside it."""
    world = World()
    held = await world.claim(BEN, "src/**")
    waiting = await world.claim(CAI, "src/**", wait=True)
    assert waiting.outcome is Outcome.QUEUE
    world.clock.advance(minutes=11)
    late = await world.claim(ANA, "src/**")
    assert world.store.rows[held.claim.id].state is ClaimState.EXPIRED
    assert world.store.rows[waiting.claim.id].state is ClaimState.GRANTED
    assert late.outcome is Outcome.DENY
    assert late.conflicts[0].id == waiting.claim.id


async def test_a_waiter_is_promoted_only_against_its_own_candidates_not_the_requests() -> None:
    """A request on src/d1/f2 reads the waiter on src/d1/** as a candidate but not the grant on src/d1/f1 that
    blocks it: promotion inside the request must not grant the waiter past that grant (claims.md P8)."""
    world = World()
    held = await world.claim(BEN, "src/d1/f1")
    waiter = await world.claim(CAI, "src/d1/**", wait=True)
    assert waiter.outcome is Outcome.QUEUE
    await world.claim(ANA, "src/d1/f2")
    assert world.store.rows[waiter.claim.id].state is ClaimState.WAITING
    assert world.store.rows[held.claim.id].state is ClaimState.GRANTED


STUDY = "https://acme.sharepoint.com/sites/research/Market%20study.docx"


def study(*heading: str) -> ClaimSpec:
    """The study document, or one of its sections, claimed with wait."""
    if not heading:
        return ClaimSpec(kind=ResourceKind.DOC, doc_uri=STUDY, project_id=PROJECT, wait=True)
    part = PartSpec(scheme="heading", path=heading)
    return ClaimSpec(kind=ResourceKind.DOC_PART, doc_uri=STUDY, project_id=PROJECT, part=part, wait=True)


async def test_a_claim_on_the_whole_document_waits_behind_another_agents_section_and_its_own_waiting_claim() -> None:
    """AC-206 (R43.2, R46.3): Ana's agent holds Market sizing/Europe; Ben's agent claims Europe/Spain, then Asia, then
    the whole document, each with wait. The first waits behind Ana's section, the second is granted, the third waits
    behind both; when Ana releases, Ben's claims are granted in that order."""
    world = World()
    europe = await world.service.request(ANA, study("Market sizing", "Europe"))
    spain = await world.service.request(BEN, study("Market sizing", "Europe", "Spain"))
    asia = await world.service.request(BEN, study("Market sizing", "Asia"))
    whole = await world.service.request(BEN, study())
    assert (spain.outcome, spain.position, [c.id for c in spain.conflicts]) == (Outcome.QUEUE, 1, [europe.claim.id])
    assert asia.outcome is Outcome.GRANT
    assert (whole.outcome, whole.position) == (Outcome.QUEUE, 2)
    queued = [e for chain in world.journal_store.entries_by_chain.values() for e in chain if e.type == "claim.queued"]
    assert [entry.payload["blocked_by"] for entry in queued][-1] == [str(europe.claim.id), str(spain.claim.id)]
    await world.service.release(ANA, europe.claim.id, europe.claim.fencing_token)
    granted = [world.store.rows[spain.claim.id], world.store.rows[whole.claim.id]]
    assert [claim.state for claim in granted] == [ClaimState.GRANTED, ClaimState.GRANTED]
    tokens = [claim.fencing_token or 0 for claim in granted]
    assert 0 < tokens[0] < tokens[1], "Spain first, then the whole document"


FORECAST = "https://acme.sharepoint.com/sites/finance/forecast.xlsx"


def forecast(sheet: str, cells: str | None = None) -> ClaimSpec:
    """A sheet of the forecast, or a range of its cells, claimed without waiting."""
    part = PartSpec(scheme="range", sheet=sheet, range=cells) if cells else PartSpec(scheme="sheet", sheet=sheet)
    return ClaimSpec(kind=ResourceKind.DOC_PART, doc_uri=FORECAST, project_id=PROJECT, part=part)


async def test_cell_ranges_conflict_only_when_they_share_a_cell_and_a_sheet_covers_its_ranges() -> None:
    """AC-207 (R43.2): Ben holds Summary!B2:D40 of the forecast; Cara's D40:F50 shares the cell D40 and the sheet
    Summary holds it, so both conflict with Ben's claim, while E1:E10 shares no cell and is granted."""
    world = World()
    held = await world.service.request(BEN, forecast("Summary", "B2:D40"))
    sharing = await world.service.request(CAI, forecast("Summary", "D40:F50"))
    apart = await world.service.request(CAI, forecast("Summary", "E1:E10"))
    sheet = await world.service.request(CAI, forecast("Summary"))
    assert held.outcome is Outcome.GRANT
    assert (sharing.outcome, [claim.id for claim in sharing.conflicts]) == (Outcome.DENY, [held.claim.id])
    assert apart.outcome is Outcome.GRANT
    assert (sheet.outcome, held.claim.id in [claim.id for claim in sheet.conflicts]) == (Outcome.DENY, True)


def orders(**partition: str) -> ClaimSpec:
    """The warehouse's sales.orders, or one partition of it, claimed exclusive without waiting."""
    pairs = tuple({"key": key, "value": value} for key, value in partition.items())
    dataset = DatasetSpec("postgres://warehouse.acme.example:5432", "sales.orders", pairs)
    return ClaimSpec(kind=ResourceKind.DATASET, dataset=dataset, project_id=PROJECT)


async def test_a_partition_covers_the_partitions_that_add_keys_to_it_and_no_other() -> None:
    """AC-208 (R43.3): Ana holds region=eu of sales.orders; Ben's region=eu/date=2026-12-01 adds a key to it and
    conflicts, while region=us agrees on no shared key and is granted."""
    world = World()
    held = await world.service.request(ANA, orders(region="eu"))
    narrower = await world.service.request(BEN, orders(region="eu", date="2026-12-01"))
    other = await world.service.request(BEN, orders(region="us"))
    assert held.outcome is Outcome.GRANT
    assert (narrower.outcome, [claim.id for claim in narrower.conflicts]) == (Outcome.DENY, [held.claim.id])
    assert other.outcome is Outcome.GRANT


async def test_a_release_grants_a_waiter_only_when_nothing_else_still_blocks_it() -> None:
    world = World()
    released = await world.claim(BEN, "src/d1/f1")
    await world.claim(CAI, "src/d2/**")
    waiter = await world.claim(ANA, "src/**", wait=True)
    assert waiter.outcome is Outcome.QUEUE
    await world.service.release(BEN, released.claim.id, released.claim.fencing_token)
    assert world.store.rows[waiter.claim.id].state is ClaimState.WAITING


async def test_a_waiter_promoted_by_a_lazy_expiry_is_listed_to_the_request_that_caused_it() -> None:
    world = World()
    lapsing = await world.claim(ANA, "src/a.py")
    waiter = await world.claim(BEN, "src/a.py", mode=Mode.SHARED, wait=True)
    assert waiter.outcome is Outcome.QUEUE
    world.store.lease_ends[ANA.session_id] = START + dt.timedelta(minutes=1)  # type: ignore[index]
    world.store.lease_ends[BEN.session_id] = START + dt.timedelta(hours=1)  # type: ignore[index]
    world.clock.advance(minutes=2)
    result = await world.claim(CAI, "src/a.py", mode=Mode.SHARED)
    assert world.store.rows[lapsing.claim.id].state is ClaimState.EXPIRED
    assert world.store.rows[waiter.claim.id].state is ClaimState.GRANTED
    assert result.outcome is Outcome.GRANT
    assert [claim.id for claim in result.listed] == [waiter.claim.id]


async def test_a_work_only_token_locks_work_items_but_claims_nothing_else() -> None:
    world = World()
    worker = principal("worker")
    worker = worker.__class__(
        **{**{f: getattr(worker, f) for f in worker.__slots__}, "scopes": frozenset({Scope.WORK})}
    )
    with pytest.raises(Forbidden) as refused:
        await world.claim(worker, "src/**")
    assert refused.value.slug == "insufficient-scope"
    item = uuid.uuid4()
    lock = await world.service.lock_item(worker, item_id=item, project_id=PROJECT, branch="feat/x")
    assert lock.claim.item_id == item


async def test_a_claims_reason_is_one_stored_text_that_the_claim_its_entry_and_a_conflict_answer_share() -> None:
    world = World()
    held = await world.claim(ANA, "docs/**", reason="rewriting the guide")
    stored = world.store.rows[held.claim.id].reason
    assert stored is not None
    assert stored.text_id is not None, "the claim row names its reason's text, so a later read can load it"
    (entry,) = [e for entries in world.journal_store.entries_by_chain.values() for e in entries]
    assert entry.text_refs[0][:2] == ("reason", stored.text_id), "the grant entry references the same text"
    denied = await world.claim(BEN, "docs/guide.md", reason="a typo in the guide")
    assert denied.outcome is Outcome.DENY
    conflict = denied.conflicts[0]
    assert conflict.reason is not None
    assert (conflict.reason.text, conflict.reason.text_id) == ("rewriting the guide", stored.text_id)
    own = world.store.rows[denied.claim.id].reason
    assert own is not None
    assert own.text_id is not None, "a denied request keeps its own reason as a stored text"
