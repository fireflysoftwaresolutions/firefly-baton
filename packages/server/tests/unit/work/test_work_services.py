"""Work item use cases over the real portfolio: rights, locks through coordination, dependencies, hierarchy,
comments and mentions, watchers, labels, reconcile, merges, lock expiry, changelog and search."""

import dataclasses
import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from baton_protocol.problems import ProblemType
from baton_server.coordination.domain.events import ItemLockChanged, ItemLockExpired
from baton_server.handoffs.domain.events import HandoffAccepted
from baton_server.inbox.domain.events import TeamAssignmentTaken
from baton_server.journal.application.api import AsOf, Entry
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.portfolio.application.milestones import MilestoneService
from baton_server.portfolio.application.services import PortfolioDeps, PortfolioService, ProjectRegistration
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, PersonRequired, ValidationFailed
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Surface
from baton_server.work.application.api import ItemDirectory
from baton_server.work.application.assignments import AssigneeSpec, ItemAssignments, RoleChange
from baton_server.work.application.bodies import WorkBodies
from baton_server.work.application.services import (
    ItemFilters,
    ItemUpdate,
    NewItem,
    TransitionInput,
    WorkDeps,
    WorkService,
)
from baton_server.work.domain.items import ItemState
from packages.server.tests.unit.portfolio.fakes import (
    FakeDirectory,
    FixedNoteFacts,
    MemoryBindings,
    MemoryDeliveryPolicies,
    MemoryGrants,
    MemoryInitiatives,
    MemoryMilestones,
    MemoryNotes,
    MemoryPolicies,
    MemoryProjects,
    MemorySources,
    journal,
)
from packages.server.tests.unit.registry.fakes import seeded_registry
from packages.server.tests.unit.work.fakes import (
    FakeCoordination,
    FakeMerges,
    FakeSessions,
    Lock,
    MemoryBoardLimits,
    MemoryComments,
    MemoryGraph,
    MemoryItems,
    MemoryLabels,
    MemoryLoad,
    MemoryPlans,
    MemorySearch,
    MemoryUnitLockChanges,
    MemoryWatches,
    MemoryWorkHistory,
    ReaderSpentTime,
    RecordingTakes,
)
from packages.server.tests.web.support import FakeReferences, schema_named, validate

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
TEAM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000aa")
OTHER_TEAM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000bb")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")  # lead
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")  # member
CARL = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c0c0")  # other team
SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5e5510000001")
CARL_IN_PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000d0d0")  # Dana, a second member of the project's team
ANAS_AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e17000a0a0")
WHY = "the customer asked for it on the call"


DEVICE_TOKEN, SESSION_TOKEN = "device", "session"  # the kinds of token a caller holds, not secrets


def principal(member: uuid.UUID) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=ALL_SCOPES,
        trust=TrustLevel.DEVICE_CLI,
        surface=Surface.LOCAL,
        member_id=member,
        org_role=OrgRole.MEMBER,
        token_kind=DEVICE_TOKEN,
    )


class Harness:
    def __init__(self) -> None:
        self.journal, self.memory, self.clock = journal()
        self.directory = FakeDirectory()
        for member, name in ((ANA, "Ana"), (BEN, "Ben"), (CARL, "Carl"), (CARL_IN_PROJECT, "Dana")):
            self.directory.person(member, name)
        self.directory.join(ANA, TEAM, "lead")
        self.directory.join(BEN, TEAM, "member")
        self.directory.join(CARL_IN_PROJECT, TEAM, "member")
        self.directory.join(CARL, OTHER_TEAM, "lead")
        self.directory.teams = {TEAM: "Payments", OTHER_TEAM: "Web"}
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
                directory=self.directory,
                journal=self.journal,
                clock=self.clock,
                note_facts=FixedNoteFacts(),
            )
        )
        self.items = MemoryItems()
        self.graph = MemoryGraph(self.items)
        self.locks = FakeCoordination()
        self.inbox = RecordingTakes({"ben": BEN})
        self.merges = FakeMerges()
        self.spent = ReaderSpentTime({})
        self.search = MemorySearch()
        self.labels = MemoryLabels()
        self.registry = seeded_registry(ORG, PortfolioApi(self.portfolio), self.journal, self.clock)
        self.plans = MemoryPlans()
        self.load = MemoryLoad(self.items)
        self.board_limits = MemoryBoardLimits()
        self.history = MemoryWorkHistory(self.items, self.plans, self.board_limits)
        self.lock_changes = MemoryUnitLockChanges()
        self.milestones = MemoryMilestones()
        self.milestone_service = MilestoneService(
            self.portfolio.deps.projects,
            self.portfolio.access,
            self.journal,
            self.clock,
            milestones=self.milestones,
        )
        self.portfolio_api = PortfolioApi(self.portfolio, milestones=self.milestone_service)
        self.assignments = ItemAssignments(self.directory, self.portfolio_api, self.plans, self.locks, self.load)
        self.service = WorkService(
            WorkDeps(
                items=self.items,
                graph=self.graph,
                labels=self.labels,
                comments=MemoryComments(),
                watches=MemoryWatches(),
                search=self.search,
                portfolio=self.portfolio_api,
                locks=self.locks,
                directory=self.directory,
                journal=self.journal,
                clock=self.clock,
                registry=self.registry,
                assignments=self.assignments,
                plans=self.plans,
                load=self.load,
                inbox=self.inbox,
                merges=self.merges,
                spent=self.spent,
                sessions=FakeSessions({SESSION: "feat/export"}),
                history=self.history,
                lock_changes=self.lock_changes,
            )
        )
        self.project = uuid.UUID(int=0)

    async def setup(self, visibility: str = "organization") -> None:
        view = await self.portfolio.register_project(
            principal(ANA),
            ProjectRegistration(key="acme/payments", name="Payments", team_id=TEAM, visibility=visibility),
        )
        self.project = view.project.id

    async def new(self, title: str = "Export invoices", by: uuid.UUID = BEN, **kwargs: Any) -> str:
        view = await self.service.create_item(
            principal(by), NewItem(type="task", title=title, project_id=self.project, **kwargs)
        )
        return view.item.human_id

    def entries(self, entry_type: str) -> list[Entry]:
        return [e for entries in self.memory.entries_by_chain.values() for e in entries if e.type == entry_type]


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    return built


