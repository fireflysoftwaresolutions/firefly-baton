"""Plan use cases (R26): who writes, revises, approves and supersedes; texts, journal, search, anchors, drift."""

import dataclasses
import datetime as dt
import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import Entry
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.portfolio.application.services import PortfolioDeps, PortfolioService, ProjectRegistration
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden, NotFound, StaleVersion
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Surface
from baton_server.work.application.api import ItemDirectory
from baton_server.work.application.plans import PlanDeps, PlanService
from baton_server.work.domain.plans import PlanState, body_sha256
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
from packages.server.tests.unit.work.fakes import (
    MemoryItems,
    MemoryPlans,
    MemorySearch,
    RecordingPlanApprovals,
    RecordingTakes,
)

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
TEAM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000aa")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")  # lead: maintainer
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")  # member: contributor
CARL = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c0c0")  # viewer
AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e170000001")
SPEC = "# Export\n\n- **R1** (v1) Export a month.\n- **R2** (v1) As CSV, ask @ben.\n"


def principal(member: uuid.UUID, *, agent: uuid.UUID | None = None) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=ALL_SCOPES,
        trust=TrustLevel.DEVICE_CLI,
        surface=Surface.LOCAL,
        member_id=member,
        org_role=OrgRole.MEMBER,
        agent_id=agent,
    )


class Harness:
    def __init__(self) -> None:
        self.journal, self.memory, self.clock = journal()
        directory = FakeDirectory()
        for member, name in ((ANA, "Ana"), (BEN, "Ben"), (CARL, "Carl")):
            directory.person(member, name)
        directory.join(ANA, TEAM, "lead")
        directory.join(BEN, TEAM, "member")
        directory.teams = {TEAM: "Payments"}
        sources = MemorySources()
        self.policies = MemoryPolicies()
        self.portfolio = PortfolioService(
            PortfolioDeps(
                projects=MemoryProjects(),
                sources=sources,
                bindings=MemoryBindings(sources),
                grants=MemoryGrants(),
                notes=MemoryNotes(),
                initiatives=MemoryInitiatives(),
                policies=self.policies,
                delivery=MemoryDeliveryPolicies(),
                directory=directory,
                journal=self.journal,
                clock=self.clock,
                note_facts=FixedNoteFacts(),
            )
        )
        self.search = MemorySearch()
        self.inbox = RecordingTakes({"ben": BEN})
        self.plans = MemoryPlans()
        self.approvals = RecordingPlanApprovals()
        self.service = PlanService(
            PlanDeps(
                plans=self.plans,
                search=self.search,
                portfolio=PortfolioApi(self.portfolio),
                directory=directory,
                journal=self.journal,
                clock=self.clock,
                inbox=self.inbox,
                approvals=self.approvals,
            )
        )
        self.project = uuid.UUID(int=0)

    async def setup(self) -> None:
        view = await self.portfolio.register_project(
            principal(ANA), ProjectRegistration(key="acme/payments", name="Payments", team_id=TEAM)
        )
        self.project = view.project.id

    async def spec(self, by: uuid.UUID = BEN) -> str:
        view = await self.service.create_plan(
            principal(by), kind="spec", title="Invoice export", body=SPEC, project_id=self.project, reason="first draft"
        )
        return view.plan.human_id

    def entries(self, entry_type: str) -> list[Entry]:
        return [e for entries in self.memory.entries_by_chain.values() for e in entries if e.type == entry_type]


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    return built


async def test_a_contributor_writes_a_spec_whose_body_is_stored_once_and_searchable(harness: Harness) -> None:
    human_id = await harness.spec()
    view = await harness.service.plan(principal(CARL), human_id)
    (created,) = harness.entries("plan.created")
    refs = {field: text_id for field, text_id, _ in created.text_refs}
    assert refs["body"] == view.plan.body.text_id
    assert view.plan.sha256 == body_sha256(SPEC)
    assert [anchor.anchor for anchor in view.plan.present_anchors] == ["R1", "R2"]
    (document,) = harness.search.documents.values()
    assert (document.title, "Export a month" in document.body) == (f"{human_id} Invoice export", True)


async def test_a_viewer_cannot_write_a_plan(harness: Harness) -> None:
    with pytest.raises(Forbidden):
        await harness.spec(by=CARL)


async def test_a_mention_in_the_body_reaches_the_inbox(harness: Harness) -> None:
    await harness.spec()
    assert harness.inbox.mentions[0]["source_type"] == "plan_revision"


async def test_a_maintainer_approves_and_a_changed_body_returns_the_plan_to_draft(harness: Harness) -> None:
    human_id = await harness.spec()
    approved = await harness.service.approve_plan(principal(ANA), human_id, version=1, reason=None)
    assert (approved.plan.state, approved.plan.approved_version, approved.plan.version) == (PlanState.APPROVED, 1, 2)
    revised = await harness.service.revise_plan(
        principal(BEN), human_id, body=SPEC + "\n- **R3** XLSX.\n", title=None, reason="XLSX was asked for", based_on=2
    )
    assert (revised.plan.state, revised.plan.version) == (PlanState.DRAFT, 3)
    (entry,) = harness.entries("plan.revised")
    assert (entry.payload["approval_reset_from"], entry.payload["anchors_added"]) == (1, ["R3"])


