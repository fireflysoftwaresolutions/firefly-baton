"""Distribution (ADR 0044 decision 6, R55): a deterministic preview by capability and load over people and their
agents (an agent counting the lower of its own and its person's free capacity, H4), work left alone with why, and an
apply of exactly what was previewed or 412 with a fresh preview."""

import dataclasses
import datetime as dt
import uuid

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.assignment import Assignment, Holder, UnitKind, Via
from baton_server.shared.kernel.errors import PersonRequired, StaleVersion, ValidationFailed
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.principal import Principal
from baton_server.work.application.assignments import AssigneeSpec
from baton_server.work.application.distribution import (
    PEOPLE_CHANGED,
    DistributionDeps,
    DistributionService,
    Preview,
    UnitInput,
    differences,
)
from baton_server.work.application.plan_work import PlanWorkDeps, PlanWorkService
from baton_server.work.application.services import ItemUpdate, TransitionInput
from packages.server.tests.unit.work.fakes import MemoryPositions
from packages.server.tests.unit.work.test_plan_work import WHY, Plans, _PlanRuns, _Step
from packages.server.tests.unit.work.test_work_services import ANA, BEN, CARL_IN_PROJECT, Harness, principal

DANA = CARL_IN_PROJECT
BENS_AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e170000b0b")
ANAS_AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e170000a0a")
TODAY = dt.date(2026, 12, 21)
AGENT_SESSION_KIND = "session"  # the kind of token an agent's session holds
STAFFING = "first pass of the Q1 close"


class Distribution:
    def __init__(self, harness: Harness) -> None:
        self.harness = harness
        self.plans = Plans(harness)
        self.service = DistributionService(
            DistributionDeps(
                plans=self.plans.service,
                plan_work=self.plans.work,
                work=harness.service,
                items=harness.items,
                assignments=harness.assignments,
                portfolio=harness.portfolio_api,
                directory=harness.directory,
                journal=Journal(harness.memory, harness.clock, positions=MemoryPositions(head=7)),
                load=harness.load,
            )
        )

    async def plan_with(self, *titles: str, capability: str | None = None) -> tuple[str, list[str]]:
        plan = await self.plans.plan(by=ANA)
        items = [await self.harness.new(title, by=ANA, capability=capability) for title in titles]
        await self.plans.work.add_work(principal(ANA), plan, items=items, runs=[], reason=WHY)
        return plan, items


@pytest.fixture
async def dist() -> Distribution:
    harness = Harness()
    await harness.setup()
    harness.directory.capacities = {ANA: 1, BEN: 4, DANA: 2}
    harness.directory.capabilities = {BEN: ("research",)}
    harness.directory.agent(BENS_AGENT, BEN, capabilities=("research", "code"), capacity=3)
    return Distribution(harness)


def proposed(preview: Preview) -> list[tuple[str, uuid.UUID | None]]:
    """Each unit's title and whom it goes to: the agent when an agent, else the person."""
    found: list[tuple[str, uuid.UUID | None]] = []
    for proposal in preview.proposals:
        title = proposal.unit.item.item.title if proposal.unit.item is not None else ""
        holder = proposal.proposed
        found.append((title, (holder.agent_id or holder.member_id) if holder is not None else None))
    return found


async def test_by_load_each_unit_goes_to_the_most_free_capacity_and_adds_to_its_load(dist: Distribution) -> None:
    plan, _ = await dist.plan_with("Interview five distributors", "Draft the pricing section", "Check the survey data")
    preview = await dist.service.preview(principal(ANA), plan, by=("load",), reassign_not_started=False)
    # Ben has 4 free, his agent 3 (the lower of its 3 and Ben's 4), Dana 2, Ana 1; each proposal adds to the load,
    # and a tie goes to fewer open units (Ben's agent before Ben, then Dana before both)
    assert proposed(preview) == [
        ("Interview five distributors", BEN),
        ("Draft the pricing section", BENS_AGENT),
        ("Check the survey data", DANA),
    ]
    assert preview.proposals[0].why == "free capacity 4"
    assert (preview.position, preview.remaining, preview.can_apply, preview.message) == (7, 0, True, None)


