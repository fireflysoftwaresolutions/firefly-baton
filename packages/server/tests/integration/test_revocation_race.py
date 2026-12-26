"""What a revocation ends, on PostgreSQL 17 with row-level security (claims.md P13, ADR 0052 decisions 1 and 2,
EC-138): the claim, session, handoff and journal repositories are the real ones, with the claim, handoff and session
services over them and execution's own gateway to coordination; only the people, the inbox and the references are
in memory.

Ana's coding session on her laptop ana-mbp holds ``src/api/**`` and the ``q4-report`` deliverable, and hands
``src/api/**`` to Ben.
Revoking the laptop ends the session in the revoking unit: both claims end ``device_lost`` naming the laptop, the
carried one naming the handoff too. The handoff stays proposed without that claim, its version moves, and
``handoff.claims_released`` records it; Ben hears once. An accept and a revocation that race serialize on the
claim's scope lock, so whoever holds the claim when the revocation commits decides its fate, in either order.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any, cast

import pytest
from pyfly.container import Provider
from pyfly.context import ApplicationContext

from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.coordination.application.api import CoordinationApi, HeldToken
from baton_server.coordination.application.claims import ClaimService, ClaimSpec
from baton_server.coordination.application.revocations import DeviceRevocations
from baton_server.coordination.application.views import ClaimViews
from baton_server.coordination.domain.claims import ClaimState, ResourceKind
from baton_server.coordination.domain.events import CarriedClaimsReleased
from baton_server.execution.adapters.persistence.execution import (
    SqlActivities,
    SqlLanes,
    SqlNotices,
    SqlRuns,
    SqlSessionLog,
    SqlSessions,
    SqlStatusBlocks,
)
from baton_server.execution.application.gateways import CoordinationClaims
from baton_server.execution.application.handoff_reactions import HandoffRuns, ParkedClaimAdoption
from baton_server.execution.application.ports import SessionProject
from baton_server.execution.application.sessions import RevokedSessions, SessionService, SessionStartRequest
from baton_server.execution.domain.sessions import EndReason
from baton_server.handoffs.adapters.persistence.handoffs import SqlHandoffs
from baton_server.handoffs.application.api import HandoffsApi
from baton_server.handoffs.application.bodies import HandoffBodies
from baton_server.handoffs.application.ports import RunFacts, SessionFacts
from baton_server.handoffs.application.services import HandoffService, HandoffSpec, ReceiverSpec
from baton_server.handoffs.domain.events import HandoffAccepted
from baton_server.handoffs.domain.handoffs import Handoff, HandoffState, ReceiverKind
from baton_server.identity.domain.devices import Agent
from baton_server.identity.domain.events import DeviceRevoked
from baton_server.identity.domain.organization import Organization as OrganizationRecord
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.test_handoff_flow import REPOSITORIES, Ben, GitProject, caller, second_member
from packages.server.tests.integration.units import in_unit, slice_of
from packages.server.tests.unit.coordination.fakes import MemoryItems
from packages.server.tests.unit.execution.fakes import Identity, Ledger, Projects
from packages.server.tests.unit.handoffs.fakes import (
    MemoryHandoffItems,
    MemoryInbox,
    MemoryPeople,
    MemoryProjects,
    MemorySessions,
)
from packages.server.tests.unit.handoffs.world import Views
from packages.server.tests.web.support import FakeReferences

STEP = 10.0
"""Seconds any one wait for a lock may take before the test fails instead of hanging."""


class Given[T]:
    """``Provider[T]`` as the container hands it to execution's gateway."""

    def __init__(self, value: T) -> None:
        self._value = value

    def get(self) -> T:
        return self._value


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, pool_size=6) as started:
        yield started


@dataclasses.dataclass
class Revocation:
    org: Any
    ben: Ben
    claims: ClaimService
    handoffs: HandoffService
    sessions: SessionService
    executions: MemorySessions
    inbox: MemoryInbox
    facts: FactBus

    async def unit(self, member: uuid.UUID, work: Any) -> Any:
        return await in_unit(TransactionSettings(self.org.id, member, "revocation"), work)

    async def revoke_laptop(self, session_id: uuid.UUID) -> RevokedSessions:
        """Ana's laptop is revoked, not reported lost: execution ends its sessions ``token_revoked`` and names the
        device, as its device.revoked listener does."""
        return await self.unit(
            self.org.member_id,
            lambda: self.sessions.end_revoked(
                self.org.id, [session_id], EndReason.TOKEN_REVOKED, device_id=self.org.device_id
            ),
        )

    async def accept(self, handoff_id: uuid.UUID) -> Handoff:
        """Ben accepts from the console, where no coding session of his is live, so the claims park for him."""
        console = caller(self.org, self.ben.member_id, None)
        return await self.unit(self.ben.member_id, lambda: self.handoffs.accept(console, handoff_id, None))


