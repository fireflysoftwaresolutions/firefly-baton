"""Ledger use cases on in-memory ports: results and checks, approvals, merges, the trace walk and links, accounting."""

import dataclasses
import datetime as dt
import uuid
from typing import cast

import pytest
from pyfly.container import Provider

from baton_protocol.ids import decode, encode
from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import Entry
from baton_server.ledger.application.access import LedgerAccess
from baton_server.ledger.application.accounting import AccountingService
from baton_server.ledger.application.api import EvidenceKind, LedgerApi, approval_evidence
from baton_server.ledger.application.bodies import LedgerBodies
from baton_server.ledger.application.commands import (
    AccountingEstimates,
    AccountingTime,
    ApproveResult,
    CreateTraceLink,
    GetResult,
    ListResults,
    RecordCheck,
    RecordResult,
    RejectResult,
    WalkTrace,
)
from baton_server.ledger.application.findings import FindingService
from baton_server.ledger.application.handlers import GetResultHandler, RecordResultHandler
from baton_server.ledger.application.marks import MarkReader
from baton_server.ledger.application.ports import (
    FindingRepository,
    NodeFacts,
    Planned,
    ProducingSession,
    TraceEdge,
    WorkSite,
)
from baton_server.ledger.application.results import ResultService
from baton_server.ledger.application.trace import RESTRICTED_LABEL, TraceService
from baton_server.ledger.domain.accounting import ActiveInterval, WorkContext
from baton_server.ledger.domain.approvals import Verdict
from baton_server.ledger.domain.events import ResultRejected
from baton_server.ledger.domain.refs import NodeRef, NodeType, Relation
from baton_server.ledger.domain.results import ResultDetails, ResultState
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.portfolio.application.services import PortfolioDeps, PortfolioService, ProjectRegistration
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.confirmations import confirmed
from baton_server.shared.kernel.errors import Forbidden, NotFound, PersonRequired, ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, ProjectRole, Surface
from baton_server.work.application.api import ItemDirectory
from baton_server.work.domain.items import Actor, WorkItem
from packages.server.tests.unit.ledger.fakes import (
    FakeExecution,
    FakeExecutionNodes,
    FakeLedgerDirectory,
    MemoryApprovals,
    MemoryChecks,
    MemoryFindings,
    MemoryGraph,
    MemoryIntervals,
    MemoryResults,
)
from packages.server.tests.unit.portfolio.fakes import (
    FakeDirectory,
    FixedNoteFacts,
    MemoryBindings,
    MemoryDeliveryPolicies,
    MemoryGrants,
    MemoryInitiatives,
    MemoryNotes,
    MemoryPolicies,
    MemoryProjects,
    MemorySources,
    journal,
)
from packages.server.tests.unit.registry.fakes import seeded_registry
from packages.server.tests.unit.shared.transactions import memory_transactions
from packages.server.tests.unit.work.fakes import MemoryItems, MemoryPlans
from packages.server.tests.web.support import FakeReferences


def given[T](value: T) -> Provider[T]:
    """pyfly's ``Provider`` of one ready object, as the services receive it."""

    class Ready:
        def get(self) -> T:
            return value

    return cast("Provider[T]", Ready())


ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
TEAM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000aa")
OTHER_TEAM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000bb")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")
CARA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c0c0")
LEA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000d0d0")
OUTSIDER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000e0e0")
ANAS_SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5e5510000001")
BENS_SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5e5510000002")
AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e170000001")
STEP = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-57e900000001")
ACTIVITY = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-ac7100000001")
ITEM_ID = uuid.UUID(int=99)
SHA = "3cff637466e3a1b2c3d4e5f60718293a4b5c6d7e"
OTHER_SHA = "9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a0b"


def principal(
    member: uuid.UUID,
    *,
    session: uuid.UUID | None = None,
    agent: uuid.UUID | None = None,
    trust: TrustLevel = TrustLevel.DEVICE_CLI,
) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=ALL_SCOPES,
        trust=trust,
        surface=Surface.LOCAL,
        member_id=member,
        org_role=OrgRole.MEMBER,
        session_id=session,
        agent_id=agent,
        # The person's own CLI (a device token, in a session or not) unless an agent acts: what channel_of reads.
        token_kind="session" if agent is not None else "device",
        token_id=uuid.UUID(int=0xD0) if agent is None else None,
    )