async def test_an_agent_counts_the_lower_of_its_own_and_its_persons_free_capacity(dist: Distribution) -> None:
    """AC-346 (in part: the second step to Ben): An agent gets no more than its person has free."""
    dist.harness.directory.capacities[BEN] = 1
    plan, _ = await dist.plan_with("Map the competitors", capability="research")
    preview = await dist.service.preview(principal(ANA), plan, by=("capability", "load"), reassign_not_started=False)
    [proposal] = preview.proposals
    assert proposal.proposed is not None
    assert proposal.proposed.member_id == BEN
    assert proposal.why == "has research; free capacity 1"
    frees = {(h.agent_id or h.member_id): free for h, free, _, _ in proposal.candidates}
    assert frees == {BEN: 1, BENS_AGENT: 1}


async def test_work_in_progress_and_assigned_work_are_left_alone_with_why(dist: Distribution) -> None:
    """AC-300 (in part: apply assigns only the step): A distribution leaves work in progress alone."""
    plan, (started, assigned) = await dist.plan_with("Interview five distributors", "Draft the pricing section")
    await dist.harness.service.transition_item(principal(DANA), started, TransitionInput("start", branch="feat/x"))
    await dist.harness.service.update_item(
        principal(ANA), assigned, ItemUpdate(assignee_member_id=DANA), based_on=1, reason=None
    )
    preview = await dist.service.preview(principal(ANA), plan, by=("load",), reassign_not_started=False)
    assert [(p.offered, p.why) for p in preview.proposals] == [
        (False, "Dana is working on it."),
        (False, "It is assigned; reassign not started work to change it."),
    ]
    assert preview.message == "This plan has no work to assign."
    again = await dist.service.preview(principal(ANA), plan, by=("load",), reassign_not_started=True)
    assert [p.offered for p in again.proposals] == [False, True]


async def test_someone_away_today_is_no_candidate(dist: Distribution) -> None:
    dist.harness.directory.away(BEN, TODAY)
    plan, _ = await dist.plan_with("Interview five distributors")
    preview = await dist.service.preview(principal(ANA), plan, by=("load",), reassign_not_started=False)
    holders = {h.member_id for h, *_ in preview.proposals[0].candidates}
    assert BEN not in holders
    assert preview.proposals[0].proposed is not None
    assert preview.proposals[0].proposed.member_id == DANA


async def test_a_unit_nobody_with_its_capability_can_take_names_who_has_it_and_is_away(dist: Distribution) -> None:
    """AC-328: Away people are offered no work, and their notes stay private (the preview).

    Only Ben's agent has code, and Ben is away, so neither is a candidate: the reason names Ben and his return.
    Dana is away too but has no code, so it does not name her."""
    dist.harness.directory.away(BEN, dt.date(2027, 1, 6))
    dist.harness.directory.away(DANA, dt.date(2027, 1, 9))
    plan, _ = await dist.plan_with("Fix the export job", capability="code")
    preview = await dist.service.preview(principal(ANA), plan, by=("capability", "load"), reassign_not_started=False)
    [proposal] = preview.proposals
    assert (proposal.proposed, proposal.why) == (None, "No one with code has free capacity: Ben is away until Jan 6.")


async def test_a_unit_nobody_has_the_capability_for_names_nobody_away_without_it(dist: Distribution) -> None:
    dist.harness.directory.away(DANA, dt.date(2027, 1, 9))
    plan, _ = await dist.plan_with("Translate the brief", capability="translation")
    preview = await dist.service.preview(principal(ANA), plan, by=("capability", "load"), reassign_not_started=False)
    assert preview.proposals[0].why == "No one with translation has free capacity."


async def test_by_load_alone_a_unit_nobody_can_take_names_no_capability(dist: Distribution) -> None:
    for member in (ANA, BEN, DANA):
        dist.harness.directory.away(member, dt.date(2027, 1, 6))
    plan, _ = await dist.plan_with("Fix the export job", capability="code")
    preview = await dist.service.preview(principal(ANA), plan, by=("load",), reassign_not_started=False)
    assert preview.proposals[0].why == "No one available has free capacity."


