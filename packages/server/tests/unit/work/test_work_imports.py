"""The devkit importer's work entry points (ADR 0015, R32.4, M617): items and plans created with their human ids or
moved to a newer devkit version in place, devkit's changelog as native entries with original_time and
original_member, trust imported from the importing principal, and no lock taken."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from typing import Any

import pytest

from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import Entry
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.portfolio.application.services import ProjectRegistration
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden, ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal, Scope
from baton_server.work.application.plans import ImportedPlan, PlanDeps, PlanService
from baton_server.work.domain.imports import ImportedChange, edited_fields, history_events, link_of, op_of
from baton_server.work.domain.items import ItemState, LinkKind
from baton_server.work.domain.plans import PlanState
from packages.server.tests.unit.work.fakes import MemoryPlans, RecordingPlanApprovals
from packages.server.tests.unit.work.test_work_services import (
    ANA,
    BEN,
    CARL,
    CARL_IN_PROJECT,
    ORG,
    OTHER_TEAM,
    Harness,
    principal,
)

ITEM = "T-ihu5cyodam7"  # an 11-character id as devkit writes it
AT = dt.datetime(2026, 11, 19, 8, 0, tzinfo=dt.UTC)


def importer() -> Principal:
    return dataclasses.replace(principal(ANA), trust=TrustLevel.IMPORTED)


def admin_token() -> Principal:
    """An admin's admin token with its import scope (D255): it holds no work scope."""
    return dataclasses.replace(importer(), scopes=frozenset({Scope.ADMIN, Scope.READ, Scope.IMPORT}))


def change(version: int, text: str, why: str | None = None, member: uuid.UUID | None = BEN) -> ImportedChange:
    return ImportedChange(version, AT + dt.timedelta(hours=version), member, text, why)


def authors(harness: Harness, entry: Entry) -> list[tuple[str, uuid.UUID | None]]:
    """Each text of an entry, by field, with the member stored as its author."""
    return [(field, harness.memory.texts[text_id].author_member_id) for field, text_id, _ in entry.text_refs]


HISTORY = (
    change(1, "create: task “Refund endpoint” in next"),
    change(2, "edit: title", "name the API"),
    change(3, "claim: branch feat/refunds", "picking it up"),
)


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    return built


async def imported(harness: Harness, version: int = 3, **changes: Any) -> uuid.UUID:
    values: dict[str, Any] = {
        "human_id": ITEM,
        "type": "task",
        "title": "Refund endpoint",
        "state": "in_progress",
        "bucket": "next",
        "priority": "high",
        "body": "Refunds go through the payment provider.",
        "version": version,
        "project_id": harness.project,
        "links": ["https://github.com/acme/payments/pull/12", "feat/refunds"],
        "created_at": AT,
        "original_member": BEN,
        "history": HISTORY[:version],
    }
    values.update(changes)
    return await harness.service.import_item(importer(), **values)


# -- the history's ops ------------------------------------------------------------------------------------------------


def test_devkit_ops_read_from_the_change_text() -> None:
    assert [op_of(text) for text in ("edit: title, priority", "claim", "lock of ana@m (codex) expired", "Done")] == [
        "edit",
        "claim",
        "lock",
        "done",
    ]
    assert edited_fields("edit: title, due date, Priority") == ["due_date", "priority", "title"]


def test_devkit_links_become_typed_item_links() -> None:
    kinds = [
        link_of(text, "/links/0").kind
        for text in ("https://github.com/a/b/pull/3", "https://example.org/x", "P-ihu5cyodam7", "R4.2", "feat/x")
    ]
    assert kinds == [LinkKind.PULL_REQUEST, LinkKind.URL, LinkKind.PLAN, LinkKind.REQUIREMENT, LinkKind.BRANCH]


