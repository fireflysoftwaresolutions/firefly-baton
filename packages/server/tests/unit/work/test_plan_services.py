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
from baton_server.shared.kernel.confirmations import confirmed
from baton_server.shared.kernel.errors import (
    Conflict,
    Forbidden,
    NotFound,
    PersonRequired,
    StaleVersion,
    TransitionNotAllowed,
)
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Scope, Surface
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
MIGRATION = "# Migration\n\nThe refunds move from the old ledger in three steps.\n"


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
        # The person's own CLI (a device token) unless an agent acts: the token kind channel_of reads.
        token_kind="session" if agent is not None else "device",
        token_id=uuid.UUID(int=0xD0) if agent is None else None,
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
    """An approval covers the version it names; a changed body afterwards resets it."""
    human_id = await harness.spec()
    approved = await harness.service.approve_plan(principal(ANA), human_id, version=1, reason=None)
    assert (approved.plan.state, approved.plan.approved_version, approved.plan.version) == (PlanState.APPROVED, 1, 2)
    revised = await harness.service.revise_plan(
        principal(BEN), human_id, body=SPEC + "\n- **R3** XLSX.\n", title=None, reason="XLSX was asked for", based_on=2
    )
    assert (revised.plan.state, revised.plan.version) == (PlanState.DRAFT, 3)
    (entry,) = harness.entries("plan.revised")
    assert (entry.payload["approval_reset_from"], entry.payload["anchors_added"]) == (1, ["R3"])


async def test_a_changed_approved_plan_goes_back_to_draft_and_its_revision_names_the_approval(harness: Harness) -> None:
    """AC-101 (in part: the changelog line's words): P-1 is approved at version 3; Ana revises its body with a
    reason, so P-1 is draft at version 4, which stores the full body and its SHA-256, and its changelog line names the
    version the approval covered (2: approvePlan moves the plan to the next version, so version 3 is the approval's)."""
    human_id = await harness.spec()
    currencies = SPEC + "- **R3** (v1) One file per currency.\n"
    await harness.service.revise_plan(
        principal(BEN), human_id, body=currencies, title=None, reason="currencies", based_on=1
    )
    approved = await harness.service.approve_plan(principal(ANA), human_id, version=2, reason=None)
    assert (approved.plan.state, approved.plan.version) == (PlanState.APPROVED, 3)
    changed = currencies + "- **R4** (v1) XLSX as well.\n"

    revised = await harness.service.revise_plan(
        principal(ANA), human_id, body=changed, title=None, reason="XLSX was asked for", based_on=3
    )

    assert (revised.plan.state, revised.plan.version) == (PlanState.DRAFT, 4)
    stored = (await harness.service.plan(principal(CARL), human_id, version=4)).plan
    assert (stored.body.text, stored.sha256) == (changed, body_sha256(changed))
    latest = (await harness.service.revisions(principal(CARL), human_id, limit=1, cursor=None)).items[0].revision
    assert (latest.version, latest.sha256, latest.approval_covered_version) == (4, body_sha256(changed), 2)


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
    with pytest.raises(PersonRequired):
        await harness.service.approve_plan(principal(ANA, agent=AGENT), human_id, version=1, reason=None)


async def test_the_device_token_approves_a_plan_only_with_a_used_person_confirmation(harness: Harness) -> None:
    """The red team's device token approved a plan as the person, with no confirmation (ADR 0047)."""
    human_id = await harness.spec()
    ana = dataclasses.replace(principal(ANA), confirmation_required=True)
    with pytest.raises(PersonRequired) as refused:
        await harness.service.approve_plan(ana, human_id, version=1, reason=None)
    assert refused.value.extensions["how"] == {"console_path": f"/plans/{human_id}"}
    with confirmed(ana):
        approved = await harness.service.approve_plan(ana, human_id, version=1, reason=None)
    assert approved.plan.state is PlanState.APPROVED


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