async def test_applying_changes_exactly_the_previewed_units_as_one_change_set(dist: Distribution) -> None:
    plan, (first, second) = await dist.plan_with("Interview five distributors", "Draft the pricing section")
    preview = await dist.service.preview(principal(ANA), plan, by=("load",), reassign_not_started=False)
    changes = [(f"item:{first}", AssigneeSpec(member_id=BEN)), (f"item:{second}", AssigneeSpec(member_id=DANA))]
    applied = await dist.service.apply(
        principal(ANA),
        plan,
        by=("load",),
        reassign_not_started=False,
        inputs_sha256=preview.inputs_sha256,
        changes=changes,
        reason="first pass of the Q1 close",
    )
    assert [view.item.assignee_member_id for view in applied.views] == [BEN, DANA]
    assigned = [e.payload for e in dist.harness.entries("item.assigned") if e.payload.get("via") == "distribution"]
    assert {p["distribution"] for p in assigned} == {str(applied.distribution)}
    [entry] = dist.harness.entries("distribution.applied")
    assert (entry.payload["units"], entry.payload["inputs_sha256"]) == (2, preview.inputs_sha256)


async def test_an_apply_tells_each_person_once_with_the_units_they_got_or_lost(dist: Distribution) -> None:
    plan, (first, second, third) = await dist.plan_with("Collect sources", "Screen sources", "Price the fee model")
    await dist.harness.service.update_item(
        principal(ANA), third, ItemUpdate(assignee_member_id=DANA), based_on=1, reason=None
    )
    preview = await dist.service.preview(principal(ANA), plan, by=("load",), reassign_not_started=True)
    told = len(dist.harness.inbox.summaries)
    await dist.service.apply(
        principal(ANA),
        plan,
        by=("load",),
        reassign_not_started=True,
        inputs_sha256=preview.inputs_sha256,
        changes=[(f"item:{item}", AssigneeSpec(member_id=BEN)) for item in (first, second, third)],
        reason=STAFFING,
    )
    assert sorted(dist.harness.inbox.summaries[told:]) == [
        ((BEN,), "assignment", f"{plan} distributed by Ana, you got {first}, {second}, {third}"),
        ((DANA,), "assignment", f"{plan} distributed by Ana, you lost {third}"),
    ]
    # The reason is Ana's text: beside each summary with its author, never inside it (D258).
    assert sorted(dist.harness.inbox.reasons) == [((BEN,), STAFFING, ANA), ((DANA,), STAFFING, ANA)]


class _StepRuns(_PlanRuns):
    """The plan's runs with their steps, recording each step a distribution assigns and how it asked."""

    def __init__(self, *steps: _Step) -> None:
        super().__init__(*steps)
        self.applied: list[tuple[uuid.UUID, Holder | None, bool]] = []

    async def assign_step_for_distribution(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        responsible: Holder | None,
        *,
        reason: TextField | None,
        distribution_id: uuid.UUID,
        confirmed_tool: bool = False,
        session_is_own_chat: bool = False,
        tell: bool = True,
    ) -> Assignment:
        self.applied.append((step_id, responsible, tell))
        return Assignment(UnitKind.STEP, Via.DISTRIBUTION, responsible, None, frozenset(), frozenset(), None, None)


def with_steps(dist: Distribution, runs: _StepRuns) -> DistributionService:
    """The distribution service over a plan whose runs have ``runs``' steps."""
    harness = dist.harness
    work = PlanWorkService(
        PlanWorkDeps(
            plans=harness.plans,
            items=harness.items,
            work=harness.service,
            plan_service=dist.plans.service,
            portfolio=harness.portfolio_api,
            directory=harness.directory,
            runs=runs,
            load=harness.load,
            inbox=harness.inbox,
        )
    )
    return DistributionService(
        DistributionDeps(
            plans=dist.plans.service,
            plan_work=work,
            work=harness.service,
            items=harness.items,
            assignments=harness.assignments,
            portfolio=harness.portfolio_api,
            directory=harness.directory,
            journal=Journal(harness.memory, harness.clock, positions=MemoryPositions(head=7)),
            runs=runs,
            load=harness.load,
        )
    )


async def test_an_apply_lists_a_step_in_the_persons_one_entry_and_the_step_sends_no_notice_of_its_own(
    dist: Distribution,
) -> None:
    plan, _ = await dist.plan_with()
    step_id = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a041")
    run_id = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a001")
    runs = _StepRuns(_Step(run_id, None, step_id, 1, "Price the fee model", project_id=dist.harness.project))
    service = with_steps(dist, runs)
    preview = await service.preview(principal(ANA), plan, by=("load",), reassign_not_started=False)
    unit = f"step:{encode('stp', step_id)}"
    told = len(dist.harness.inbox.summaries)
    await service.apply(
        principal(ANA),
        plan,
        by=("load",),
        reassign_not_started=False,
        inputs_sha256=preview.inputs_sha256,
        changes=[(unit, AssigneeSpec(member_id=BEN))],
        reason=STAFFING,
    )
    assert runs.applied == [(step_id, Holder.person(BEN), False)]
    assert dist.harness.inbox.summaries[told:] == [
        ((BEN,), "assignment", f"{plan} distributed by Ana, you got {encode('stp', step_id)}"),
    ]