class Harness:
    def __init__(self) -> None:
        self.journal, self.memory, self.clock = journal()
        people = FakeDirectory()
        for member, name in ((ANA, "Ana"), (BEN, "Ben"), (CARA, "Cara"), (LEA, "Lea"), (OUTSIDER, "Olga")):
            people.person(member, name)
        for member, role in ((ANA, "lead"), (BEN, "member"), (CARA, "member"), (LEA, "member")):
            people.join(member, TEAM, role)
        people.join(OUTSIDER, OTHER_TEAM, "lead")
        people.teams = {TEAM: "Payments", OTHER_TEAM: "Web"}
        sources = MemorySources()
        self.portfolio = PortfolioService(
            PortfolioDeps(
                projects=MemoryProjects(),
                sources=sources,
                bindings=MemoryBindings(sources),
                grants=MemoryGrants(),
                notes=MemoryNotes(),
                initiatives=MemoryInitiatives(),
                policies=MemoryPolicies(),
                delivery=MemoryDeliveryPolicies(),
                directory=people,
                journal=self.journal,
                clock=self.clock,
                note_facts=FixedNoteFacts(),
            )
        )
        api = PortfolioApi(self.portfolio)
        self.items = MemoryItems()
        directory = ItemDirectory(self.items, MemoryPlans())
        self.results, self.checks, self.approvals = MemoryResults(), MemoryChecks(), MemoryApprovals()
        self.graph, self.intervals = MemoryGraph(), MemoryIntervals()
        self.execution = FakeExecution(
            sessions={
                ANAS_SESSION: ProducingSession(ANAS_SESSION, ANA, AGENT, None, None),
                BENS_SESSION: ProducingSession(BENS_SESSION, BEN, AGENT, None, None),
            }
        )
        self.members = FakeLedgerDirectory()
        self.nodes = FakeExecutionNodes()
        access = LedgerAccess(api)
        self.findings = MemoryFindings(self.results)
        findings = given(cast("FindingRepository", self.findings))
        self.registry = seeded_registry(ORG, api, self.journal, self.clock)
        marks = MarkReader(self.results, findings, self.graph)
        self.service = ResultService(
            self.results,
            self.checks,
            self.approvals,
            self.graph,
            access,
            self.journal,
            self.clock,
            api,
            directory,
            self.execution,
            self.members,
            self.registry,
            findings,
            marks,
        )
        self.finding_service = FindingService(
            self.service, self.results, findings, self.graph, access, self.journal, self.clock, api, directory
        )
        self.trace = TraceService(
            self.graph,
            self.results,
            self.checks,
            self.approvals,
            access,
            self.journal,
            self.clock,
            directory,
            api,
            self.nodes,
        )
        self.accounting = AccountingService(
            self.intervals, access, self.clock, directory, api, self.execution, self.members
        )
        self.api = LedgerApi(
            self.service,
            self.accounting,
            self.graph,
            self.clock,
            LedgerBodies(FakeReferences(), self.execution),
            approvals=self.approvals,
            references=FakeReferences(),
        )
        self.project = uuid.UUID(int=0)
        self.repository = uuid.UUID(int=0)
        self.item = "T-ihu5cyodam75"

    async def setup(self) -> None:
        view = await self.portfolio.register_project(
            principal(ANA), ProjectRegistration(key="acme/payments", name="Payments", team_id=TEAM, visibility="team")
        )
        self.project = view.project.id
        bound = await self.portfolio.bind_source(
            principal(ANA), self.project, url="https://github.com/acme/api", kind="git"
        )
        self.repository = bound.source.id
        item, _ = WorkItem.create(
            id=uuid.UUID(int=99),
            org_id=ORG,
            human_id=self.item,
            type="task",
            project_id=self.project,
            initiative_id=None,
            title="Refunds API",
            actor=Actor(ANA, ProjectRole.MAINTAINER),
            now=self.clock.current,
        )
        self.items.rows[item.id] = item
        self.execution.sites[STEP] = WorkSite(self.project, item.id, "backend", ACTIVITY)

    async def commit(self, sha: str = SHA, *, by: Principal | None = None, item: str | None = None) -> uuid.UUID:
        view = await self.service.record_result(
            RecordResult(
                by or principal(ANA, session=ANAS_SESSION, trust=TrustLevel.GIT_HOOK),
                "commit",
                ResultDetails(repository=self.repository, sha=sha),
                project_id=self.project,
                item=item,
            )
        )
        return view.result.id

    def entries(self, entry_type: str) -> list[Entry]:
        return [e for entries in self.memory.entries_by_chain.values() for e in entries if e.type == entry_type]

    def edges(self) -> set[tuple[str, str, str]]:
        return {(str(e.from_ref), e.relation.value, str(e.to_ref)) for e in self.graph.edges}


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    return built


# -- results -----------------------------------------------------------------------------------------------------


async def test_a_commit_is_recorded_once_on_the_projects_chain_with_its_trace_edges(harness: Harness) -> None:
    result_id = await harness.commit(item=harness.item)
    stored = harness.results.rows[result_id]
    assert (stored.source.value, stored.session_id, stored.item_id) == ("observed", ANAS_SESSION, uuid.UUID(int=99))
    (entry,) = harness.entries("result.recorded")
    assert entry.payload["natural_key"] == f"commit:{harness.repository}:{SHA}"
    assert harness.edges() == {
        (f"commit:{SHA}", "wasGeneratedBy", f"session:{encode('ses', ANAS_SESSION)}"),
        (f"commit:{SHA}", "wasAttributedTo", f"member:{encode('mbr', ANA)}"),
        (f"commit:{SHA}", "baton:partOf", f"item:{harness.item}"),
    }
    assert {e.entry_id for e in harness.graph.edges} == {entry.id}


async def test_recording_the_same_commit_again_answers_the_first_and_journals_nothing(harness: Harness) -> None:
    first = await harness.commit()
    again = await harness.commit(by=principal(ANA, trust=TrustLevel.MCP_CONNECTOR))
    assert again == first
    assert len(harness.entries("result.recorded")) == 1


async def test_a_result_naming_someone_elses_session_is_not_found(harness: Harness) -> None:
    with pytest.raises(NotFound):
        await harness.service.record_result(
            RecordResult(
                principal(ANA),
                "commit",
                ResultDetails(repository=harness.repository, sha=SHA),
                project_id=harness.project,
                session_id=BENS_SESSION,
            )
        )
    assert harness.results.rows == {}


async def test_only_contributors_of_the_project_record_results(harness: Harness) -> None:
    with pytest.raises(NotFound):
        await harness.commit(by=principal(OUTSIDER))


async def test_a_newer_check_moves_the_result_and_both_checks_are_kept(harness: Harness) -> None:
    """AC-121 (in part: the digest and times): A newer check changes the verification state."""
    result_id = await harness.commit()
    for outcome in ("failed", "passed"):
        await harness.service.record_check(
            RecordCheck(principal(BEN, session=BENS_SESSION), result_id, "uv run pytest -q", outcome, "a" * 64)
        )
    view = await harness.service.get(GetResult(principal(LEA), result_id))
    assert view.result.state is ResultState.PASSED
    assert [c.outcome.value for c in view.checks] == ["passed", "failed"]
    assert [c.command for c in view.checks] == ["uv run pytest <2>", "uv run pytest <2>"]
    assert [e.payload["to"] for e in harness.entries("result.verification_changed")] == ["failed", "passed"]
    assert sum(1 for e in harness.graph.edges if e.relation is Relation.CHECKS) == 2


async def test_another_member_approves_a_passed_result_against_its_checks(harness: Harness) -> None:
    result_id = await harness.commit()
    check = await harness.service.record_check(RecordCheck(principal(BEN), result_id, "pytest", "passed"))
    approval = await harness.service.decide(
        ApproveResult(principal(LEA), result_id, evidence=(check.check.id,), covers_version=2)
    )
    assert harness.results.rows[result_id].state is ResultState.APPROVED
    (entry,) = harness.entries("approval.recorded")
    assert entry.payload["evidence"] == [str(check.check.id)]
    assert approval.target_ref == encode("res", result_id)
    view = await harness.service.get(GetResult(principal(LEA), result_id))
    assert [a.approval.verdict.value for a in view.approvals] == ["approved"]


async def test_the_producer_cannot_approve_their_own_result(harness: Harness) -> None:
    result_id = await harness.commit()
    check = await harness.service.record_check(RecordCheck(principal(BEN), result_id, "pytest", "passed"))
    with pytest.raises(Forbidden) as refused:
        await harness.service.decide(ApproveResult(principal(ANA), result_id, evidence=(check.check.id,)))
    assert refused.value.slug is ProblemType.SELF_APPROVAL
    assert harness.approvals.rows == {}