async def test_superseding_needs_write_on_the_successor_too(harness: Harness) -> None:
    old = await harness.spec()
    web = await harness.portfolio.register_project(
        principal(ANA), ProjectRegistration(key="acme/web", name="Web", team_id=TEAM)
    )
    viewed = await harness.service.create_plan(
        principal(BEN), kind="spec", title="Checkout copy", body=SPEC, project_id=web.project.id, reason="first draft"
    )
    await harness.portfolio.put_grant(
        principal(ANA), harness.project, CARL, role="maintainer", reason="Carl leads the invoice export"
    )
    with pytest.raises(Forbidden) as refused:
        await harness.service.supersede_plan(
            principal(CARL), old, by=viewed.plan.human_id, reason="replaced by the checkout copy"
        )
    assert refused.value.extensions["role"] == "viewer"
    assert (await harness.service.plan(principal(CARL), old)).plan.state is PlanState.DRAFT


async def test_an_archived_superseded_plans_project_answers_409_before_the_successors_role(harness: Harness) -> None:
    """The superseded plan's rights come first, its role and then its project's archive (409): Carl maintains the
    archived project and only views the successor's, and he hears that the project is archived, not his role."""
    old = await harness.spec()
    web = await harness.portfolio.register_project(
        principal(ANA), ProjectRegistration(key="acme/web", name="Web", team_id=TEAM)
    )
    viewed = await harness.service.create_plan(
        principal(BEN), kind="spec", title="Checkout copy", body=SPEC, project_id=web.project.id, reason="first draft"
    )
    await harness.portfolio.put_grant(
        principal(ANA), harness.project, CARL, role="maintainer", reason="Carl leads the invoice export"
    )
    await harness.portfolio.archive_project(principal(ANA), harness.project, reason="The invoice export shipped")

    with pytest.raises(Conflict) as refused:
        await harness.service.supersede_plan(
            principal(CARL), old, by=viewed.plan.human_id, reason="replaced by the checkout copy"
        )

    assert refused.value.slug is ProblemType.ARCHIVED_PROJECT


async def test_a_body_hash_from_devkit_that_differs_is_recorded_as_drift(harness: Harness) -> None:
    """AC-495: A body changed without a revision is reported."""
    human_id = await harness.spec()
    same = await harness.service.verify_body(principal(BEN), human_id, sha256=body_sha256(SPEC))
    other = await harness.service.verify_body(principal(BEN), human_id, sha256="0" * 64)
    assert (same.matches, other.matches, other.version) == (True, False, 1)
    assert len(harness.entries("plan.body_drift_detected")) == 1


async def test_an_initiative_doc_revises_to_its_next_version_and_refuses_an_approval(harness: Harness) -> None:
    """AC-150: the import made MIGRATION.md of the initiative Refunds a plan of kind doc. Ana revises it with a
    reason: it is at version 2 with the new body's hash, and the reason is its changelog line. Ben's approval is
    refused with "A doc has no approval.", and the doc stays a doc, with no state."""
    refunds = await harness.portfolio.create_initiative(
        principal(ANA), slug="refunds", name="Refunds", project_ids=[harness.project]
    )
    imported = await harness.service.create_plan(
        principal(ANA),
        kind="doc",
        title="MIGRATION.md",
        body=MIGRATION,
        initiative_id=refunds.initiative.id,
        reason="imported from the handoff repository",
    )
    doc = imported.plan.human_id
    revised_body = MIGRATION + "- **R1** (v1) Refunds move per currency.\n"

    revised = await harness.service.revise_plan(
        principal(ANA), doc, body=revised_body, title=None, reason="Refunds now move per currency", based_on=1
    )
    with pytest.raises(TransitionNotAllowed) as refused:
        await harness.service.approve_plan(principal(BEN), doc, version=2, reason=None)

    latest = (await harness.service.revisions(principal(ANA), doc, limit=1, cursor=None)).items[0].revision
    assert (revised.plan.version, revised.plan.sha256) == (2, body_sha256(revised_body))
    assert (latest.version, latest.reason.text if latest.reason else None) == (2, "Refunds now move per currency")
    assert (refused.value.status, refused.value.detail) == (409, "A doc has no approval.")
    assert (await harness.service.plan(principal(ANA), doc)).plan.state is None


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