# Items and rights --------------------------------------------------------------------------------------------------


async def test_a_contributor_adds_an_item_to_the_projects_chain(harness: Harness) -> None:
    view = await harness.service.create_item(
        principal(BEN), NewItem(type="bug", title="Totals", project_id=harness.project)
    )
    (entry,) = harness.entries("item.created")
    assert entry.payload["human_id"] == view.item.human_id
    assert view.item.human_id.startswith("B-")
    assert (entry.project_id, entry.attribution.item_id) == (harness.project, view.item.id)


async def test_a_viewer_reads_items_but_cannot_add_one(harness: Harness) -> None:
    human_id = await harness.new()
    assert (await harness.service.item(principal(CARL), human_id)).item.human_id == human_id
    with pytest.raises(Forbidden):
        await harness.new(by=CARL)


async def test_an_item_of_a_team_project_is_invisible_outside_the_team() -> None:
    """AC-137 (in part: the who-holds 404): A team-visibility project is invisible outside the team."""
    harness = Harness()
    await harness.setup(visibility="team")
    human_id = await harness.new()
    with pytest.raises(NotFound):
        await harness.service.item(principal(CARL), human_id)
    page = await harness.service.list_items(principal(CARL), ItemFilters(), limit=None, cursor=None)
    assert page.items == []


async def test_an_unknown_label_is_refused_and_a_created_one_is_attached(harness: Harness) -> None:
    with pytest.raises(ValidationFailed):
        await harness.new(labels=["billing"])
    await harness.service.create_label(principal(BEN), name="Billing", color=None)
    human_id = await harness.new(labels=["billing"])
    assert (await harness.service.item(principal(ANA), human_id)).label_names == ["Billing"]


# Locks -------------------------------------------------------------------------------------------------------------


async def test_start_takes_the_lock_on_the_sessions_branch(harness: Harness) -> None:
    human_id = await harness.new()
    view = await harness.service.transition_item(principal(BEN), human_id, TransitionInput("start", session_id=SESSION))
    assert (view.item.state, view.item.linked_branch) == (ItemState.IN_PROGRESS, "feat/export")
    assert view.lock is not None
    assert view.lock.holder_member_id == BEN


RENEWED_AT = dt.datetime(2026, 12, 21, 11, 30, tzinfo=dt.UTC)
"""When coordination renewed Ben's lock, an hour and a half after he took it."""


def renewed_lock(lock: Lock) -> Lock:
    """The lock as coordination answers it once renewed at ``RENEWED_AT`` for the eight hours of the lock time."""
    return dataclasses.replace(
        lock, last_renewed_at=RENEWED_AT, lease_end=RENEWED_AT + dt.timedelta(hours=8), seconds_remaining=27000
    )


async def test_a_locks_body_says_when_it_was_last_renewed_and_null_before_the_first_renewal(harness: Harness) -> None:
    human_id = await harness.new()
    started = await harness.service.transition_item(
        principal(BEN), human_id, TransitionInput("start", session_id=SESSION)
    )
    assert started.lock is not None
    references = FakeReferences()
    references.person(BEN, "Ben")
    bodies = WorkBodies(references, harness.items)

    taken = await bodies.item(started)
    taken_lock = harness.locks.locks[started.item.id]
    harness.locks.locks[started.item.id] = renewed_lock(taken_lock)
    renewal = await bodies.item(await harness.service.item(principal(BEN), human_id))

    validate(renewal, schema_named("WorkItem"))
    assert (taken["lock"]["last_renewed_at"], renewal["lock"]["last_renewed_at"]) == (
        None,
        "2026-12-21T11:30:00.000000Z",
    )
    assert renewal["lock"]["lease_end"] == {"at": "2026-12-21T19:30:00.000000Z", "seconds_remaining": 27000}


async def test_an_item_read_as_of_a_moment_shows_its_lock_as_it_stood_then(harness: Harness) -> None:
    """Read as of the moment between Ben's start and the renewal, the lock is the one coordination kept then, renewed
    never; read now, it is the renewed one."""
    human_id = await harness.new()
    started = await harness.service.transition_item(
        principal(BEN), human_id, TransitionInput("start", session_id=SESSION)
    )
    assert started.lock is not None
    harness.history.take(3)
    harness.locks.keep(3)
    taken_lock = harness.locks.locks[started.item.id]
    harness.locks.locks[started.item.id] = renewed_lock(taken_lock)

    then = await harness.service.item(principal(BEN), human_id, moment=AsOf(3, RENEWED_AT, 9))
    now = await harness.service.item(principal(BEN), human_id)

    assert then.lock == taken_lock
    assert now.lock == renewed_lock(taken_lock)


async def test_every_item_entry_carries_its_verified_state_with_the_lock_it_holds(harness: Harness) -> None:
    human_id = await harness.new()
    started = await harness.service.transition_item(
        principal(BEN), human_id, TransitionInput("start", session_id=SESSION)
    )
    assert started.lock is not None
    released = await harness.service.transition_item(principal(BEN), human_id, TransitionInput("release"))

    (created,) = harness.entries("item.created")
    start, release = harness.entries("item.transitioned")
    assert {k: created.payload["after"][k] for k in ("state", "type", "lock_claim", "version")} == {
        "state": "ready",
        "type": "task",
        "lock_claim": None,
        "version": 1,
    }
    assert (start.payload["after"]["state"], start.payload["after"]["lock_claim"]) == (
        "in_progress",
        str(started.lock.claim_id),
    )
    assert start.payload["after"]["version"] == started.item.version
    assert (release.payload["after"]["state"], release.payload["after"]["lock_claim"]) == ("ready", None)
    assert release.payload["after"]["version"] == released.item.version > started.item.version
    assert sorted(created.payload["after"]) == sorted(
        (
            "state",
            "type",
            "template",
            "bucket",
            "priority",
            "assignee_member",
            "assignee_team",
            "assignee_agent",
            "parent",
            "lock_claim",
            "version",
        )
    )