def test_state_changes_follow_from_state_to_state_and_other_changes_name_their_fields() -> None:
    item_id = uuid.uuid4()
    changes = [change(2, "claim"), change(3, "edit: title"), change(4, "done"), change(5, "renamed the doc")]
    events = history_events(item_id, ItemState.READY, changes, after_version=1, author_texts=[None] * 4)
    assert [(e.type, e.payload.get("event"), e.payload.get("from"), e.payload.get("to")) for e in events] == [
        ("item.transitioned", "start", "ready", "in_progress"),
        ("item.changed", None, None, None),
        ("item.transitioned", "done", "in_progress", "done"),
        ("item.changed", None, None, None),
    ]
    assert [e.payload.get("changed") for e in events if e.type == "item.changed"] == [["title"], []]
    assert events[0].payload["original_member"] == str(BEN)
    assert events[0].payload["original_time"] == "2026-11-19T10:00:00.000000Z"


def test_only_changes_newer_than_the_stored_version_become_entries() -> None:
    changes = [change(2, "claim"), change(3, "done")]
    events = history_events(uuid.uuid4(), ItemState.IN_PROGRESS, changes, after_version=2, author_texts=[None, None])
    assert [e.payload["version"] for e in events] == [3]
    assert events[0].payload["from"] == "in_progress"


# -- items -----------------------------------------------------------------------------------------------------------


async def test_an_item_is_created_with_its_human_id_and_its_history_as_native_entries(harness: Harness) -> None:
    item_id = await imported(harness)
    item = await harness.items.get_by_human_id(harness.project, ITEM) or await harness.items.get(
        harness.project, item_id
    )
    assert item is not None
    assert (item.human_id, item.imported, item.state, item.version) == (ITEM, True, ItemState.IN_PROGRESS, 3)
    assert [link.kind for link in item.links] == [LinkKind.PULL_REQUEST, LinkKind.BRANCH]
    assert item.description["context"].text == "Refunds go through the payment provider."
    [created] = harness.entries("item.created")
    assert (created.payload["human_id"], created.payload["original_member"], created.attribution.trust) == (
        ITEM,
        str(BEN),
        TrustLevel.IMPORTED,
    )
    assert created.payload["original_time"] == "2026-11-19T08:00:00.000000Z"
    [renamed] = harness.entries("item.changed")
    [claimed] = harness.entries("item.transitioned")
    assert (renamed.payload["version"], renamed.payload["changed"]) == (2, ["title"])
    assert (claimed.payload["version"], claimed.payload["event"], claimed.payload["to"]) == (3, "start", "in_progress")
    assert [name for name, _, _ in claimed.text_refs] == ["reason"]


async def test_importing_the_same_version_again_changes_nothing(harness: Harness) -> None:
    first = await imported(harness)
    entries = sum(len(chain) for chain in harness.memory.entries_by_chain.values())
    assert await imported(harness) == first
    assert sum(len(chain) for chain in harness.memory.entries_by_chain.values()) == entries


async def test_a_newer_version_updates_in_place_with_only_the_newer_history(harness: Harness) -> None:
    item_id = await imported(harness, version=2, state="ready")
    later = (*HISTORY, change(4, "done", "shipped"))
    assert await imported(harness, version=4, state="done", history=later, title="Refund API") == item_id
    item = await harness.items.get(harness.project, item_id)
    assert item is not None
    assert (item.title, item.state, item.version, item.closed_at is not None) == ("Refund API", ItemState.DONE, 4, True)
    assert [e.payload["version"] for e in harness.entries("item.transitioned")] == [3, 4]
    assert [e.payload["version"] for e in harness.entries("item.changed")] == [2]


async def test_a_newer_version_without_history_records_what_changed(harness: Harness) -> None:
    await imported(harness, version=1, history=())
    await imported(harness, version=2, history=(), priority="low", updated_at=AT)
    [changed] = harness.entries("item.changed")
    assert (changed.payload["version"], changed.payload["changed"]) == (2, ["priority"])


async def test_an_import_needs_the_import_scope(harness: Harness) -> None:
    without = dataclasses.replace(importer(), scopes=frozenset({Scope.READ, Scope.WORK}))
    with pytest.raises(Forbidden) as raised:
        await harness.service.import_item(
            without, human_id=ITEM, type="task", title="X", state="ready", bucket="next", priority="normal",
            body="", version=1, project_id=harness.project,
        )  # fmt: skip
    assert raised.value.slug is ProblemType.INSUFFICIENT_SCOPE