async def test_neither_the_producers_other_agent_session_nor_the_producer_approves_and_another_member_does(
    harness: Harness,
) -> None:
    """AC-80: Self-approval is refused."""
    result_id = await harness.commit()  # Ana's coding session produced it
    check = await harness.service.record_check(RecordCheck(principal(BEN), result_id, "pytest", "passed"))
    other_session = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5e5510000003")
    refused = []
    for caller in (principal(ANA, session=other_session, agent=AGENT), principal(ANA)):
        with pytest.raises(Forbidden) as raised:
            await harness.service.decide(ApproveResult(caller, result_id, evidence=(check.check.id,)))
        refused.append((raised.value.status, raised.value.slug))
    await harness.service.decide(ApproveResult(principal(LEA), result_id, evidence=(check.check.id,)))

    assert refused == [(403, ProblemType.SELF_APPROVAL), (403, ProblemType.SELF_APPROVAL)]
    (entry,) = harness.entries("approval.recorded")
    assert (entry.attribution.member_id, entry.payload["evidence"]) == (LEA, [str(check.check.id)])


def device_write(member: uuid.UUID) -> Principal:
    """The person's device token on a mutating REST request: an agent's until a person confirmation is used."""
    return dataclasses.replace(principal(member), confirmation_required=True)


async def test_the_device_token_approves_or_rejects_a_result_only_with_a_used_person_confirmation(
    harness: Harness,
) -> None:
    result_id = await harness.commit()
    check = await harness.service.record_check(RecordCheck(principal(BEN), result_id, "pytest", "passed"))
    lea = device_write(LEA)
    for command in (
        ApproveResult(lea, result_id, evidence=(check.check.id,)),
        RejectResult(lea, result_id, reason="the refund path is untested"),
    ):
        with pytest.raises(PersonRequired):
            await harness.service.decide(command)
    assert harness.approvals.rows == {}
    with confirmed(lea):
        await harness.service.decide(ApproveResult(lea, result_id, evidence=(check.check.id,)))
    assert harness.results.rows[result_id].state is ResultState.APPROVED


async def test_the_device_token_approves_a_step_only_with_a_used_person_confirmation(harness: Harness) -> None:
    ben = device_write(BEN)

    async def approve() -> dict[str, object]:
        return await harness.api.approve_step(
            ben,
            step_id=STEP,
            run_id=uuid.UUID(int=7),
            project_id=harness.project,
            kind_of_work="backend",
            producer_member_id=ANA,
            producer_session_id=ANAS_SESSION,
            reason="Reviewed the migration",
        )

    with pytest.raises(PersonRequired):
        await approve()
    assert harness.approvals.rows == {}
    with confirmed(ben):
        assert (await approve())["verdict"] == "approved"


async def test_an_agents_session_token_approves_only_kinds_of_work_the_policy_lists(harness: Harness) -> None:
    result_id = await harness.commit()
    check = await harness.service.record_check(RecordCheck(principal(BEN), result_id, "pytest", "passed"))
    with pytest.raises(PersonRequired):
        await harness.service.decide(ApproveResult(principal(LEA, agent=AGENT), result_id, evidence=(check.check.id,)))
    assert harness.approvals.rows == {}


async def test_a_one_member_organization_labels_its_own_approval(harness: Harness) -> None:
    """AC-156 (in part: the producing session): A one-member organization's agent approvals are labeled."""
    harness.members.members = 1
    result_id = await harness.commit()
    check = await harness.service.record_check(RecordCheck(principal(ANA), result_id, "pytest", "passed"))
    approval = await harness.service.decide(
        ApproveResult(principal(ANA, agent=AGENT), result_id, evidence=(check.check.id,))
    )
    assert approval.approval.self_approved_single_member
    assert harness.results.rows[result_id].self_approved_single_member


async def test_a_rejection_needs_a_reason_and_tells_the_producer(harness: Harness) -> None:
    result_id = await harness.commit()
    await harness.service.record_check(RecordCheck(principal(BEN), result_id, "pytest", "failed"))
    with pytest.raises(ValidationFailed):
        await harness.service.decide(RejectResult(principal(LEA), result_id))
    await harness.service.decide(RejectResult(principal(LEA), result_id, reason="the refund path is untested"))
    stored = harness.results.rows[result_id]
    assert stored.state is ResultState.REJECTED
    (fact,) = stored.pending_events()
    assert isinstance(fact, ResultRejected)
    assert (fact.producer_member_id, fact.rejected_by_member_id) == (ANA, LEA)


async def test_the_list_holds_only_results_the_reader_may_see_and_filters_by_item(harness: Harness) -> None:
    await harness.commit(item=harness.item)
    await harness.commit(OTHER_SHA)
    page = await harness.service.list_results(ListResults(principal(LEA), PageRequest.of(10, None), item=harness.item))
    assert [v.result.details.sha for v in page.items] == [SHA]
    assert page.items[0].item_human_id == harness.item
    outsider = await harness.service.list_results(ListResults(principal(OUTSIDER), PageRequest.of(10, None)))
    assert outsider.items == []


async def test_a_merge_records_its_commit_and_pull_request_as_part_of_every_item(harness: Harness) -> None:
    ids = await harness.api.record_merge(
        principal(ANA),
        project_id=harness.project,
        branch="feat/refunds",
        merge_commit=SHA,
        pull_request="https://github.com/acme/api/pull/7",
        item_ids=[uuid.UUID(int=99)],
    )
    kinds = [harness.results.rows[i].kind.value for i in ids]
    assert kinds == ["commit", "pull_request"]
    assert harness.results.rows[ids[0]].natural_key == f"commit:{harness.repository}:{SHA}"
    part_of = {(str(e.from_ref), str(e.to_ref)) for e in harness.graph.edges if e.relation is Relation.PART_OF}
    assert part_of == {
        (f"commit:{SHA}", f"item:{harness.item}"),
        (f"result:{encode('res', ids[1])}", f"item:{harness.item}"),
    }


# -- trace -------------------------------------------------------------------------------------------------------