async def test_a_large_apply_lists_what_fits_in_one_inbox_entry_and_counts_the_rest(dist: Distribution) -> None:
    dist.harness.directory.capacities[BEN] = 40
    plan, items = await dist.plan_with(*(f"Review chapter {n}" for n in range(1, 31)))
    preview = await dist.service.preview(principal(ANA), plan, by=("load",), reassign_not_started=False)
    told = len(dist.harness.inbox.summaries)
    await dist.service.apply(
        principal(ANA),
        plan,
        by=("load",),
        reassign_not_started=False,
        inputs_sha256=preview.inputs_sha256,
        changes=[(f"item:{item}", AssigneeSpec(member_id=BEN)) for item in items],
        reason=STAFFING,
    )
    [(members, _, summary)] = dist.harness.inbox.summaries[told:]
    listed = summary.removeprefix(f"{plan} distributed by Ana, you got ")
    shown, _, more = listed.partition(" and ")
    assert (members, len(summary) <= 300) == ((BEN,), True)
    assert shown.split(", ") == items[: len(shown.split(", "))]
    assert more == f"{len(items) - len(shown.split(', '))} more"


async def test_an_apply_over_changed_inputs_answers_412_with_a_fresh_preview_and_changes_nothing(
    dist: Distribution,
) -> None:
    """Without the preview's position the past cannot be read: the 412 says only that the people or their capacity,
    load or away periods changed, and nothing applies."""
    plan, (first,) = await dist.plan_with("Interview five distributors")
    preview = await dist.service.preview(principal(ANA), plan, by=("load",), reassign_not_started=False)
    dist.harness.directory.capacities[BEN] = 1
    with pytest.raises(StaleVersion) as stale:
        await dist.service.apply(
            principal(ANA),
            plan,
            by=("load",),
            reassign_not_started=False,
            inputs_sha256=preview.inputs_sha256,
            changes=[(f"item:{first}", AssigneeSpec(member_id=BEN))],
            reason="first pass of the Q1 close",
        )
    assert stale.value.extensions["fresh"].inputs_sha256 != preview.inputs_sha256
    assert stale.value.extensions["differences"] == [PEOPLE_CHANGED]  # the units read alike: the people changed
    assert (await dist.harness.service.item(principal(ANA), first)).item.assignee_member_id is None


async def test_a_stale_preview_names_an_agents_capacity_change_with_its_person_and_label(dist: Distribution) -> None:
    """AC-299: A stale preview is refused and nothing applies: Ana's Claude Cowork agent goes from capacity 4 to 1
    after the preview; the apply answers 412 with a fresh preview naming that change, and nothing is assigned."""
    dist.harness.directory.person(ANA, "Ana Ruiz")
    dist.harness.directory.agent(ANAS_AGENT, ANA, capacity=4, label="Claude Cowork")
    plan, (first,) = await dist.plan_with("Interview five distributors")
    preview = await dist.service.preview(principal(ANA), plan, by=("load",), reassign_not_started=False)
    dist.harness.history.take(preview.position)
    dist.harness.directory.keep(preview.position)
    dist.harness.directory.agent(ANAS_AGENT, ANA, capacity=1, label="Claude Cowork")
    with pytest.raises(StaleVersion) as stale:
        await dist.service.apply(
            principal(ANA),
            plan,
            by=("load",),
            reassign_not_started=False,
            inputs_sha256=preview.inputs_sha256,
            changes=[(f"item:{first}", AssigneeSpec(member_id=BEN))],
            reason=STAFFING,
            basis_position=preview.position,
        )
    assert stale.value.extensions["differences"] == ["Ana Ruiz · Claude Cowork agent: capacity 4 → 1"]
    assert (await dist.harness.service.item(principal(ANA), first)).item.assignee_member_id is None