async def test_a_human_id_of_a_plan_is_not_an_item(harness: Harness) -> None:
    with pytest.raises(ValidationFailed) as raised:
        await imported(harness, human_id="P-ihu5cyodam7")
    assert raised.value.extensions["errors"][0]["pointer"] == "/human_id"


async def test_an_imported_items_texts_name_who_wrote_them_never_the_importer(harness: Harness) -> None:
    history = (change(1, "create: task", member=BEN), change(2, "edit: title", "name the API", member=CARL_IN_PROJECT))
    item_id = await imported(harness, version=1, history=history[:1])
    await imported(harness, version=2, history=history, body="Refunds go through the provider's API.")
    item = await harness.items.get(harness.project, item_id)
    assert item is not None
    assert (item.created_by_member_id, item.description["context"].author_member_id) == (BEN, BEN)
    [created] = harness.entries("item.created")
    [renamed] = harness.entries("item.changed")
    assert authors(harness, created) == [("context", BEN)]
    assert authors(harness, renamed) == [("reason", CARL_IN_PROJECT)]
    assert (renamed.attribution.member_id, renamed.attribution.trust) == (ANA, TrustLevel.IMPORTED)


async def test_an_imported_item_devkit_names_nobody_for_is_created_and_written_by_nobody(harness: Harness) -> None:
    history = (change(1, "create: task", member=None), change(2, "edit: title", "name the API", member=None))
    item_id = await imported(harness, version=2, history=history, original_member=None)
    item = await harness.items.get(harness.project, item_id)
    assert item is not None
    assert (item.created_by_member_id, item.description["context"].author_member_id) == (None, None)
    [renamed] = harness.entries("item.changed")
    assert authors(harness, renamed) == [("reason", None)]
    assert renamed.attribution.member_id == ANA


async def test_an_initiatives_item_imports_on_the_admin_tokens_import_scope(harness: Harness) -> None:
    view = await harness.portfolio.create_initiative(
        principal(ANA), slug="checkout-revamp", name="Checkout revamp", project_ids=[harness.project]
    )
    item_id = await harness.service.import_item(
        admin_token(), human_id="F-iabc00cccccc", type="task", title="One checkout", state="ready", bucket="next",
        priority="normal", body="", version=1, initiative_id=view.initiative.id,
    )  # fmt: skip
    item = await harness.items.get_by_human_id(ORG, "F-iabc00cccccc")
    assert item is not None
    assert (item.id, item.initiative_id) == (item_id, view.initiative.id)


# -- plans -----------------------------------------------------------------------------------------------------------


@pytest.fixture
def plans(harness: Harness) -> tuple[PlanService, MemoryPlans, RecordingPlanApprovals]:
    store, approvals = MemoryPlans(), RecordingPlanApprovals()
    service = PlanService(
        PlanDeps(
            plans=store,
            search=harness.search,
            portfolio=PortfolioApi(harness.portfolio),
            directory=harness.directory,
            journal=harness.journal,
            clock=harness.clock,
            approvals=approvals,
        )
    )
    return service, store, approvals


async def imported_plan(
    service: PlanService, harness: Harness, version: int, *, who: Principal | None = None, **changes: Any
) -> ImportedPlan:
    values: dict[str, Any] = {
        "human_id": "P-ihu5cyodam8",
        "path": "plans/acme/payments/refunds.md",
        "title": "Refunds",
        "kind": "plan",
        "status": "draft",
        "version": version,
        "body": f"# Refunds\n\nVersion {version}.\n",
        "project_id": harness.project,
        "created_at": AT,
        "original_member": BEN,
        "history": (),
    }
    values.update(changes)
    return await service.import_plan(who or importer(), **values)


async def import_plan(
    service: PlanService, harness: Harness, version: int, *, who: Principal | None = None, **changes: Any
) -> uuid.UUID:
    return (await imported_plan(service, harness, version, who=who, **changes)).plan_id