async def test_a_walk_up_from_a_sha_prefix_reaches_the_session_and_the_item(harness: Harness) -> None:
    await harness.commit(item=harness.item)
    session = NodeRef.of(NodeType.SESSION, ANAS_SESSION)
    harness.nodes.facts[session] = NodeFacts(
        "Claude Code on ana-mbp", "active", ANAS_SESSION, harness.project, member_id=ANA
    )
    view = await harness.trace.walk(
        WalkTrace(principal(LEA), "commit:3cff637", PageRequest.of(50, None), direction="up")
    )
    assert str(view.start.ref) == f"commit:{SHA}"
    labels = {str(n.ref): n.label for n in view.nodes}
    assert (labels[str(session)], labels[f"item:{harness.item}"]) == ("Claude Code on ana-mbp", "Refunds API")
    assert {e.depth for e in view.edges} == {1}


async def test_another_members_session_older_than_a_day_is_restricted(harness: Harness) -> None:
    await harness.commit()
    session = NodeRef.of(NodeType.SESSION, ANAS_SESSION)
    ended = harness.clock.current - dt.timedelta(hours=25)
    harness.nodes.facts[session] = NodeFacts(
        "Claude Code on ana-mbp", "ended", ANAS_SESSION, harness.project, member_id=ANA, ended_at=ended
    )
    lea = await harness.trace.walk(WalkTrace(principal(LEA), f"commit:{SHA}", PageRequest.of(50, None)))
    ana = await harness.trace.walk(WalkTrace(principal(ANA), f"commit:{SHA}", PageRequest.of(50, None)))
    leas = next(n for n in lea.nodes if n.ref == session)
    anas = next(n for n in ana.nodes if n.ref == session)
    assert (leas.restricted, leas.label, leas.state) == (True, RESTRICTED_LABEL, None)
    assert (anas.restricted, anas.label) == (False, "Claude Code on ana-mbp")


async def test_a_walk_leaves_out_a_plan_the_reader_may_not_see_and_the_edge_that_reaches_it(harness: Harness) -> None:
    """An edge with no project can lead from a commit the reader sees to a plan of an initiative it may not read:
    the answer names neither that plan nor its id, and keeps every node and edge the reader may see."""
    await harness.commit(item=harness.item)
    hidden = NodeRef.parse("plan:P-iihidden0plan")
    harness.graph.edges.append(
        TraceEdge(
            uuid.uuid4(),
            ORG,
            NodeRef.parse(f"commit:{SHA}"),
            Relation.IMPLEMENTS,
            hidden,
            uuid.uuid4(),
            harness.clock.current,
        )
    )

    view = await harness.trace.walk(WalkTrace(principal(LEA), f"commit:{SHA}", PageRequest.of(50, None)))

    assert hidden not in {node.ref for node in view.nodes}
    assert all(hidden not in (edge.edge.from_ref, edge.edge.to_ref) for edge in view.edges)
    assert f"item:{harness.item}" in {str(node.ref) for node in view.nodes}


@pytest.mark.parametrize(
    ("hidden", "from_hidden"),
    [("initiative:ini_01jfb0q4z6x8n2m4k6h8g0f2d4", False), ("plan:P-iihidden0plan", True)],
    ids=["an-initiative-it-may-not-read", "a-hidden-plan-on-the-edges-far-side"],
)
async def test_a_walk_leaves_out_every_hidden_record_whichever_side_of_the_edge_it_is_on(
    harness: Harness, hidden: str, from_hidden: bool
) -> None:
    """An initiative is a record the reader may not see as a plan is; and a hidden node is left out with its edge
    whether the edge leads to it or from it (a hidden plan that implements the commit)."""
    await harness.commit(item=harness.item)
    commit, node = NodeRef.parse(f"commit:{SHA}"), NodeRef.parse(hidden)
    harness.graph.edges.append(
        TraceEdge(
            uuid.uuid4(),
            ORG,
            node if from_hidden else commit,
            Relation.IMPLEMENTS if from_hidden else Relation.PART_OF,
            commit if from_hidden else node,
            uuid.uuid4(),
            harness.clock.current,
        )
    )

    view = await harness.trace.walk(WalkTrace(principal(LEA), f"commit:{SHA}", PageRequest.of(50, None)))

    assert node not in {n.ref for n in view.nodes}
    assert all(node not in (edge.edge.from_ref, edge.edge.to_ref) for edge in view.edges)


async def test_a_walk_stops_at_a_hidden_record_so_nothing_reached_only_through_it_shows(harness: Harness) -> None:
    """A walk does not go past a node the reader may not see: a commit that only a hidden plan leads to is not
    shown, since it would tell the reader a path through that plan exists."""
    await harness.commit(item=harness.item)
    hidden, beyond = NodeRef.parse("plan:P-iihidden0plan"), NodeRef.parse("commit:" + "9" * 40)
    for from_ref, to_ref in ((NodeRef.parse(f"commit:{SHA}"), hidden), (hidden, beyond)):
        harness.graph.edges.append(
            TraceEdge(uuid.uuid4(), ORG, from_ref, Relation.PART_OF, to_ref, uuid.uuid4(), harness.clock.current)
        )

    view = await harness.trace.walk(WalkTrace(principal(LEA), f"commit:{SHA}", PageRequest.of(50, None), hops=3))

    assert {hidden, beyond}.isdisjoint({n.ref for n in view.nodes})
    assert f"item:{harness.item}" in {str(n.ref) for n in view.nodes}


async def test_a_walk_from_a_node_the_reader_cannot_see_is_not_found(harness: Harness) -> None:
    """AC-504 (in part: no 5-hop paging or surfaces): The trace is walked one hop or up to 5 hops, paged."""
    await harness.commit()
    with pytest.raises(NotFound):
        await harness.trace.walk(WalkTrace(principal(OUTSIDER), f"commit:{SHA}", PageRequest.of(50, None)))
    with pytest.raises(ValidationFailed):
        await harness.trace.walk(WalkTrace(principal(LEA), f"commit:{SHA}", PageRequest.of(50, None), hops=6))


async def test_a_contributor_links_an_item_to_a_result_it_used_and_the_link_is_journaled(harness: Harness) -> None:
    result_id = await harness.commit()
    activity = NodeRef.of(NodeType.ACTIVITY, ACTIVITY)
    harness.nodes.facts[activity] = NodeFacts("Split the handler", "running", ACTIVITY, harness.project)
    edge = await harness.trace.link(
        CreateTraceLink(principal(BEN), str(activity), "used", f"commit:{SHA}", reason="the fix builds on it")
    )
    assert (str(edge.edge.from_ref), edge.edge.relation, edge.edge.project_id) == (
        str(activity),
        Relation.USED,
        harness.project,
    )
    (entry,) = harness.entries("trace.linked")
    assert (entry.subject_id, entry.payload["to_id"]) == (str(ACTIVITY), SHA)
    with pytest.raises(ValidationFailed) as refused:
        await harness.trace.link(CreateTraceLink(principal(BEN), f"commit:{SHA}", "wasGeneratedBy", str(activity)))
    assert refused.value.extensions["errors"][0]["message"] == "not a link a person adds"
    assert result_id in harness.results.rows