def revocation_for(org: Any, ben: Ben) -> Revocation:
    clock = PostgresDatabaseClock()
    texts = TextRepository()
    journal = Journal(JournalRepository(), clock, reader=ChainRepository(), texts=texts, text_writer=texts)
    facts = FactBus()
    claims = ClaimService(ClaimRepository(), ClaimRepository(), SqlSessions(), GitProject(org), journal, facts, clock)
    references = FakeReferences()
    references.person(org.member_id, "Ana")
    references.person(ben.member_id, "Ben")
    views = ClaimViews(references, ClaimRepository(), MemoryItems(), clock)
    coordination = CoordinationApi(claims, ClaimRepository(), clock, views=cast("Provider[ClaimViews]", Views(views)))
    people = MemoryPeople()
    people.member_ids |= {org.member_id, ben.member_id}
    people.device_names[org.device_id] = "ana-mbp"
    executions = MemorySessions()
    inbox = MemoryInbox()
    handoffs = HandoffService(
        SqlHandoffs(),
        coordination,
        people,
        executions,
        MemoryHandoffItems(),
        MemoryProjects(org.project_id),
        inbox,
        journal,
        facts,
        references,
        clock,
    )
    facts.subscribe(CarriedClaimsReleased, HandoffsApi(handoffs, cast(HandoffBodies, None)).on_carried_claims_released)
    organization, _ = OrganizationRecord.found(
        org_id=org.id, slug=org.slug, name="Test organization", default_team_id=org.team_id, now=dt.datetime.now(dt.UTC)
    )
    identity = Identity(organization, lambda: dt.datetime.now(dt.UTC))
    for member, agent in ((org.member_id, org.agent_id), (ben.member_id, ben.agent_id)):
        identity.known_agents[(member, "claude-code", "")] = Agent(
            org_id=org.id,
            id=agent,
            host_kind="claude-code",
            label="",
            created_at=dt.datetime.now(dt.UTC),
            member_id=member,
        )
    project = SessionProject(org.project_id, org.source_id, f"{org.slug}/repo", dt.timedelta(minutes=10))
    sessions = SessionService(
        SqlSessions(),
        SqlLanes(),
        SqlActivities(),
        SqlRuns(),
        SqlStatusBlocks(),
        SqlSessionLog(),
        SqlNotices(),
        Projects(project),
        identity,
        CoordinationClaims(cast("Provider[CoordinationApi]", Given(coordination)), clock),
        Ledger(),
        journal,
        clock,
        ParkedClaimAdoption(coordination),
    )
    return Revocation(org, ben, claims, handoffs, sessions, executions, inbox, facts)


@dataclasses.dataclass(frozen=True)
class Handed:
    session_id: uuid.UUID
    carried: uuid.UUID
    kept: uuid.UUID
    handoff_id: uuid.UUID


async def ana_hands_ben_her_api_claim(flow: Revocation) -> Handed:
    org = flow.org
    start = SessionStartRequest(host_kind="claude-code", host_session_id="ana-1", remote=f"github.com/{org.slug}/repo")
    started = await flow.unit(
        org.member_id, lambda: flow.sessions.start(caller(org, org.member_id, org.device_id), start)
    )
    ana = caller(org, org.member_id, org.device_id, started.session.id)
    flow.executions.sessions[started.session.id] = SessionFacts(started.session.id, org.member_id, org.project_id)

    async def claim(spec: ClaimSpec) -> Any:
        return (await flow.unit(org.member_id, lambda: flow.claims.request(ana, spec))).claim

    # The deliverable is a scope of its own, so the carried claim's scope is the revocation's to find (P13).
    report = ClaimSpec(
        kind=ResourceKind.NAMED, named_kind="deliverable", named_name="q4-report", project_id=org.project_id
    )
    carried = await claim(ClaimSpec(kind=ResourceKind.PATH, source_id=org.source_id, patterns=("src/api/**",)))
    kept = await claim(report)
    spec = HandoffSpec(
        receiver=ReceiverSpec(ReceiverKind.MEMBER, member_id=flow.ben.member_id),
        context={"next_steps": "finish the refund tests"},
        claims=(HeldToken(carried.id, carried.fencing_token or 0),),
    )
    proposed = await flow.unit(org.member_id, lambda: flow.handoffs.propose(ana, spec))
    return Handed(started.session.id, carried.id, kept.id, proposed.id)