async def test_a_stale_preview_names_a_persons_capacity_change_and_each_agent_by_its_host_without_a_label(
    dist: Distribution,
) -> None:
    """Ben's capacity goes from 4 to 2 and his agent's, which has no label, from 3 to 5: one difference each, the
    person's first, the agent named by its host."""
    plan, (first,) = await dist.plan_with("Interview five distributors")
    preview = await dist.service.preview(principal(ANA), plan, by=("load",), reassign_not_started=False)
    dist.harness.history.take(preview.position)
    dist.harness.directory.keep(preview.position)
    dist.harness.directory.capacities[BEN] = 2
    dist.harness.directory.agent(BENS_AGENT, BEN, capabilities=("research", "code"), capacity=5)
    with pytest.raises(StaleVersion) as stale:
        await dist.service.apply(
            principal(ANA),
            plan,
            by=("load",),
            reassign_not_started=False,
            inputs_sha256=preview.inputs_sha256,
            changes=[(f"item:{first}", AssigneeSpec(member_id=BEN))],
            reason=STAFFING,
            basis_position=preview.position,
        )
    assert stale.value.extensions["differences"] == [
        "Ben: capacity 4 → 2",
        "Ben · claude-cowork agent: capacity 3 → 5",
    ]


async def test_a_412_names_each_unit_that_changed_against_the_preview_read_as_of_its_position(
    dist: Distribution,
) -> None:
    plan, (first, second) = await dist.plan_with("Interview five distributors", "Draft the pricing section")
    preview = await dist.service.preview(principal(ANA), plan, by=("load",), reassign_not_started=False)
    dist.harness.history.take(preview.position)
    await dist.harness.service.transition_item(principal(DANA), first, TransitionInput(event="start"))
    third = await dist.harness.new("Size the market", by=ANA)
    await dist.plans.work.add_work(principal(ANA), plan, items=[third], runs=[], reason=WHY)
    with pytest.raises(StaleVersion) as stale:
        await dist.service.apply(
            principal(ANA),
            plan,
            by=("load",),
            reassign_not_started=False,
            inputs_sha256=preview.inputs_sha256,
            changes=[(f"item:{second}", AssigneeSpec(member_id=BEN))],
            reason="first pass of the Q1 close",
            basis_position=preview.position,
        )
    assert stale.value.extensions["differences"] == sorted(
        [
            f"{first} moved from ready to in progress.",
            f"{third} was added to the plan.",
        ],
        key=lambda text: text.split(" ")[0],  # in the units' key order
    )


def test_the_differences_of_two_reads_name_each_unit_in_fixed_words() -> None:
    before = {
        "item:T-ihu5cyodam75": UnitInput("ready", None, 1, False),
        "item:T-ihu5cyodam76": UnitInput("ready", {"kind": "person", "id": "a"}, 2, False),
        "step:stp_01jfb0q4z6x8n2m4k6h8g0f2d4": UnitInput("pending", None, 1, False),
    }
    after = {
        "item:T-ihu5cyodam75": UnitInput("ready", None, 2, True),
        "item:T-ihu5cyodam76": UnitInput("ready", {"kind": "person", "id": "a"}, 3, False),
    }
    assert differences(before, after) == [
        "T-ihu5cyodam75 was locked.",
        "T-ihu5cyodam76 changed.",
        "stp_01jfb0q4z6x8n2m4k6h8g0f2d4 left the plan.",
    ]
    assert differences(after, after) == []


async def test_an_agent_previews_but_never_applies_and_an_apply_needs_a_reason(dist: Distribution) -> None:
    """AC-301 (in part: the confirmed chat apply): An agent previews and its person applies."""
    plan, (first,) = await dist.plan_with("Interview five distributors")
    agent = dataclasses.replace(principal(ANA), agent_id=BENS_AGENT, token_kind=AGENT_SESSION_KIND)
    preview = await dist.service.preview(agent, plan, by=("load",), reassign_not_started=False)
    assert preview.can_apply is False
    change = [(f"item:{first}", AssigneeSpec(member_id=BEN))]
    with pytest.raises(PersonRequired):
        await dist.service.apply(
            agent, plan, by=("load",), reassign_not_started=False, inputs_sha256=preview.inputs_sha256,
            changes=change, reason="first pass of the Q1 close",
        )  # fmt: skip
    with pytest.raises(ValidationFailed) as short:
        await dist.service.apply(
            principal(ANA), plan, by=("load",), reassign_not_started=False, inputs_sha256=preview.inputs_sha256,
            changes=change, reason="short",
        )  # fmt: skip
    assert short.value.slug is ProblemType.REASON_REQUIRED