async def test_a_link_naming_a_commit_by_its_result_id_is_stored_and_answered_under_the_commits_node(
    harness: Harness,
) -> None:
    result_id = await harness.commit()
    activity = NodeRef.of(NodeType.ACTIVITY, ACTIVITY)
    harness.nodes.facts[activity] = NodeFacts("Split the handler", "running", ACTIVITY, harness.project)
    by_id = f"result:{encode('res', result_id)}"
    edge = await harness.trace.link(CreateTraceLink(principal(BEN), str(activity), "used", by_id))
    assert str(edge.edge.to_ref) == f"commit:{SHA}"
    assert (str(activity), "used", f"commit:{SHA}") in harness.edges()
    assert not any(to_ref == by_id for _, _, to_ref in harness.edges())
    walked = await harness.trace.walk(
        WalkTrace(principal(BEN), f"commit:{SHA}", PageRequest.of(50, None), direction="down", hops=1)
    )
    assert (str(activity), "used", f"commit:{SHA}") in {
        (str(e.edge.from_ref), e.edge.relation.value, str(e.edge.to_ref)) for e in walked.edges
    }


async def test_a_link_from_a_result_named_by_its_id_is_stored_from_the_commits_node(harness: Harness) -> None:
    result_id = await harness.commit()
    await harness.commit(OTHER_SHA)
    by_id = f"result:{encode('res', result_id)}"
    edge = await harness.trace.link(CreateTraceLink(principal(BEN), by_id, "wasDerivedFrom", f"commit:{OTHER_SHA}"))
    assert (str(edge.edge.from_ref), str(edge.edge.to_ref)) == (f"commit:{SHA}", f"commit:{OTHER_SHA}")
    assert (f"commit:{SHA}", "wasDerivedFrom", f"commit:{OTHER_SHA}") in harness.edges()
    assert not any(from_ref == by_id for from_ref, _, _ in harness.edges())
    (entry,) = harness.entries("trace.linked")
    assert entry.subject_id == str(result_id)


async def test_a_link_naming_a_result_by_its_id_takes_that_results_project_when_the_commit_is_also_in_another(
    harness: Harness,
) -> None:
    result_id = await harness.commit()
    web = await harness.portfolio.register_project(
        principal(OUTSIDER), ProjectRegistration(key="acme/web", name="Web", team_id=OTHER_TEAM, visibility="team")
    )
    bound = await harness.portfolio.bind_source(
        principal(OUTSIDER), web.project.id, url="https://github.com/acme/web", kind="git"
    )
    # The same commit, pushed later to the web project's repository, which Ben cannot see.
    await harness.service.record_result(
        RecordResult(
            principal(OUTSIDER, trust=TrustLevel.GIT_HOOK),
            "commit",
            ResultDetails(repository=bound.source.id, sha=SHA),
            project_id=web.project.id,
        )
    )
    await harness.commit(OTHER_SHA)
    by_id = f"result:{encode('res', result_id)}"
    edge = await harness.trace.link(CreateTraceLink(principal(BEN), by_id, "wasDerivedFrom", f"commit:{OTHER_SHA}"))
    assert (str(edge.edge.from_ref), edge.edge.project_id) == (f"commit:{SHA}", harness.project)
    (entry,) = harness.entries("trace.linked")
    assert (entry.subject_id, entry.project_id) == (str(result_id), harness.project)


# -- accounting --------------------------------------------------------------------------------------------------

CLOSED = dt.datetime(2026, 12, 21, 12, 0, tzinfo=dt.UTC)
SETTLED = dt.datetime(2026, 12, 29, 10, 0, tzinfo=dt.UTC)  # December 21 ended 7 days ago: no replay can add to it
DECEMBER_FINAL = dt.datetime(2027, 1, 8, tzinfo=dt.UTC)  # December's end plus the 7-day replay bound


def interval(
    member: uuid.UUID,
    session: uuid.UUID,
    start: int,
    end: int,
    *,
    item: uuid.UUID | None = ITEM_ID,
    step: uuid.UUID | None = None,
    project: uuid.UUID | None = None,
) -> ActiveInterval:
    base = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)
    return ActiveInterval(
        uuid.uuid4(),
        ORG,
        session,
        AGENT,
        member,
        WorkContext(project, item, None, step),
        base + dt.timedelta(minutes=start),
        base + dt.timedelta(minutes=end),
        base + dt.timedelta(minutes=end - 5),
    )


async def test_parallel_sessions_are_one_hour_of_wall_time_and_three_of_agent_time_to_their_member(
    harness: Harness,
) -> None:
    harness.clock.current = SETTLED
    for n in range(3):
        await harness.intervals.add(interval(ANA, uuid.UUID(int=n + 1), 0, 60, project=harness.project))
    view = await harness.accounting.time(AccountingTime(principal(ANA), "member", "me", month="2026-12"))
    assert (view.total.wall_minutes, view.total.agent_minutes) == (60.0, 180.0)
    await harness.intervals.add(interval(LEA, uuid.UUID(int=8), 0, 20, project=harness.project))
    lea = await harness.accounting.time(AccountingTime(principal(LEA), "member", encode("mbr", ANA), month="2026-12"))
    assert (lea.total.wall_minutes, lea.total.suppressed) == (None, "fewer than 3 people")


async def test_the_minutes_spent_on_an_item_add_up_its_readers_activities(harness: Harness) -> None:
    """AC-493: Ana's two activities on an item, of 45 and 30 minutes, are the 75 minutes the item shows spent."""
    harness.clock.advance(hours=1)
    await harness.intervals.add(interval(ANA, uuid.UUID(int=1), 0, 45, project=harness.project))
    await harness.intervals.add(interval(ANA, uuid.UUID(int=2), 60, 90, project=harness.project))
    assert await harness.api.spent_minutes(principal(ANA), [ITEM_ID]) == {ITEM_ID: 75}