async def claim_rows(baton: Any, org: Any, *ids: uuid.UUID) -> dict[uuid.UUID, tuple[Any, ...]]:
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT id, state, ended_reason, carried_by_handoff_id, lease_class, holder_member_id FROM baton.claims "
            "WHERE org_id = $1 AND (id = ANY($2::uuid[]) OR predecessor_claim_id = ANY($2::uuid[]))",
            org.id,
            list(ids),
        )
    return {
        row["id"]: (
            row["state"],
            row["ended_reason"],
            row["carried_by_handoff_id"],
            row["lease_class"],
            row["holder_member_id"],
        )
        for row in rows
    }


async def entries(baton: Any, org: Any, *types: str) -> list[tuple[str, str, dict[str, Any]]]:
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT type, subject_id, payload FROM baton.journal_entries "
            "WHERE org_id = $1 AND type = ANY($2::text[]) ORDER BY recorded_at, seq",
            org.id,
            list(types),
        )
    return [(row["type"], row["subject_id"], _payload(row["payload"])) for row in rows]


def _payload(value: Any) -> dict[str, Any]:
    return json.loads(value) if isinstance(value, str) else dict(value)


async def stored_handoff(baton: Any, org: Any, handoff_id: uuid.UUID) -> tuple[str, int, list[uuid.UUID]]:
    async with baton.transaction("baton_app", org.id) as connection:
        row = await connection.fetchrow(
            "SELECT state, version FROM baton.handoffs WHERE org_id = $1 AND id = $2", org.id, handoff_id
        )
        claims = await connection.fetch(
            "SELECT ref_id FROM baton.handoff_items WHERE org_id = $1 AND handoff_id = $2 AND kind = 'claim'",
            org.id,
            handoff_id,
        )
    assert row is not None
    return row["state"], row["version"], [claim["ref_id"] for claim in claims]


@contextlib.asynccontextmanager
async def scope_held(baton: Any, org: Any, scope: str) -> AsyncIterator[None]:
    """Hold one claim scope's lock in a transaction of its own, so the procedures that need it queue behind it in
    the order they ask; leaving releases it."""
    async with baton.connect("baton_app") as connection, connection.transaction():
        await connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", f"baton:claim-scope:{org.id}:{scope}"
        )
        yield


async def waiting_for_scope_locks(baton: Any, count: int) -> None:
    """Return once ``count`` transactions wait for an advisory lock (each poll is one round trip)."""
    async with baton.connect() as observer:
        while await observer.fetchval("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted") < (
            count
        ):
            pass