async def test_another_member_cannot_start_or_edit_a_locked_item_but_can_label_it(harness: Harness) -> None:
    human_id = await harness.new()
    await harness.service.transition_item(principal(BEN), human_id, TransitionInput("start", branch="feat/x"))
    with pytest.raises(Conflict) as raised:
        await harness.service.update_item(
            principal(ANA), human_id, ItemUpdate(priority="high"), based_on=2, reason=None
        )
    assert raised.value.slug is ProblemType.ITEM_LOCKED
    await harness.service.create_label(principal(ANA), name="billing", color=None)
    view = await harness.service.update_item(
        principal(ANA), human_id, ItemUpdate(labels=["billing"]), based_on=2, reason=None
    )
    assert view.label_names == ["billing"]


async def test_done_releases_the_lock_as_item_closed(harness: Harness) -> None:
    human_id = await harness.new()
    view = await harness.service.transition_item(principal(BEN), human_id, TransitionInput("start", branch="feat/x"))
    await harness.service.transition_item(principal(BEN), human_id, TransitionInput("done"))
    assert harness.locks.released == [(view.item.id, "item_closed")]
    assert harness.locks.locks == {}


async def test_delegating_releases_the_lock_and_puts_the_item_in_the_teammates_inbox(harness: Harness) -> None:
    human_id = await harness.new()
    await harness.service.transition_item(principal(BEN), human_id, TransitionInput("start", branch="feat/x"))
    view = await harness.service.delegate_item(
        principal(BEN), human_id, to=AssigneeSpec(member_id=ANA), reason=WHY, based_on=2
    )
    assert (view.item.assignee_member_id, view.item.state, view.lock) == (ANA, ItemState.READY, None)
    assert {"members": [ANA], "kind": "delegated_item", "ref": human_id, "group": None} in harness.inbox.notified


async def test_replacing_a_responsible_tells_each_person_involved_who_changed_it_and_why(harness: Harness) -> None:
    human_id = await harness.new(by=ANA, assignee_member_id=BEN)  # Ana, who created it, answers for it
    informed = RoleChange(informed_add=(AssigneeSpec(member_id=CARL),))
    await harness.service.assign_item(principal(ANA), human_id, informed, based_on=None)
    told = len(harness.inbox.summaries)
    change = RoleChange(responsible=AssigneeSpec(member_id=CARL_IN_PROJECT), reason=WHY)
    await harness.service.assign_item(principal(ANA), human_id, change, based_on=None)
    assert sorted(harness.inbox.summaries[told:]) == sorted(
        [
            ((CARL_IN_PROJECT,), "assignment", f"{human_id} assigned to you by Ana"),
            ((BEN,), "assignment", f"{human_id} is no longer yours, changed by Ana"),
            ((CARL,), "assignment", f"{human_id} has a new responsible, changed by Ana"),
        ]
    )
    # Ana's reason is her text: beside each summary with its author, never inside it (D258).
    assert sorted(harness.inbox.reasons) == sorted([((m,), WHY, ANA) for m in (CARL_IN_PROJECT, BEN, CARL)])


async def test_delegating_to_someone_who_cannot_see_the_project_is_refused() -> None:
    harness = Harness()
    await harness.setup(visibility="team")
    human_id = await harness.new()
    with pytest.raises(ValidationFailed):
        await harness.service.delegate_item(
            principal(ANA), human_id, to=AssigneeSpec(member_id=CARL), reason=WHY, based_on=1
        )


async def test_an_expired_lock_returns_the_item_to_ready_as_a_system_entry(harness: Harness) -> None:
    """AC-93: The lock lives while someone works on its branch (with the coordination test of its expiry)."""
    human_id = await harness.new()
    view = await harness.service.transition_item(principal(BEN), human_id, TransitionInput("start", branch="feat/x"))
    lock = harness.locks.locks.pop(view.item.id)
    expired_at = harness.clock.advance(hours=8, seconds=5)
    await harness.service.on_item_lock_expired(ItemLockExpired(ORG, view.item.id, lock.claim_id, BEN))
    assert (await harness.service.item(principal(BEN), human_id)).item.state is ItemState.READY
    expired = [e for e in harness.entries("item.transitioned") if e.payload["event"] == "lock_expired"]
    assert expired[0].attribution.trust is TrustLevel.SYSTEM
    assert (expired[0].payload["lock_holder"], expired[0].recorded_at) == (str(BEN), expired_at)


async def test_a_lock_that_moved_is_journaled_at_the_units_end_with_its_successor_and_the_same_version(
    harness: Harness,
) -> None:
    human_id = await harness.new()
    await harness.service.transition_item(principal(BEN), human_id, TransitionInput("start"))
    blocked = await harness.service.transition_item(principal(BEN), human_id, TransitionInput("block", reason=WHY))
    item, old = blocked.item, harness.locks.locks[blocked.item.id]
    successor = dataclasses.replace(old, claim_id=uuid.uuid4(), holder_member_id=CARL_IN_PROJECT)
    harness.locks.locks[item.id] = successor  # a handoff's acceptance moved the lock to Dana
    moved = ItemLockChanged(
        ORG,
        item.id,
        old.claim_id,
        "transferred",
        BEN,
        successor.claim_id,
        harness.project,
        principal(ANA).attribution(),
    )

    await harness.service.on_item_lock_changed(moved)
    waiting = harness.entries("item.lock_changed")
    await harness.lock_changes.commit()

    assert waiting == []  # nothing until the unit ends
    (entry,) = harness.entries("item.lock_changed")
    assert {k: entry.payload[k] for k in ("cause", "claim", "successor", "lock_holder")} == {
        "cause": "transferred",
        "claim": str(old.claim_id),
        "successor": str(successor.claim_id),
        "lock_holder": str(BEN),
    }
    after = entry.payload["after"]
    assert (after["lock_claim"], after["version"]) == (str(successor.claim_id), item.version)
    assert (await harness.service.item(principal(BEN), human_id)).item.version == item.version
    assert entry.attribution.member_id == ANA