async def test_a_plan_imports_version_by_version_and_its_approval(
    harness: Harness, plans: tuple[PlanService, MemoryPlans, RecordingPlanApprovals]
) -> None:
    service, store, approvals = plans
    plan_id = await import_plan(service, harness, 1)
    assert await import_plan(service, harness, 2, status="approved", approved_by=CARL_IN_PROJECT) == plan_id
    plan = await store.get(harness.project, plan_id)
    assert plan is not None
    assert (plan.human_id, plan.imported, plan.state, plan.approved_version, plan.approved_by_member_id) == (
        "P-ihu5cyodam8",
        True,
        PlanState.APPROVED,
        2,
        CARL_IN_PROJECT,
    )
    assert approvals.calls == [(plan_id, "P-ihu5cyodam8", 2, harness.project)]
    [created] = harness.entries("plan.created")
    [revised] = harness.entries("plan.revised")
    [approved] = harness.entries("plan.approved")
    assert created.payload["original_member"] == str(BEN)
    assert revised.payload["body_changed"] is True
    assert approved.payload == {
        "version": 2,
        "approval": str(RecordingPlanApprovals.APPROVAL),
        "original_time": "2026-11-19T08:00:00.000000Z",
        "original_member": str(CARL_IN_PROJECT),
    }


async def test_an_approved_plan_devkit_names_no_approver_for_stays_a_draft(
    harness: Harness, plans: tuple[PlanService, MemoryPlans, RecordingPlanApprovals]
) -> None:
    service, store, approvals = plans
    plan_id = await import_plan(service, harness, 2, status="approved", original_member=None)
    plan = await store.get(harness.project, plan_id)
    assert plan is not None
    assert (plan.state, plan.approved_version, plan.approved_by_member_id) == (PlanState.DRAFT, None, None)
    assert (approvals.calls, harness.entries("plan.approved")) == ([], [])


async def test_a_plan_first_imported_without_a_why_keeps_its_devkit_version_as_the_reason(
    harness: Harness, plans: tuple[PlanService, MemoryPlans, RecordingPlanApprovals]
) -> None:
    service, store, _ = plans
    plan_id = await import_plan(service, harness, 1)  # no changelog entry gives a why for version 1
    [first] = (await store.revisions(ORG, plan_id, PageRequest(limit=5))).items
    assert (first.version, first.body_changed, first.reason.text if first.reason else None) == (
        1,
        True,
        "devkit version 1",
    )


async def test_an_unversioned_file_is_found_again_by_its_path(
    harness: Harness, plans: tuple[PlanService, MemoryPlans, RecordingPlanApprovals]
) -> None:
    service, store, _ = plans
    first = await import_plan(service, harness, 1, human_id=None, kind="doc", status="draft")
    assert await import_plan(service, harness, 2, human_id=None, kind="doc", status="draft") == first
    assert len(store.rows) == 1


async def test_a_newer_plan_supersedes_the_one_it_names(
    harness: Harness, plans: tuple[PlanService, MemoryPlans, RecordingPlanApprovals]
) -> None:
    service, store, _ = plans
    older = await import_plan(service, harness, 1)
    newer = await imported_plan(service, harness, 1, human_id="P-ihu5cyodam9", supersedes="P-ihu5cyodam8")
    plan = await store.get(harness.project, older)
    assert plan is not None
    assert (plan.state, plan.superseded_by_plan_id) == (PlanState.SUPERSEDED, newer.plan_id)
    assert newer.not_superseded is None