UNKNOWN_PLAN = "P-ihu5cyodam75"


def refusal(error: BaseException) -> tuple[object, ...]:
    """What a caller learns from a refusal: its kind, status, problem slug, detail and extensions."""
    assert isinstance(error, (NotFound, Forbidden))
    return type(error), error.status, error.slug, error.detail, error.extensions


async def test_a_token_without_the_plans_scope_learns_nothing_of_a_hidden_initiatives_plan(harness: Harness) -> None:
    """R1.5: whether the plan exists is decided before the token's scope, so Carl's read-only token, refused a revision
    of a plan of an initiative he may not see, gets the very refusal an unknown plan gets, not insufficient-scope."""
    treasury = await harness.portfolio.register_project(
        principal(ANA), ProjectRegistration(key="acme/treasury", name="Treasury", team_id=TEAM, visibility="team")
    )
    close = await harness.portfolio.create_initiative(
        principal(ANA), slug="cash-close", name="Cash close", project_ids=[treasury.project.id]
    )
    plan = await harness.service.create_plan(
        principal(ANA), kind="plan", title="Q1 cash forecast", body=SPEC, initiative_id=close.initiative.id
    )
    reader = dataclasses.replace(principal(CARL), scopes=ALL_SCOPES - {Scope.PLANS})
    refused = []
    for ref in (plan.plan.human_id, UNKNOWN_PLAN):
        with pytest.raises((NotFound, Forbidden)) as caught:
            await harness.service.revise_plan(reader, ref, body="new body", title=None, reason="rewrite", based_on=1)
        refused.append(refusal(caught.value))

    assert refused[0] == refused[1]
    assert refused[0][2] is ProblemType.NOT_FOUND


ADR_SECTIONS = "## Context\n\n## Decision\n\n## Options considered\n\n## Consequences\n\n"
SPEC_SECTIONS = (
    "## Summary\n\n## Problem\n\n## Who it is for\n\n## Requirements\n\n## Out of scope\n\n"
    "## Acceptance criteria\n\n## Risks\n\n## Open questions\n\n"
)


async def test_each_plan_kind_has_its_template_sections(harness: Harness) -> None:
    """AC-494: Ana creates a spec, an ADR and a doc in Payments, and a plan in the initiative Refunds, none with a
    body: each gets an id with the prefix P-, the spec and the ADR start with their kind's template sections and the
    doc with none, and the initiative's plan is scoped to Refunds."""
    refunds = await harness.portfolio.create_initiative(
        principal(ANA), slug="refunds", name="Refunds", project_ids=[harness.project]
    )
    made = {
        kind: (
            await harness.service.create_plan(
                principal(ANA), kind=kind, title=f"Refund {kind}", body=None, project_id=harness.project
            )
        ).plan
        for kind in ("spec", "adr", "doc")
    }
    scoped = (
        await harness.service.create_plan(
            principal(ANA), kind="plan", title="Refund rules", body=None, initiative_id=refunds.initiative.id
        )
    ).plan

    assert [plan.human_id[:2] for plan in (*made.values(), scoped)] == ["P-"] * 4
    assert {kind: plan.body.text for kind, plan in made.items()} == {
        "spec": SPEC_SECTIONS,
        "adr": ADR_SECTIONS,
        "doc": "",
    }
    assert (scoped.initiative_id, scoped.project_id) == (refunds.initiative.id, None)


async def test_a_given_empty_body_is_kept_and_a_left_out_one_is_hashed_as_its_template(harness: Harness) -> None:
    given = await harness.service.create_plan(
        principal(BEN), kind="adr", title="Card issuer", body="", project_id=harness.project
    )
    left_out = await harness.service.create_plan(
        principal(BEN), kind="adr", title="Card issuer", body=None, project_id=harness.project
    )

    assert (given.plan.body.text, given.plan.sha256) == ("", body_sha256(""))
    assert (left_out.plan.body.text, left_out.plan.sha256) == (ADR_SECTIONS, body_sha256(ADR_SECTIONS))