async def test_revoking_the_senders_laptop_releases_what_its_session_holds_and_the_handoff_keeps_the_work(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    org = organization
    flow = revocation_for(org, await second_member(baton, org))
    handed = await ana_hands_ben_her_api_claim(flow)

    ended = await flow.revoke_laptop(handed.session_id)

    assert (ended.sessions_ended, ended.claims_released) == (1, 2), "device.revoked counts both"
    rows = await claim_rows(baton, org, handed.carried, handed.kept)
    assert {claim: row[:3] for claim, row in rows.items()} == {
        handed.carried: ("released", "device_lost", None),
        handed.kept: ("released", "device_lost", None),
    }, "a revocation never ends a claim session_end, and a released claim is carried by nothing"
    released = {subject: payload for _, subject, payload in await entries(baton, org, "claim.released")}
    assert {subject: {k: v for k, v in p.items() if k != "after"} for subject, p in released.items()} == {
        str(handed.carried): {"reason": "device_lost", "device": str(org.device_id), "handoff": str(handed.handoff_id)},
        str(handed.kept): {"reason": "device_lost", "device": str(org.device_id)},
    }
    (left,) = await entries(baton, org, "handoff.claims_released")
    _, subject, payload = left
    assert (subject, payload["claims"], payload["reason"], payload["device"]) == (
        str(handed.handoff_id),
        [str(handed.carried)],
        "device_lost",
        str(org.device_id),
    )
    assert (payload["after"]["state"], payload["after"]["claims"], payload["after"]["version"]) == ("proposed", [], 2)
    assert await stored_handoff(baton, org, handed.handoff_id) == ("proposed", 2, [])
    (session_end,) = await entries(baton, org, "session.ended")
    assert (session_end[2]["reason"], session_end[2]["claims_released"]) == ("token_revoked", 2)
    order = [kind for kind, _, _ in await entries(baton, org, "claim.released", "handoff.claims_released")]
    assert order == ["claim.released", "claim.released", "handoff.claims_released"], "the handoff after its claims"
    (told,) = flow.inbox.of(flow.ben.member_id)[-1:]
    assert told.summary == "1 claim left Ana's handoff because Ana's device ana-mbp was revoked: src/api/**"


async def test_an_accept_that_commits_first_parks_the_claim_and_the_revocation_leaves_it(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    org = organization
    flow = revocation_for(org, await second_member(baton, org))
    handed = await ana_hands_ben_her_api_claim(flow)

    async with scope_held(baton, org, f"path:{org.source_id}"):
        accepting = asyncio.create_task(flow.accept(handed.handoff_id))
        await asyncio.wait_for(waiting_for_scope_locks(baton, 1), STEP)
        revoking = asyncio.create_task(flow.revoke_laptop(handed.session_id))
        await asyncio.wait_for(waiting_for_scope_locks(baton, 2), STEP)
    accepted, ended = await asyncio.wait_for(asyncio.gather(accepting, revoking), STEP)

    assert accepted.state is HandoffState.ACCEPTED
    assert (ended.sessions_ended, ended.claims_released) == (1, 1), (
        "only the claim Ana still held: the q4-report deliverable"
    )
    rows = await claim_rows(baton, org, handed.carried)
    (parked,) = [row for claim, row in rows.items() if claim != handed.carried]
    assert rows[handed.carried][:2] == ("transferred", "transferred")
    assert (parked[0], parked[3], parked[4]) == ("granted", "parked", flow.ben.member_id), "Ben's now; it stays"
    assert await entries(baton, org, "handoff.claims_released") == []
    assert (await stored_handoff(baton, org, handed.handoff_id))[:2] == ("accepted", 2)
    assert not any("left Ana's handoff" in told.summary for told in flow.inbox.of(flow.ben.member_id))


async def test_a_revocation_that_commits_first_takes_the_claim_out_before_the_accept_reads_it(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    org = organization
    flow = revocation_for(org, await second_member(baton, org))
    handed = await ana_hands_ben_her_api_claim(flow)

    async with scope_held(baton, org, f"path:{org.source_id}"):
        revoking = asyncio.create_task(flow.revoke_laptop(handed.session_id))
        await asyncio.wait_for(waiting_for_scope_locks(baton, 1), STEP)
        accepting = asyncio.create_task(flow.accept(handed.handoff_id))
        await asyncio.wait_for(waiting_for_scope_locks(baton, 2), STEP)
    ended, accepted = await asyncio.wait_for(asyncio.gather(revoking, accepting), STEP)

    assert (ended.sessions_ended, ended.claims_released) == (1, 2)
    rows = await claim_rows(baton, org, handed.carried)
    assert rows == {handed.carried: ("released", "device_lost", None, "session", org.member_id)}, "nothing parked"
    assert (accepted.state, accepted.claims_parked_until) == (HandoffState.ACCEPTED, None)
    (left,) = await entries(baton, org, "handoff.claims_released")
    assert left[2]["after"]["version"] == 2
    assert await stored_handoff(baton, org, handed.handoff_id) == ("accepted", 3, [])
    (accept_entry,) = await entries(baton, org, "handoff.accepted")
    assert accept_entry[2]["new_claims"] == [], "the accept found no claim left to move"


async def test_a_lost_laptop_releases_the_claim_an_ended_sessions_handoff_carries_and_the_accept_takes_only_the_run(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    """AC-389: Ana's session on her laptop hands Ben her claim, her run and its context, then ends; Raj waits for the
    claim. Marking the laptop lost releases it, journaled with the revocation as its cause, and Raj is granted it;
    the handoff stays proposed to Ben with the run and the context and without the claim, and Ben's accept makes him
    the run's owner and transfers no claim."""
    org = organization
    flow = revocation_for(org, await second_member(baton, org))
    flow.facts.subscribe(HandoffAccepted, HandoffRuns(SqlRuns(), flow.handoffs._journal).on_handoff_accepted)
    start = SessionStartRequest(host_kind="claude-code", host_session_id="ana-1", remote=f"github.com/{org.slug}/repo")
    started = await flow.unit(
        org.member_id, lambda: flow.sessions.start(caller(org, org.member_id, org.device_id), start)
    )
    ana = caller(org, org.member_id, org.device_id, started.session.id)
    flow.executions.sessions[started.session.id] = SessionFacts(started.session.id, org.member_id, org.project_id)
    run = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        goal = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
            "VALUES ($1, $2, 'goal', $3, 'DE fee screening', $4, $5)",
            org.id,
            goal,
            org.member_id,
            b"s" * 16,
            b"c" * 32,
        )
        await connection.execute(
            "INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            org.id,
            run,
            started.session.id,
            org.member_id,
            org.project_id,
            goal,
        )
    flow.executions.run_rows[run] = RunFacts(run, org.member_id, org.project_id)
    path = ClaimSpec(kind=ResourceKind.PATH, source_id=org.source_id, patterns=("src/api/**",))
    held = (await flow.unit(org.member_id, lambda: flow.claims.request(ana, path))).claim
    context_text = "Sources screened up to the Bundesbank's 2026 tables"
    spec = HandoffSpec(
        receiver=ReceiverSpec(ReceiverKind.MEMBER, member_id=flow.ben.member_id),
        context={"next_steps": context_text},
        claims=(HeldToken(held.id, held.fencing_token or 0),),
        run_ids=(run,),
    )
    proposed = await flow.unit(org.member_id, lambda: flow.handoffs.propose(ana, spec))
    await flow.unit(org.member_id, lambda: flow.sessions.end(ana, started.session.id, reason=EndReason.HOST_END))
    raj = await second_member(baton, org)
    rajs_session = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, source_id, "
            "host_kind, liveness, trust, lease_end) VALUES ($1, $2, $3, $4, $5, $6, $7, 'claude-code', 'heartbeat', "
            "'device_hook', now() + interval '1 hour')",
            org.id,
            rajs_session,
            raj.member_id,
            raj.agent_id,
            raj.device_id,
            org.project_id,
            org.source_id,
        )
    waits = dataclasses.replace(path, patterns=("src/api/users.py",), wait=True)
    rajs = caller(org, raj.member_id, raj.device_id, rajs_session)
    waiter = (await flow.unit(raj.member_id, lambda: flow.claims.request(rajs, waits))).claim
    assert waiter.state is ClaimState.WAITING

    fact = DeviceRevoked(org_id=org.id, device_id=org.device_id, lost=True)
    await flow.unit(org.member_id, lambda: DeviceRevocations(flow.claims).on_device_revoked(fact))

    rows = await claim_rows(baton, org, held.id, waiter.id)
    assert (rows[held.id][:3], rows[waiter.id][0]) == (("released", "device_lost", None), "granted")
    released = {subject: p for _, subject, p in await entries(baton, org, "claim.released")}
    assert (released[str(held.id)]["reason"], released[str(held.id)]["device"]) == ("device_lost", str(org.device_id))
    assert await stored_handoff(baton, org, proposed.id) == ("proposed", 2, [])
    async with baton.transaction("baton_app", org.id) as connection:
        context_body = await connection.fetchval(
            "SELECT t.body FROM baton.handoffs h JOIN baton.texts t ON t.org_id = h.org_id "
            "AND t.id = (h.context ->> 'next_steps')::uuid WHERE h.org_id = $1 AND h.id = $2",
            org.id,
            proposed.id,
        )
        runs = await connection.fetch(
            "SELECT ref_id FROM baton.handoff_items WHERE org_id = $1 AND handoff_id = $2 AND kind = 'run'",
            org.id,
            proposed.id,
        )
    assert (context_body, [row["ref_id"] for row in runs]) == (context_text, [run])

    accepted = await flow.accept(proposed.id)

    assert (accepted.state, accepted.claims_parked_until) == (HandoffState.ACCEPTED, None)
    (accept_entry,) = await entries(baton, org, "handoff.accepted")
    assert accept_entry[2]["new_claims"] == []
    assert await entries(baton, org, "claim.transferred") == []
    async with baton.transaction("baton_app", org.id) as connection:
        owner = await connection.fetchval(
            "SELECT owner_member_id FROM baton.progress_runs WHERE org_id = $1 AND id = $2", org.id, run
        )
    assert owner == flow.ben.member_id