async def test_an_older_plan_the_importer_cannot_see_stays_and_is_named_no_more_than_an_unknown_one(
    harness: Harness, plans: tuple[PlanService, MemoryPlans, RecordingPlanApprovals]
) -> None:
    service, store, _ = plans
    brand = await harness.portfolio.register_project(
        principal(CARL), ProjectRegistration(key="acme/brand", name="Brand", team_id=OTHER_TEAM, visibility="team")
    )
    carl = dataclasses.replace(principal(CARL), trust=TrustLevel.IMPORTED)
    hidden = await import_plan(service, harness, 1, who=carl, project_id=brand.project.id, path="plans/acme/brand/a.md")
    newer = await imported_plan(service, harness, 1, human_id="P-ihu5cyodam9", supersedes="P-ihu5cyodam8")
    unknown = await imported_plan(service, harness, 1, human_id="P-ihu5cyodama", supersedes="P-ihu5cyodamb")
    plan = await store.get(ORG, hidden)
    assert plan is not None
    assert (plan.state, plan.superseded_by_plan_id) == (PlanState.DRAFT, None)
    assert (newer.not_superseded, unknown.not_superseded) == (None, None)
    assert harness.entries("plan.superseded") == []


async def test_a_visible_older_plan_the_importer_does_not_maintain_stays_and_the_result_names_it(
    harness: Harness, plans: tuple[PlanService, MemoryPlans, RecordingPlanApprovals]
) -> None:
    service, store, _ = plans
    older = await import_plan(service, harness, 1)
    contributor = dataclasses.replace(principal(BEN), trust=TrustLevel.IMPORTED)
    newer = await imported_plan(
        service, harness, 1, who=contributor, human_id="P-ihu5cyodam9", supersedes="P-ihu5cyodam8"
    )
    plan = await store.get(ORG, older)
    assert plan is not None
    assert (plan.state, plan.superseded_by_plan_id) == (PlanState.DRAFT, None)
    assert newer.not_superseded == "P-ihu5cyodam8"
    assert harness.entries("plan.superseded") == []


async def test_an_imported_plans_texts_name_who_wrote_them_never_the_importer(
    harness: Harness, plans: tuple[PlanService, MemoryPlans, RecordingPlanApprovals]
) -> None:
    service, store, _ = plans
    history = (
        change(1, "create", "first draft", member=BEN),
        change(2, "revise", "the refund window", member=CARL_IN_PROJECT),
    )
    plan_id = await import_plan(service, harness, 1, history=history[:1])
    await import_plan(service, harness, 2, history=history)
    revisions = (await store.revisions(ORG, plan_id, PageRequest(limit=5))).items
    assert [
        (r.version, r.member_id, r.body.author_member_id, r.reason.author_member_id if r.reason else "none")
        for r in revisions
    ] == [(2, BEN, BEN, CARL_IN_PROJECT), (1, BEN, BEN, BEN)]
    [revised] = harness.entries("plan.revised")
    assert (revised.attribution.member_id, revised.attribution.trust) == (ANA, TrustLevel.IMPORTED)


async def test_an_imported_plan_devkit_names_nobody_for_is_created_and_written_by_nobody(
    harness: Harness, plans: tuple[PlanService, MemoryPlans, RecordingPlanApprovals]
) -> None:
    service, store, _ = plans
    plan_id = await import_plan(service, harness, 1, original_member=None)
    plan = await store.get(harness.project, plan_id)
    assert plan is not None
    [first] = (await store.revisions(ORG, plan_id, PageRequest(limit=5))).items
    assert (first.member_id, plan.last_revised_by_member_id, first.body.author_member_id) == (None, None, None)
    assert (first.reason.text if first.reason else None, first.reason.author_member_id if first.reason else "none") == (
        "devkit version 1",
        None,
    )
    assert plan.owner_member_id == ANA  # the importer answers for its work (D371); it did not write it


async def test_an_initiatives_document_imports_on_the_admin_tokens_import_scope(
    harness: Harness, plans: tuple[PlanService, MemoryPlans, RecordingPlanApprovals]
) -> None:
    service, store, _ = plans
    view = await harness.portfolio.create_initiative(
        principal(ANA), slug="checkout-revamp", name="Checkout revamp", project_ids=[harness.project]
    )
    doc_id = await import_plan(
        service, harness, 1, who=admin_token(), human_id=None, kind="doc", path="initiatives/checkout-revamp/source.md",
        project_id=None, initiative_id=view.initiative.id,
    )  # fmt: skip
    plan = await store.get(harness.project, doc_id)
    assert plan is not None
    assert plan.initiative_id == view.initiative.id