async def test_the_body_author_cannot_approve_their_own_body(harness: Harness) -> None:
    human_id = await harness.spec(by=ANA)
    with pytest.raises(Forbidden) as raised:
        await harness.service.approve_plan(principal(ANA), human_id, version=1, reason=None)
    assert raised.value.slug is ProblemType.SELF_APPROVAL


async def test_contributors_approve_only_when_the_policy_says_so(harness: Harness) -> None:
    human_id = await harness.spec(by=ANA)
    with pytest.raises(Forbidden):
        await harness.service.approve_plan(principal(BEN), human_id, version=1, reason=None)
    approvals = {"agent_approvals_for": [], "single_member_self_approval": True, "plan_approvers": "contributors"}
    fresh = dataclasses.replace(principal(ANA), step_up_until=harness.clock.current + dt.timedelta(minutes=10))
    await harness.portfolio.put_project_policy(
        fresh, harness.project, {"approvals": approvals}, reason="contributors approve specs", based_on=1
    )
    view = await harness.service.approve_plan(principal(BEN), human_id, version=1, reason="looks right")
    assert view.plan.approved_by_member_id == BEN


async def test_an_agent_approves_only_when_the_policy_lets_agents_approve_plans(harness: Harness) -> None:
    human_id = await harness.spec()
    with pytest.raises(Forbidden):
        await harness.service.approve_plan(principal(ANA, agent=AGENT), human_id, version=1, reason=None)


async def test_a_revision_against_an_old_version_is_stale(harness: Harness) -> None:
    human_id = await harness.spec()
    await harness.service.revise_plan(principal(BEN), human_id, body=SPEC + "x", title=None, reason="x", based_on=1)
    with pytest.raises(StaleVersion):
        await harness.service.revise_plan(principal(BEN), human_id, body=SPEC + "y", title=None, reason="y", based_on=1)


async def test_an_older_version_reads_with_its_own_body(harness: Harness) -> None:
    human_id = await harness.spec()
    await harness.service.revise_plan(
        principal(BEN), human_id, body="new body", title=None, reason="rewrite", based_on=1
    )
    old = await harness.service.plan(principal(BEN), human_id, version=1)
    assert (old.plan.body.text, old.body_version, old.plan.version) == (SPEC, 1, 2)
    with pytest.raises(NotFound):
        await harness.service.plan(principal(BEN), human_id, version=9)


async def test_a_maintainer_supersedes_a_plan_with_another(harness: Harness) -> None:
    old, new = await harness.spec(), await harness.spec()
    with pytest.raises(Forbidden):
        await harness.service.supersede_plan(principal(BEN), old, by=new, reason="replaced by the v2 spec")
    view = await harness.service.supersede_plan(principal(ANA), old, by=new, reason="replaced by the v2 spec")
    assert (view.plan.state, view.superseded_by_human_id) == (PlanState.SUPERSEDED, new)


async def test_a_body_hash_from_devkit_that_differs_is_recorded_as_drift(harness: Harness) -> None:
    human_id = await harness.spec()
    same = await harness.service.verify_body(principal(BEN), human_id, sha256=body_sha256(SPEC))
    other = await harness.service.verify_body(principal(BEN), human_id, sha256="0" * 64)
    assert (same.matches, other.matches, other.version) == (True, False, 1)
    assert len(harness.entries("plan.body_drift_detected")) == 1


async def test_revisions_list_newest_first_with_their_reasons(harness: Harness) -> None:
    human_id = await harness.spec()
    await harness.service.revise_plan(principal(BEN), human_id, body="v2", title=None, reason="second", based_on=1)
    page = await harness.service.revisions(principal(CARL), human_id, limit=None, cursor=None)
    assert [
        (view.revision.version, view.revision.reason.text if view.revision.reason else None) for view in page.items
    ] == [
        (2, "second"),
        (1, "first draft"),
    ]


async def test_other_contexts_find_plans_by_their_human_ids(harness: Harness) -> None:
    human_id = await harness.spec()
    found = await ItemDirectory(MemoryItems(), harness.plans).plans_by_human_id(ORG, [human_id, "P-zzzzzzzzzzzz"])
    assert list(found) == [human_id]
    assert (found[human_id].title, found[human_id].kind) == ("Invoice export", "spec")


async def test_an_approval_is_recorded_in_the_ledger_and_named_by_plan_approved(harness: Harness) -> None:
    human_id = await harness.spec()
    view = await harness.service.approve_plan(principal(ANA), human_id, version=1, reason=None)
    assert harness.approvals.calls == [(view.plan.id, human_id, 1, harness.project)]
    (entry,) = harness.entries("plan.approved")
    assert entry.payload["approval"] == str(RecordingPlanApprovals.APPROVAL)