async def test_an_items_time_over_two_people_shows_a_lead_no_figure_and_each_their_own(harness: Harness) -> None:
    await harness.intervals.add(interval(ANA, uuid.UUID(int=1), 0, 30, project=harness.project))
    await harness.intervals.add(interval(BEN, uuid.UUID(int=2), 10, 50, project=harness.project))
    harness.clock.current = SETTLED
    lea = await harness.accounting.time(
        AccountingTime(principal(LEA), "item", harness.item, group_by="day", month="2026-12")
    )
    assert (lea.total.wall_minutes, lea.total.suppressed) == (None, "fewer than 3 people")
    assert [(g.key, g.figure.suppressed) for g in lea.groups] == [("2026-12-21", "fewer than 3 people")]
    ana = await harness.accounting.time(AccountingTime(principal(ANA), "item", harness.item, month="2026-12"))
    assert (ana.total.wall_minutes, ana.total.contributors) == (30.0, 1)
    spent = await harness.api.spent_minutes(principal(LEA), [uuid.UUID(int=99)])
    assert spent == {uuid.UUID(int=99): None}


async def test_estimates_show_a_ratio_over_three_people_and_none_over_fewer(harness: Harness) -> None:
    shared, solo = uuid.UUID(int=41), uuid.UUID(int=42)
    for n, member in enumerate((ANA, BEN, CARA)):
        await harness.intervals.add(interval(member, uuid.UUID(int=n + 1), 0, 30, step=shared, project=harness.project))
    # the day before: a cell of its own, so the shared step's row is all of its cell's time
    await harness.intervals.add(interval(BEN, uuid.UUID(int=9), -1440, -1380, step=solo, project=harness.project))
    harness.execution.plans = [
        Planned(NodeRef.of(NodeType.STEP, shared), 20, "backend", frozenset({shared}), closed_at=CLOSED),
        Planned(NodeRef.of(NodeType.STEP, solo), 30, "backend", frozenset({solo}), closed_at=CLOSED),
    ]
    harness.clock.current = DECEMBER_FINAL
    view = await harness.accounting.estimates(
        AccountingEstimates(principal(LEA), project_id=harness.project, month="2026-12")
    )
    rows = {row.ref: row for row in view.rows}
    assert (rows[f"step:{encode('stp', shared)}"].actual_minutes, rows[f"step:{encode('stp', shared)}"].ratio) == (
        30.0,
        1.5,
    )
    assert (rows[f"step:{encode('stp', solo)}"].ratio, rows[f"step:{encode('stp', solo)}"].suppressed) == (
        None,
        "fewer than 3 people",
    )
    # the kind of work's median less the shared step's ratio would give Ben's solo step: a kind counts only complete
    # blocks of 20 samples, so two samples make no kind row
    assert "kind_of_work:backend" not in rows


async def test_estimates_meet_actuals_per_step_run_item_and_kind_of_work(harness: Harness) -> None:
    """AC-507 (R36.3): Estimates meet actuals per step, run, item and kind of work: Ana's run U-1 in T-1 had "api"
    (estimated 60 minutes, took 84) and "ui" (60, took 60); she reads 1.4, 1.0, 1.2 for U-1 and T-1, and 1.4 for
    backend work, whose last complete block of 20 samples is her 19 November steps and "api"."""
    api, ui, run = uuid.UUID(int=51), uuid.UUID(int=52), uuid.UUID(int=53)
    november = [uuid.UUID(int=560 + n) for n in range(19)]
    harness.clock.current = dt.datetime(2026, 12, 21, 12, 0, tzinfo=dt.UTC)  # both steps ended by noon
    await harness.intervals.add(interval(ANA, uuid.UUID(int=1), 0, 84, step=api, project=harness.project))
    await harness.intervals.add(interval(ANA, uuid.UUID(int=2), 84, 144, step=ui, project=harness.project))
    for n, step in enumerate(november):  # one a day from November 2, each estimated 60 minutes and taking 84
        days = -(49 - n) * 24 * 60
        await harness.intervals.add(
            interval(ANA, uuid.UUID(int=n + 3), days, days + 84, step=step, project=harness.project)
        )
    harness.execution.plans = [
        *(
            Planned(
                NodeRef.of(NodeType.STEP, step),
                60,
                "backend",
                frozenset({step}),
                closed_at=CLOSED - dt.timedelta(days=49 - n),
            )
            for n, step in enumerate(november)
        ),
        Planned(NodeRef.of(NodeType.STEP, api), 60, "backend", frozenset({api}), closed_at=CLOSED),
        Planned(NodeRef.of(NodeType.STEP, ui), 60, "frontend", frozenset({ui}), closed_at=CLOSED),
        Planned(NodeRef.of(NodeType.RUN, run), 120, None, frozenset({api, ui}), ITEM_ID, closed_at=CLOSED),
    ]
    harness.clock.current = DECEMBER_FINAL

    view = await harness.accounting.estimates(AccountingEstimates(principal(ANA), run_id=run, month="2026-12"))

    # frontend has one sample, no complete block of 20: no kind of work row yet
    assert [(row.ref, row.estimate_minutes, row.actual_minutes, row.ratio) for row in view.rows] == [
        (f"step:{encode('stp', api)}", 60, 84.0, 1.4),
        (f"step:{encode('stp', ui)}", 60, 60.0, 1.0),
        (f"run:{encode('run', run)}", 120, 144.0, 1.2),
        (f"item:{harness.item}", 120, 144.0, 1.2),
        ("kind_of_work:backend", 1200, 1680.0, 1.4),
    ]


async def test_the_teams_backend_figure_over_two_members_shows_lea_no_number(harness: Harness) -> None:
    """AC-507 (R36.2): Lea reads the team's backend figure, which covers Ana and Ben: "fewer than 3 people" and no
    number."""
    steps = [uuid.UUID(int=540 + n) for n in range(20)]  # one complete block of backend samples
    for n, step in enumerate(steps):
        member = ANA if n % 2 else BEN
        await harness.intervals.add(interval(member, uuid.UUID(int=n + 1), 0, 30, step=step, project=harness.project))
    harness.execution.plans = [
        Planned(NodeRef.of(NodeType.STEP, step), 30, "backend", frozenset({step}), closed_at=CLOSED) for step in steps
    ]
    harness.clock.current = DECEMBER_FINAL

    view = await harness.accounting.estimates(
        AccountingEstimates(principal(LEA), project_id=harness.project, kind_of_work="backend", month="2026-12")
    )

    backend = next(row for row in view.rows if row.ref == "kind_of_work:backend")
    assert (backend.actual_minutes, backend.ratio, backend.suppressed) == (None, None, "fewer than 3 people")