async def test_the_lock_changes_of_a_unit_read_the_locks_of_its_items_once(harness: Harness) -> None:
    """A member's removal ends many locks in one unit: their entries read every item's lock in one call, however
    many items and changes there are, and each entry still carries the lock its item holds."""
    moved: list[ItemLockChanged] = []
    for _ in range(3):
        human_id = await harness.new()
        started = await harness.service.transition_item(principal(BEN), human_id, TransitionInput("start"))
        old = harness.locks.locks[started.item.id]
        successor = dataclasses.replace(old, claim_id=uuid.uuid4(), holder_member_id=CARL_IN_PROJECT)
        harness.locks.locks[started.item.id] = successor
        moved.append(
            ItemLockChanged(ORG, started.item.id, old.claim_id, "transferred", BEN, successor.claim_id, harness.project)
        )
    first = moved[0]
    renewed = dataclasses.replace(first, claim_id=uuid.uuid4(), cause="expired", successor_claim_id=None)
    reads: list[list[uuid.UUID]] = []
    read_locks = harness.locks.item_locks

    async def counted(
        org_id: uuid.UUID, item_ids: Sequence[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, Any]:
        reads.append(list(item_ids))
        return await read_locks(org_id, item_ids, moment=moment)

    harness.locks.item_locks = counted  # counts the reads it passes on
    for fact in [*moved, renewed]:
        await harness.service.on_item_lock_changed(fact)
    await harness.lock_changes.commit()

    assert reads == [[fact.item_id for fact in moved]]
    changes = harness.entries("item.lock_changed")
    assert len(changes) == 4
    assert {entry.payload["after"]["lock_claim"] for entry in changes} == {
        str(harness.locks.locks[fact.item_id].claim_id) for fact in moved
    }


async def test_an_item_the_unit_journaled_with_the_lock_it_holds_gets_no_lock_change(harness: Harness) -> None:
    human_id = await harness.new()
    started = await harness.service.transition_item(principal(BEN), human_id, TransitionInput("start"))
    lock = harness.locks.locks[started.item.id]
    released = ItemLockChanged(ORG, started.item.id, lock.claim_id, "released", BEN, None, harness.project)

    await harness.service.on_item_lock_changed(released)  # raised inside the release, before the item's own entry
    await harness.service.transition_item(principal(BEN), human_id, TransitionInput("release"))
    await harness.lock_changes.commit()

    assert harness.entries("item.lock_changed") == []
    assert harness.entries("item.transitioned")[-1].payload["after"]["lock_claim"] is None


# Dependencies and hierarchy ----------------------------------------------------------------------------------------


async def test_a_dependency_back_onto_its_blocker_is_refused_naming_both_items(harness: Harness) -> None:
    """AC-97: T-1 blocks T-2; Ana's T-2 blocks T-1 is refused as a cycle that names both items, and T-1 stays
    unblocked."""
    first, second = await harness.new("first"), await harness.new("second")
    await harness.service.add_dependency(principal(BEN), second, first)  # first blocks second

    with pytest.raises(Conflict) as raised:
        await harness.service.add_dependency(principal(ANA), first, second)  # second blocks first

    assert raised.value.slug is ProblemType.DEPENDENCY_CYCLE
    assert raised.value.extensions == {"blocker": second, "blocked": first}
    assert (await harness.service.item(principal(ANA), first)).blocked_by_open == []


async def test_a_dependency_that_closes_a_cycle_is_refused(harness: Harness) -> None:
    """A cycle through a third item is refused as well."""
    a, b, c = await harness.new("a"), await harness.new("b"), await harness.new("c")
    await harness.service.add_dependency(principal(BEN), b, a)  # a blocks b
    await harness.service.add_dependency(principal(BEN), c, b)  # b blocks c
    with pytest.raises(Conflict) as raised:
        await harness.service.add_dependency(principal(BEN), a, c)  # c blocks a: a cycle
    assert raised.value.slug is ProblemType.DEPENDENCY_CYCLE
    assert (await harness.service.item(principal(BEN), c)).blocked_by_open == [b]


async def test_an_item_cannot_move_under_its_own_child(harness: Harness) -> None:
    parent = await harness.new("parent")
    child = await harness.new("child", parent=parent)
    with pytest.raises(ValidationFailed):
        await harness.service.update_item(principal(BEN), parent, ItemUpdate(parent=child), based_on=1, reason=None)


async def test_a_parent_closes_only_when_the_reason_names_its_open_children(harness: Harness) -> None:
    parent = await harness.new("parent")
    child = await harness.new("child", parent=parent)
    await harness.service.transition_item(principal(BEN), parent, TransitionInput("start", branch="feat/p"))
    with pytest.raises(Conflict) as raised:
        await harness.service.transition_item(principal(BEN), parent, TransitionInput("done", reason=WHY))
    assert raised.value.slug is ProblemType.CHILDREN_OPEN
    view = await harness.service.transition_item(
        principal(BEN), parent, TransitionInput("done", reason=f"{child} moves on")
    )
    assert view.item.state is ItemState.DONE


async def test_a_parent_with_an_open_child_is_refused_done_without_a_reason_naming_the_child(harness: Harness) -> None:
    """AC-98: F-1 has the open child T-8; marking F-1 done without a reason is refused, naming T-8 in the problem's
    children as the contract words it, and F-1 is not done."""
    parent = await harness.new("parent")
    child = await harness.new("child", parent=parent)
    await harness.service.transition_item(principal(BEN), parent, TransitionInput("start", branch="feat/p"))

    with pytest.raises(Conflict) as raised:
        await harness.service.transition_item(principal(BEN), parent, TransitionInput("done"))

    assert (raised.value.slug, raised.value.extensions) == (ProblemType.CHILDREN_OPEN, {"children": [child]})
    assert (await harness.service.item(principal(BEN), parent)).item.state is not ItemState.DONE


async def test_moving_a_subtree_shifts_the_depth_of_its_descendants(harness: Harness) -> None:
    top = await harness.new("top")
    middle = await harness.new("middle")
    leaf = await harness.new("leaf", parent=middle)
    await harness.service.update_item(principal(BEN), middle, ItemUpdate(parent=top), based_on=1, reason=None)
    assert (await harness.service.item(principal(BEN), leaf)).item.depth == 2


async def test_a_sixth_level_is_refused(harness: Harness) -> None:
    current = await harness.new("level 0")
    for level in range(1, 5):
        current = await harness.new(f"level {level}", parent=current)
    with pytest.raises(ValidationFailed):
        await harness.new("level 5", parent=current)


# Comments, mentions, watchers --------------------------------------------------------------------------------------


async def test_a_comment_mentions_a_member_and_notifies_the_watchers(harness: Harness) -> None:
    human_id = await harness.new()
    await harness.service.watch(principal(CARL), human_id, watching=True)
    view = await harness.service.add_comment(principal(ANA), human_id, "@ben the totals look off")
    assert view.comment.mentions == (BEN,)
    (added,) = harness.entries("comment.added")
    assert added.payload["mentions"] == [str(BEN)]
    assert {"members": [CARL], "kind": "notice", "ref": human_id, "group": None} in harness.inbox.notified


async def test_a_deleted_comment_leaves_the_search_index(harness: Harness) -> None:
    human_id = await harness.new()
    view = await harness.service.add_comment(principal(BEN), human_id, "rounding glitch in totals")
    assert (
        await harness.service.search(principal(ANA), "glitch", kinds=None, project_id=None, limit=None, cursor=None)
    ).items
    await harness.service.delete_comment(principal(BEN), view.comment.id)
    hits = await harness.service.search(principal(ANA), "glitch", kinds=None, project_id=None, limit=None, cursor=None)
    assert hits.items == []


async def test_only_the_author_or_a_maintainer_deletes_a_comment(harness: Harness) -> None:
    human_id = await harness.new()
    view = await harness.service.add_comment(principal(BEN), human_id, "first")
    with pytest.raises(Forbidden):
        await harness.service.delete_comment(principal(CARL), view.comment.id)
    await harness.service.delete_comment(principal(ANA), view.comment.id)


async def test_a_team_assignment_reaches_every_team_member_with_one_group(harness: Harness) -> None:
    human_id = await harness.new(assignee_team_id=TEAM, by=ANA)
    team_notice = next(n for n in harness.inbox.notified if n["kind"] == "team_assignment")
    assert team_notice["members"] == sorted([BEN, CARL_IN_PROJECT])
    assert str(team_notice["group"]).endswith(f":team:{TEAM}")
    assert team_notice["ref"] == human_id


NOBODY = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000f0f0")  # no member, team or agent of the organization

UNKNOWN_ASSIGNEES = pytest.mark.parametrize(
    ("field", "pointer", "message"),
    [
        ("assignee_member_id", "/assignee_member", "unknown member"),
        ("assignee_team_id", "/assignee_team", "unknown team"),
        ("assignee_agent_id", "/assignee_agent", "unknown agent"),
    ],
)


@UNKNOWN_ASSIGNEES
async def test_an_unknown_assignee_of_a_new_item_is_refused_at_the_field_that_names_it(
    harness: Harness, field: str, pointer: str, message: str
) -> None:
    assignee: dict[str, Any] = {field: NOBODY}
    with pytest.raises(ValidationFailed) as refused:
        await harness.new(by=ANA, **assignee)
    assert refused.value.extensions["errors"] == [{"pointer": pointer, "message": message}]


@UNKNOWN_ASSIGNEES
async def test_an_unknown_assignee_of_an_item_update_is_refused_at_the_field_that_names_it(
    harness: Harness, field: str, pointer: str, message: str
) -> None:
    human_id = await harness.new(by=ANA)
    assignee: dict[str, Any] = {field: NOBODY}
    with pytest.raises(ValidationFailed) as refused:
        await harness.service.update_item(principal(ANA), human_id, ItemUpdate(**assignee), based_on=1, reason=None)
    assert refused.value.extensions["errors"] == [{"pointer": pointer, "message": message}]


@pytest.mark.parametrize(
    ("holder", "pointer", "message"),
    [
        (AssigneeSpec(member_id=NOBODY), "/member", "unknown member"),
        (AssigneeSpec(team_id=NOBODY), "/team", "unknown team"),
        (AssigneeSpec(agent_id=NOBODY), "/agent", "unknown agent"),
    ],
)
async def test_an_unknown_responsible_of_an_assignment_change_is_refused_at_the_holders_field(
    harness: Harness, holder: AssigneeSpec, pointer: str, message: str
) -> None:
    human_id = await harness.new(by=ANA)
    with pytest.raises(ValidationFailed) as refused:
        await harness.service.assign_item(principal(ANA), human_id, RoleChange(responsible=holder), based_on=None)
    assert refused.value.extensions["errors"] == [{"pointer": pointer, "message": message}]


# Changelog ---------------------------------------------------------------------------------------------------------


async def test_the_changelog_lists_each_change_newest_first_with_its_reason(harness: Harness) -> None:
    human_id = await harness.new()
    await harness.service.update_item(
        principal(BEN), human_id, ItemUpdate(title="Export invoices as CSV"), based_on=1, reason=WHY
    )
    page = await harness.service.changelog(principal(CARL), human_id, limit=None, cursor=None)
    assert [line.type for line in page.items] == ["item.changed", "item.created"]
    assert (page.items[0].reason, page.items[0].version) == (WHY, 2)


# Reconcile and merges ----------------------------------------------------------------------------------------------


async def test_a_reported_merge_closes_the_open_items_of_its_branch(harness: Harness) -> None:
    """AC-96 (in part: the changelogs): A merge closes the branch's items."""
    first, second, other = await harness.new("a"), await harness.new("b"), await harness.new("c")
    for human_id, branch in ((first, "feat/x"), (second, "feat/x"), (other, "feat/y")):
        await harness.service.transition_item(principal(BEN), human_id, TransitionInput("start", branch=branch))
    result = await harness.service.report_merge(
        principal(BEN),
        project_id=harness.project,
        branch="feat/x",
        into="main",
        merge_commit="a" * 40,
        pull_request="https://github.com/acme/payments/pull/7",
        reason=None,
    )
    assert sorted(result.items_closed) == sorted([first, second])
    assert result.results == [uuid.UUID(int=1)]
    assert (await harness.service.item(principal(BEN), other)).item.state is ItemState.IN_PROGRESS
    (merged,) = harness.entries("merge.reported")
    assert merged.payload["merge_commit"] == "a" * 40


async def test_reconcile_lists_and_fixes_items_in_progress_without_a_lock(harness: Harness) -> None:
    """AC-95 (in part: the merged-branch item): Reconcile lists and repairs stale items."""
    human_id = await harness.new("Export invoices")
    duplicate = await harness.new("export  INVOICES")
    view = await harness.service.transition_item(principal(BEN), human_id, TransitionInput("start", branch="feat/x"))
    harness.locks.locks.pop(view.item.id)
    report = await harness.service.reconcile_report(principal(CARL), harness.project)
    assert report.in_progress_without_lock == [human_id]
    assert report.duplicates == [sorted([human_id, duplicate])]
    fixed = await harness.service.apply_reconcile(
        principal(BEN), harness.project, fix_locks=True, close_merged=False, reason=WHY
    )
    assert fixed.in_progress_without_lock == []
    assert [e.payload["fix"] for e in harness.entries("item.reconciled")] == ["lock_missing"]


async def test_reconcile_closes_items_linked_to_an_already_merged_branch(harness: Harness) -> None:
    await harness.service.report_merge(
        principal(BEN),
        project_id=harness.project,
        branch="feat/old",
        into="main",
        merge_commit="b" * 40,
        pull_request=None,
        reason=None,
    )
    late = await harness.new("late")
    await harness.service.transition_item(principal(BEN), late, TransitionInput("start", branch="feat/old"))
    report = await harness.service.reconcile_report(principal(BEN), harness.project)
    assert [(entry.human_id, entry.merge_commit) for entry in report.open_on_merged_branch] == [(late, "b" * 40)]
    await harness.service.apply_reconcile(
        principal(BEN), harness.project, fix_locks=False, close_merged=True, reason=WHY
    )
    assert (await harness.service.item(principal(BEN), late)).item.state is ItemState.DONE


async def test_reconcile_lists_four_stale_items_and_applying_it_fixes_the_lockless_and_the_merged_one_only(
    harness: Harness,
) -> None:
    """AC-95: Reconcile lists and repairs stale items."""
    merge_commit = "d" * 40
    await harness.service.report_merge(
        principal(BEN),
        project_id=harness.project,
        branch="fix/refund-rounding",
        into="main",
        merge_commit=merge_commit,
        pull_request=None,
        reason=None,
    )
    t4, t5 = await harness.new("Refund ledger export"), await harness.new("Round refunds half up")
    t6, t7 = await harness.new("Survey card issuers"), await harness.new("survey  CARD issuers")
    lockless = await harness.service.transition_item(principal(BEN), t4, TransitionInput("start", branch="feat/ledger"))
    harness.locks.locks.pop(lockless.item.id)
    merged = await harness.service.transition_item(
        principal(BEN), t5, TransitionInput("start", branch="fix/refund-rounding")
    )

    listed = await harness.service.reconcile_report(principal(CARL), harness.project)
    applied = await harness.service.apply_reconcile(
        principal(BEN), harness.project, fix_locks=True, close_merged=True, reason=WHY
    )

    assert (
        listed.in_progress_without_lock,
        [(entry.human_id, entry.merge_commit) for entry in listed.open_on_merged_branch],
        listed.duplicates,
    ) == ([t4], [(t5, merge_commit)], [sorted([t6, t7])])
    states = [(await harness.service.item(principal(BEN), ref)).item.state for ref in (t4, t5, t6, t7)]
    assert states == [ItemState.READY, ItemState.DONE, ItemState.READY, ItemState.READY]
    assert [
        (e.subject_id, e.payload["fix"], e.payload.get("merge_commit")) for e in harness.entries("item.reconciled")
    ] == [
        (str(lockless.item.id), "lock_missing", None),
        (str(merged.item.id), "branch_merged", merge_commit),
    ]
    closed = [e.payload for e in harness.entries("item.transitioned") if e.subject_id == str(merged.item.id)][-1]
    assert (closed["event"], closed.get("merge_commit")) == ("merged", merge_commit)  # the changelog's evidence
    assert (applied.in_progress_without_lock, applied.open_on_merged_branch, applied.duplicates) == (
        [],
        [],
        [sorted([t6, t7])],
    )


# Search ------------------------------------------------------------------------------------------------------------


async def test_search_never_returns_a_document_of_an_invisible_project() -> None:
    """AC-100: Search shows only what the reader may see."""
    harness = Harness()
    await harness.setup(visibility="team")
    await harness.new("Refund ledger export")
    assert (
        await harness.service.search(principal(BEN), "refund", kinds=None, project_id=None, limit=None, cursor=None)
    ).items
    hits = await harness.service.search(principal(CARL), "refund", kinds=None, project_id=None, limit=None, cursor=None)
    assert hits.items == []


async def test_search_pages_through_its_window(harness: Harness) -> None:
    for n in range(3):
        await harness.new(f"Invoice export {n}")
    first = await harness.service.search(
        principal(BEN), "invoice", kinds=["item"], project_id=None, limit=2, cursor=None
    )
    assert len(first.items) == 2
    assert first.next_cursor is not None
    second = await harness.service.search(
        principal(BEN), "invoice", kinds=["item"], project_id=None, limit=2, cursor=first.next_cursor
    )
    assert len(second.items) == 1
    assert second.next_cursor is None


async def test_an_item_closed_at_creation_is_refused_outside_an_import(harness: Harness) -> None:
    with pytest.raises(ValidationFailed):
        await harness.new(state="done")


async def test_taking_a_team_assignment_assigns_the_item_to_the_taker(harness: Harness) -> None:
    human_id = await harness.new(assignee_team_id=TEAM, by=ANA)
    await harness.service.on_team_assignment_taken(
        TeamAssignmentTaken(ORG, "item", human_id, BEN, principal(BEN).attribution(), principal=principal(BEN))
    )
    item = (await harness.service.item(principal(ANA), human_id)).item
    assert (item.assignee_member_id, item.assignee_team_id) == (BEN, None)
    assigned = harness.entries("item.assigned")[-1]
    assert (assigned.attribution.member_id, assigned.payload["to_member"], assigned.payload["via"]) == (
        BEN,
        str(BEN),
        "team_take",
    )
    outsider = await harness.new(assignee_team_id=TEAM, by=ANA)
    with pytest.raises(ValidationFailed):
        await harness.service.on_team_assignment_taken(
            TeamAssignmentTaken(ORG, "item", outsider, BEN, principal(BEN).attribution())
        )


async def test_other_contexts_find_items_by_their_human_ids(harness: Harness) -> None:
    first = await harness.new("Export invoices")
    second = await harness.new("Refund API")
    directory = ItemDirectory(harness.items, MemoryPlans())
    found = await directory.items_by_human_id(ORG, [first, second, "T-zzzzzzzzzzzz"])
    assert {human_id: summary.title for human_id, summary in found.items()} == {
        first: "Export invoices",
        second: "Refund API",
    }
    assert found[first].project_id == harness.project


async def test_other_contexts_read_the_template_version_each_item_follows(harness: Harness) -> None:
    """A run serving an item meets the requirements of the item's template beside its playbook (ADR 0034)."""
    human_id = await harness.new("Export invoices")
    item = (await harness.service.item(principal(BEN), human_id)).item
    directory = ItemDirectory(harness.items, MemoryPlans())
    found = await directory.template_refs(ORG, [item.id, uuid.uuid4()])
    assert found == {item.id: "baton:item-type/task@1"}


async def test_other_contexts_read_the_plan_each_item_is_in(harness: Harness) -> None:
    """A run of an item belongs to the item's plan (R28.11): the directory names the plan of an item in one, and
    none for an item in no plan."""
    planned, loose = await harness.new("EU fee study"), await harness.new("Refund API")
    plan_id = uuid.uuid4()
    harness.items.stored(planned).plan_id = plan_id
    ids = [harness.items.stored(planned).id, harness.items.stored(loose).id]
    found = await ItemDirectory(harness.items, MemoryPlans()).item_summaries(ORG, ids)
    assert [found[item_id].plan_id for item_id in ids] == [plan_id, None]


async def test_an_items_spent_time_is_what_the_ledger_lets_the_reader_see(harness: Harness) -> None:
    human_id = await harness.new()
    item = (await harness.service.item(principal(BEN), human_id)).item
    minutes: dict[tuple[uuid.UUID, uuid.UUID | None], int | None] = {(item.id, BEN): 40, (item.id, ANA): None}
    harness.spent.minutes = minutes
    assert (await harness.service.item(principal(BEN), human_id)).spent_minutes == 40
    assert (await harness.service.item(principal(ANA), human_id)).spent_minutes is None


async def test_an_accepted_handoff_gives_its_items_to_the_receiver_unless_reassigned_meanwhile(
    harness: Harness,
) -> None:
    """AC-27: A handoff to an offline member waits for them (the carried item becomes the receiver's)."""
    carried = await harness.new("Export invoices", by=BEN, assignee_member_id=BEN)
    moved_on = await harness.new("Refund API", by=BEN, assignee_member_id=CARL_IN_PROJECT)
    unassigned = await harness.new("Docs", by=BEN)
    items = {
        human_id: (await harness.service.item(principal(BEN), human_id)).item
        for human_id in (carried, moved_on, unassigned)
    }
    await harness.service.on_handoff_accepted(
        HandoffAccepted(
            org_id=ORG,
            handoff_id=uuid.UUID(int=5),
            project_id=harness.project,
            from_member_id=BEN,
            to_member_id=ANA,
            session_id=None,
            item_ids=tuple(item.id for item in items.values()),
            run_ids=(),
            attribution=principal(ANA).attribution(),
            principal=principal(ANA),
        )
    )
    after = {human_id: (await harness.service.item(principal(ANA), human_id)).item for human_id in items}
    assert {h: i.assignee_member_id for h, i in after.items()} == {
        carried: ANA,
        moved_on: CARL_IN_PROJECT,
        unassigned: ANA,
    }
    assigned = [entry for entry in harness.entries("item.assigned") if entry.attribution.member_id == ANA]
    assert [entry.payload["to_member"] for entry in assigned] == [str(ANA), str(ANA)]


async def test_an_agent_creates_work_for_itself_or_its_person_as_a_take(harness: Harness) -> None:
    harness.directory.agent(ANAS_AGENT, ANA)
    session = dataclasses.replace(principal(ANA), agent_id=ANAS_AGENT, token_kind=SESSION_TOKEN)
    mcp_device = dataclasses.replace(principal(ANA), trust=TrustLevel.MCP_DEVICE)
    for_itself = await harness.service.create_item(
        session,
        NewItem(type="research", title="Vendor landscape", project_id=harness.project, assignee_agent_id=ANAS_AGENT),
    )
    for_person = await harness.service.create_item(
        mcp_device, NewItem(type="research", title="Market size", project_id=harness.project, assignee_member_id=ANA)
    )
    assert (for_itself.item.assignee_agent_id, for_itself.item.assignee_member_id) == (ANAS_AGENT, ANA)
    assert (for_person.item.assignee_agent_id, for_person.item.assignee_member_id) == (None, ANA)
    with pytest.raises(PersonRequired):
        await harness.service.create_item(
            session, NewItem(type="research", title="Pricing", project_id=harness.project, assignee_member_id=BEN)
        )


async def test_starting_unassigned_work_takes_it_for_the_starters_person_and_an_agent_starts_only_its_own(
    harness: Harness,
) -> None:
    harness.directory.agent(ANAS_AGENT, ANA)
    session = dataclasses.replace(principal(ANA), agent_id=ANAS_AGENT, token_kind=SESSION_TOKEN)
    mcp_device = dataclasses.replace(principal(BEN), trust=TrustLevel.MCP_DEVICE)
    by_session = await harness.new("Vendor landscape", by=ANA)
    by_device = await harness.new("Market size", by=BEN)
    bens = await harness.new("Pricing", by=BEN, assignee_member_id=BEN)
    start = TransitionInput(event="start")
    await harness.service.transition_item(session, by_session, start)
    await harness.service.transition_item(mcp_device, by_device, start)
    started = {h: harness.items.stored(h) for h in (by_session, by_device)}
    assert [(i.assignee_member_id, i.assignee_agent_id, i.state) for i in started.values()] == [
        (ANA, None, ItemState.IN_PROGRESS),
        (BEN, None, ItemState.IN_PROGRESS),
    ]
    taken = [e for e in harness.entries("item.assigned") if e.payload["via"] == "take"]
    assert [e.payload["to_member"] for e in taken] == [str(ANA), str(BEN)]
    with pytest.raises(PersonRequired):
        await harness.service.transition_item(session, bens, start)
    assert harness.items.stored(bens).state is not ItemState.IN_PROGRESS


async def test_creating_work_that_answers_to_someone_else_takes_the_reason(harness: Harness) -> None:
    view = await harness.service.create_item(
        principal(ANA),
        NewItem(type="task", title="Deck", project_id=harness.project, accountable_member_id=BEN, reason=WHY),
    )
    assert view.item.accountable_member_id == BEN


def _handed(harness: Harness, items: list[str], *, to: uuid.UUID, by: Principal | None = None) -> HandoffAccepted:
    found = [harness.items.stored(human_id) for human_id in items]
    return HandoffAccepted(
        org_id=ORG,
        handoff_id=uuid.UUID(int=6),
        project_id=harness.project,
        from_member_id=BEN,
        to_member_id=to,
        session_id=None,
        item_ids=tuple(item.id for item in found),
        run_ids=(),
        attribution=(by or principal(to)).attribution(),
        principal=by or principal(to),
    )


async def test_an_accepted_handoff_that_names_no_caller_is_refused_unless_baton_handed_it_over(
    harness: Harness,
) -> None:
    """Only baton's own handover of a removed member's work names no caller, and it acts as the receiving person, the
    most trust a handoff gives: a fact with no caller and no ``by_baton`` is a mistake, refused where it is made, so
    no item moves."""
    human_id = await harness.new("Export invoices", by=BEN, assignee_member_id=BEN)
    handed = _handed(harness, [human_id], to=ANA)

    with pytest.raises(ValueError, match="names the call that accepted it"):
        dataclasses.replace(handed, principal=None)
    assert harness.items.stored(human_id).assignee_member_id == BEN

    await harness.service.on_handoff_accepted(dataclasses.replace(handed, principal=None, by_baton=True))
    assert harness.items.stored(human_id).assignee_member_id == ANA


async def test_a_handoff_assigns_through_the_rule_and_carries_the_senders_lock(harness: Harness) -> None:
    human_id = await harness.new("Export invoices", by=BEN, assignee_member_id=BEN)
    item = harness.items.stored(human_id)
    harness.locks.locks[item.id] = Lock(uuid.uuid4(), item.id, BEN, None, harness.clock.current, 3600)
    await harness.service.on_handoff_accepted(_handed(harness, [human_id], to=ANA))
    after = (await harness.service.item(principal(ANA), human_id)).item
    assert (after.assignee_member_id, after.state) == (ANA, item.state)
    (entry,) = [e for e in harness.entries("item.assigned") if e.payload["to_member"] == str(ANA)]
    assert (entry.payload["via"], entry.payload["from_member"]) == ("handoff", str(BEN))
    assert entry.payload["handoff"] == str(uuid.UUID(int=6))  # the handoff it came from (ADR 0048)
    assert harness.locks.released == []  # the handoff carries the lock to its receiver


async def test_a_handoff_to_someone_who_may_not_work_in_the_project_is_refused(harness: Harness) -> None:
    human_id = await harness.new("Export invoices", by=BEN, assignee_member_id=BEN)
    with pytest.raises(ValidationFailed) as refused:
        await harness.service.on_handoff_accepted(_handed(harness, [human_id], to=CARL))
    assert refused.value.extensions["errors"] == [{"pointer": "/responsible", "message": "may not work here"}]
    assert harness.items.stored(human_id).assignee_member_id == BEN


async def test_an_agent_accepting_a_handoff_for_its_person_gives_the_work_to_the_person(harness: Harness) -> None:
    human_id = await harness.new("Export invoices", by=BEN, assignee_member_id=BEN)
    harness.directory.agent(ANAS_AGENT, ANA)
    agent = dataclasses.replace(principal(ANA), agent_id=ANAS_AGENT, token_kind=SESSION_TOKEN)
    await harness.service.on_handoff_accepted(_handed(harness, [human_id], to=ANA, by=agent))
    after = harness.items.stored(human_id)
    assert (after.assignee_member_id, after.assignee_agent_id) == (ANA, None)
    (entry,) = [e for e in harness.entries("item.assigned") if e.payload["to_member"] == str(ANA)]
    assert (entry.attribution.member_id, entry.attribution.agent_id) == (ANA, ANAS_AGENT)
    assert entry.payload["via"] == "handoff"