async def test_a_run_whose_steps_leave_one_persons_time_unnumbered_shows_no_number_to_a_fifth_reader(
    harness: Harness,
) -> None:
    """P, Q and R on item A's run and S alone on item B's run, in one kind of work: Lea reads A's rows only (ADR
    0055: no difference between rows shows S's time)."""
    a, b, run_a, run_b = (uuid.UUID(int=n) for n in (61, 62, 63, 64))
    item_b, _ = WorkItem.create(
        id=uuid.UUID(int=98),
        org_id=ORG,
        human_id="T-ihu5cyodam76",
        type="task",
        project_id=harness.project,
        initiative_id=None,
        title="Refunds export",
        actor=Actor(ANA, ProjectRole.MAINTAINER),
        now=harness.clock.current,
    )
    harness.items.rows[item_b.id] = item_b
    for n, member in enumerate((ANA, BEN, CARA)):
        await harness.intervals.add(interval(member, uuid.UUID(int=n + 1), 0, 30, step=a, project=harness.project))
    await harness.intervals.add(
        interval(OUTSIDER, uuid.UUID(int=9), 0, 60, item=item_b.id, step=b, project=harness.project)
    )
    harness.execution.plans = [
        Planned(NodeRef.of(NodeType.STEP, a), 20, "backend", frozenset({a}), closed_at=CLOSED),
        Planned(NodeRef.of(NodeType.RUN, run_a), 20, None, frozenset({a}), ITEM_ID, closed_at=CLOSED),
        Planned(NodeRef.of(NodeType.STEP, b), 30, "backend", frozenset({b}), closed_at=CLOSED),
        Planned(NodeRef.of(NodeType.RUN, run_b), 30, None, frozenset({b}), item_b.id, closed_at=CLOSED),
    ]
    harness.clock.current = DECEMBER_FINAL

    view = await harness.accounting.estimates(
        AccountingEstimates(principal(LEA), project_id=harness.project, month="2026-12")
    )

    assert [(row.ref.split(":")[0], row.ratio, row.suppressed) for row in view.rows] == [
        ("step", 1.5, None),
        ("run", 1.5, None),
        ("step", None, "fewer than 3 people"),
        ("run", None, "fewer than 3 people"),
        ("item", 1.5, None),
        ("item", None, "fewer than 3 people"),
    ]


async def test_a_step_of_an_ended_run_shows_against_its_estimate_and_calibrates_nothing(harness: Harness) -> None:
    """D534: a step its ended run closed has its own row, but its kind of work calibrates on done runs' work only."""
    done, ended = [uuid.UUID(int=430 + n) for n in range(20)], uuid.UUID(int=44)
    for n, step in enumerate(done):
        member = (ANA, BEN, CARA)[n % 3]
        await harness.intervals.add(interval(member, uuid.UUID(int=n + 1), 0, 30, step=step, project=harness.project))
    for n, member in enumerate((ANA, BEN, CARA)):  # the day before the samples: a cell of its own
        await harness.intervals.add(
            interval(member, uuid.UUID(int=n + 50), -1440, -1380, step=ended, project=harness.project)
        )
    harness.execution.plans = [
        # closed first: were it a sample, the block would hold it and 19 done steps, and estimate 410 minutes
        Planned(
            NodeRef.of(NodeType.STEP, ended), 30, "backend", frozenset({ended}), calibrates=False, closed_at=CLOSED
        ),
        *(
            Planned(NodeRef.of(NodeType.STEP, step), 20, "backend", frozenset({step}), closed_at=CLOSED)
            for step in done
        ),
    ]
    harness.clock.current = DECEMBER_FINAL
    view = await harness.accounting.estimates(
        AccountingEstimates(principal(LEA), project_id=harness.project, month="2026-12")
    )
    rows = {row.ref: row for row in view.rows}
    assert (rows[f"step:{encode('stp', ended)}"].actual_minutes, rows[f"step:{encode('stp', ended)}"].ratio) == (
        60.0,
        2.0,
    )
    assert (rows["kind_of_work:backend"].estimate_minutes, rows["kind_of_work:backend"].ratio) == (400, 1.5)


async def test_each_session_event_extends_its_interval_or_starts_the_next(harness: Harness) -> None:
    start = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)
    context = WorkContext(harness.project, uuid.UUID(int=99))
    for minute in (0, 3, 20):
        await harness.api.record_activity(
            ORG,
            session_id=ANAS_SESSION,
            agent_id=AGENT,
            member_id=ANA,
            context=context,
            at=start + dt.timedelta(minutes=minute),
        )
    spans = sorted((i.start, i.end) for i in harness.intervals.rows.values())
    assert spans == [
        (start, start + dt.timedelta(minutes=8)),
        (start + dt.timedelta(minutes=20), start + dt.timedelta(minutes=25)),
    ]


async def recorded_at(
    harness: Harness, context: WorkContext, *moments: dt.datetime
) -> list[tuple[dt.datetime, WorkContext]]:
    """Ana's session's events in ``context`` at ``moments``, and the session's intervals by start: each one's start and
    the context it carries."""
    for at in moments:
        await harness.api.record_activity(
            ORG, session_id=ANAS_SESSION, agent_id=AGENT, member_id=ANA, context=context, at=at
        )
    return [(i.start, i.context) for i in sorted(harness.intervals.rows.values(), key=lambda i: i.start)]


async def test_an_events_step_counts_only_from_its_runs_start(harness: Harness) -> None:
    """No interval carries a step before its run started, which the estimates rows' past retention rule rests on: an
    event a second before the run's start, as a hook event whose unit began before the run's own committed, carries
    the item and activity without the step; the next event, at the start, opens the step's interval there."""
    started = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)
    run, step = uuid.UUID(int=70), uuid.UUID(int=71)
    harness.execution.runs[run] = frozenset({step})
    harness.execution.run_started[run] = started
    context = WorkContext(harness.project, uuid.UUID(int=99), uuid.UUID(int=72), step)
    early = started - dt.timedelta(seconds=1)

    recorded = await recorded_at(harness, context, early, started)

    assert recorded == [(early, dataclasses.replace(context, step_id=None)), (started, context)]


async def test_an_event_of_a_step_no_run_holds_carries_no_step(harness: Harness) -> None:
    """An activity may name a step id no run of the organization holds; its time counts to the activity and its item,
    never to a step, so no step's time can precede a run's start."""
    at = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)
    context = WorkContext(harness.project, uuid.UUID(int=99), uuid.UUID(int=72), uuid.UUID(int=73))

    recorded = await recorded_at(harness, context, at)

    assert recorded == [(at, dataclasses.replace(context, step_id=None))]


# -- handlers ----------------------------------------------------------------------------------------------------


async def test_a_command_handler_runs_its_service_in_one_unit_that_a_refusal_rolls_back(harness: Harness) -> None:
    bodies = LedgerBodies(FakeReferences(), harness.execution)
    record = RecordResultHandler(harness.service, bodies)
    command = RecordResult(
        principal(ANA, session=ANAS_SESSION, trust=TrustLevel.GIT_HOOK),
        "commit",
        ResultDetails(repository=harness.repository, sha=SHA),
        project_id=harness.project,
    )
    with memory_transactions() as memory:
        body = await record.handle(command)
        result_id = decode(body["id"], "res")
        with pytest.raises(NotFound):
            await GetResultHandler(harness.service, bodies).handle(GetResult(principal(OUTSIDER), result_id))
    assert (body["kind"], body["details"]["sha"], body["attribution"]["trust"]) == ("commit", SHA, "git_hook")
    assert result_id in harness.results.rows
    assert memory.outcomes() == ["commit", "rollback"]


# -- execution's step approvals and session commits ------------------------------------------------------------------


async def test_a_step_approval_records_the_approvers_whole_attribution_and_answers_the_approval(
    harness: Harness,
) -> None:
    run = uuid.UUID(int=7)
    body = await harness.api.approve_step(
        principal(BEN, session=BENS_SESSION),
        step_id=STEP,
        run_id=run,
        project_id=harness.project,
        kind_of_work="backend",
        producer_member_id=ANA,
        producer_session_id=ANAS_SESSION,
        reason="Reviewed the migration",
    )
    assert (body["target_kind"], body["target"], body["verdict"]) == ("step", encode("stp", STEP), "approved")
    assert body["reason"]["text"] == "Reviewed the migration"
    assert body["approver"]["session"]["id"] == encode("ses", BENS_SESSION)
    (stored,) = harness.approvals.rows.values()
    assert (stored.approver.member_id, stored.approver.session_id, stored.target_id) == (BEN, BENS_SESSION, STEP)
    assert harness.entries("approval.recorded")


async def test_the_approvals_of_a_runs_steps_answer_as_approval_bodies_oldest_first_per_step(
    harness: Harness,
) -> None:
    """``Step.approvals`` of the console's Run view (D94): every step's approvals, oldest first; [] for a step none
    approved."""
    other_step, untouched = uuid.UUID(int=8), uuid.UUID(int=9)

    async def answer(step: uuid.UUID, verdict: Verdict, reason: str) -> str:
        body = await harness.api.approve_step(
            principal(BEN, session=BENS_SESSION),
            step_id=step,
            run_id=uuid.UUID(int=7),
            project_id=harness.project,
            kind_of_work="research",
            producer_member_id=ANA,
            producer_session_id=ANAS_SESSION,
            verdict=verdict,
            reason=reason,
        )
        harness.clock.advance(minutes=1)
        return str(body["id"])

    rejected = await answer(STEP, Verdict.REJECTED, "The sources of the second chapter are missing")
    approved = await answer(STEP, Verdict.APPROVED, "The sources are cited now")
    elsewhere = await answer(other_step, Verdict.APPROVED, "Reviewed the market sizing")
    found = await harness.api.step_approvals(ORG, [STEP, other_step, untouched])
    assert {step: [body["id"] for body in bodies] for step, bodies in found.items()} == {
        STEP: [rejected, approved],
        other_step: [elsewhere],
        untouched: [],
    }
    first = found[STEP][0]
    assert (first["target"], first["verdict"], first["reason"]["text"]) == (
        encode("stp", STEP),
        "rejected",
        "The sources of the second chapter are missing",
    )
    assert first["approver"]["session"]["id"] == encode("ses", BENS_SESSION)


async def test_the_producer_of_a_step_cannot_approve_it(harness: Harness) -> None:
    with pytest.raises(Forbidden) as refused:
        await harness.api.approve_step(
            principal(ANA, session=ANAS_SESSION),
            step_id=STEP,
            run_id=uuid.UUID(int=7),
            project_id=harness.project,
            kind_of_work="backend",
            producer_member_id=ANA,
            producer_session_id=ANAS_SESSION,
        )
    assert refused.value.slug is ProblemType.SELF_APPROVAL
    assert harness.approvals.rows == {}


async def test_a_sessions_commits_are_its_live_commit_results_oldest_first(harness: Harness) -> None:
    await harness.commit(OTHER_SHA)
    harness.clock.advance(minutes=1)
    await harness.commit(SHA)
    await harness.commit(
        "1111111111111111111111111111111111111111", by=principal(BEN, session=BENS_SESSION, trust=TrustLevel.GIT_HOOK)
    )
    assert await harness.api.commits_of_session(ORG, ANAS_SESSION) == [OTHER_SHA, SHA]


def test_an_approvals_evidence_is_its_checks_or_its_results_decoded() -> None:
    """approveStep and an answered step approval request read evidence with one helper: all checks, or all results
    where the step requires no check (D124), decoded in the order given."""
    first, second = uuid.UUID(int=2), uuid.UUID(int=1)  # given in descending order, so a sort would show
    checks = approval_evidence([encode("chk", first), encode("chk", second)])
    results = approval_evidence([encode("res", second)])
    assert (checks, results) == ((EvidenceKind.CHECK, (first, second)), (EvidenceKind.RESULT, (second,)))


@pytest.mark.parametrize("evidence", [["chk", "res"], ["chk", "stp"]])
def test_an_approvals_evidence_of_two_kinds_or_another_record_answers_422_at_evidence(evidence: list[str]) -> None:
    """Both answers refuse alike, as one helper writes them: the problem's detail and its pointer at /evidence."""
    with pytest.raises(ValidationFailed) as refused:
        approval_evidence([encode(prefix, uuid.uuid4()) for prefix in evidence])
    assert refused.value.detail == "An approval names checks, or results where the step requires no check, never both."
    assert refused.value.extensions["errors"] == [{"pointer": "/evidence", "message": "one kind of evidence"}]
