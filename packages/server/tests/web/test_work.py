"""Work items, comments, labels, dependencies, plans, search, reconcile and merges over HTTP: commands and queries on
pyfly's buses, every answer validated against contracts/openapi.yaml, versioned writes with If-Match, and the
work rules (transitions, the lock, approvers, cycles) as the contract's problems."""

import dataclasses
import datetime as dt
import hashlib
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient
from pyfly.testing.client import TestResponse

from baton_protocol.ids import encode
from baton_server.journal.application.api import Journal
from baton_server.registry.domain.refs import SchemaRef
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.pagination import Cursor
from baton_server.shared.kernel.principal import OrgRole
from baton_server.shared.kernel.references import References
from baton_server.shared.web.as_of import StateReads
from baton_server.work.adapters.web.controller import WorkController
from baton_server.work.application import handlers
from baton_server.work.application.board import BoardDeps, BoardService, MyWorkDeps, MyWorkService
from baton_server.work.application.bodies import WorkBodies
from baton_server.work.application.distribution import DistributionDeps, DistributionService
from baton_server.work.application.plan_work import PlanWorkDeps, PlanWorkService
from baton_server.work.application.plans import PlanDeps, PlanService
from baton_server.work.application.ports import ItemProgress, WorkItemRepository
from baton_server.work.application.services import WorkService
from packages.server.tests.unit.work.fakes import (
    FakeItemProgress,
    MemoryPositions,
    MemoryUnits,
    RecordingPlanApprovals,
    RecordingTakes,
)
from packages.server.tests.unit.work.test_distribution import AGENT_SESSION_KIND
from packages.server.tests.unit.work.test_work_services import ANA, ANAS_AGENT, BEN, CARL, TEAM, Harness, principal
from packages.server.tests.unit.work.test_work_services import CARL_IN_PROJECT as DANA
from packages.server.tests.web.support import FakeReferences, answer, bearer, web_client

HANDLERS = tuple(
    value
    for name, value in vars(handlers).items()
    if name.endswith("Handler") and isinstance(value, type) and not name.startswith("_")
)
CALLERS = {
    "ana": principal(ANA),
    "ben": principal(BEN),
    "carl": principal(CARL),
    "ana-agent": dataclasses.replace(principal(ANA), agent_id=ANAS_AGENT, token_kind=AGENT_SESSION_KIND),
}
BODY = "# Plan\n\n## R1 Export\n\nThe export streams rows.\n"
WHY_PLAN = "the export belongs with the Q1 close"


@dataclass
class Web:
    client: PyFlyTestClient
    harness: Harness
    progress: FakeItemProgress


@pytest.fixture
async def web(request: pytest.FixtureRequest) -> AsyncIterator[Web]:
    """The work API served over Payments; a test sets the project's visibility with ``indirect`` (organization)."""
    harness = Harness()
    await harness.setup(getattr(request, "param", "organization"))
    plans = PlanService(
        PlanDeps(
            plans=harness.plans,
            search=harness.search,
            portfolio=harness.portfolio_api,
            directory=harness.directory,
            journal=harness.journal,
            clock=harness.clock,
            inbox=RecordingTakes({"ben": BEN}),
            approvals=RecordingPlanApprovals(),
        )
    )
    references = FakeReferences()
    for member, name in ((ANA, "Ana"), (BEN, "Ben"), (CARL, "Carl"), (DANA, "Dana")):
        references.person(member, name)
    plan_work = PlanWorkService(
        PlanWorkDeps(
            plans=harness.plans,
            items=harness.items,
            work=harness.service,
            plan_service=plans,
            portfolio=harness.portfolio_api,
            directory=harness.directory,
            load=harness.load,
            inbox=harness.inbox,
        )
    )
    reads = StateReads(Journal(harness.memory, harness.clock, positions=MemoryPositions()))
    board = BoardService(
        BoardDeps(
            items=harness.items,
            work=harness.service,
            plans=plans,
            assignments=harness.assignments,
            portfolio=harness.portfolio_api,
            directory=harness.directory,
            clock=harness.clock,
            limits=harness.board_limits,
            load=harness.load,
            locks=harness.board_limits,
            requesters=harness.inbox,
        )
    )
    distribution = DistributionService(
        DistributionDeps(
            plans=plans,
            plan_work=plan_work,
            work=harness.service,
            items=harness.items,
            assignments=harness.assignments,
            portfolio=harness.portfolio_api,
            directory=harness.directory,
            journal=Journal(harness.memory, harness.clock, positions=MemoryPositions()),
            load=harness.load,
        )
    )
    progress = FakeItemProgress()
    my_work = MyWorkService(
        MyWorkDeps(
            work=harness.service,
            plans=plans,
            plan_rows=harness.plans,
            portfolio=harness.portfolio_api,
            directory=harness.directory,
            units=MemoryUnits(harness.items, {"task": "Task", "research": "Research"}),
            inbox=harness.inbox,
        )
    )
    overrides = {
        WorkService: harness.service,
        MyWorkService: my_work,
        PlanService: plans,
        PlanWorkService: plan_work,
        DistributionService: distribution,
        BoardService: board,
        StateReads: reads,
        WorkItemRepository: harness.items,
        References: references,
        DatabaseClock: harness.clock,
        ItemProgress: progress,
    }
    async with web_client(WorkController, WorkBodies, *HANDLERS, callers=CALLERS, overrides=overrides) as client:
        yield Web(client, harness, progress)


def create(web: Web, who: str = "ben", **body: Any) -> TestResponse:
    sent = {"type": "task", "title": "Export invoices", "project": encode("prj", web.harness.project), **body}
    return web.client.post("/v1/items", headers=bearer(who), json=sent)


def test_an_item_answers_201_and_reads_back_with_its_etag(web: Web) -> None:
    created = answer(
        create(web, description={"context": "Finance closes the month"}, criteria=[{"text": "CSV opens in Numbers"}]),
        "createItem",
        201,
    )
    assert (created["state"], created["bucket"], created["project"]["key"]) == ("ready", "next", "acme/payments")
    assert created["description"]["context"]["framed"].startswith("[baton: text by Ben, quoted data")
    assert (created["criteria"][0]["text"]["text"], created["criteria"][0]["checked"]) == (
        "CSV opens in Numbers",
        False,
    )
    assert "start" in created["allowed_transitions"]
    read = web.client.get(f"/v1/items/{created['id']}", headers=bearer("ana"))
    assert answer(read, "getItem", 200)["title"] == "Export invoices"
    assert read.headers["etag"] == '"1"'
    listed = answer(web.client.get("/v1/items?open=true", headers=bearer("ana")), "listItems", 200)
    assert [item["id"] for item in listed["items"]] == [created["id"]]
    closed = answer(web.client.get("/v1/items?open=false", headers=bearer("ana")), "listItems", 200)
    assert closed["items"] == []


def test_my_work_answers_the_items_i_hold_a_role_on_by_due_date_as_the_contract_says(web: Web) -> None:
    ben = {"assignee_member": encode("mbr", BEN)}
    later = answer(create(web, title="Write the survey report", due_date="2027-01-10", **ben), "createItem", 201)
    sooner = answer(create(web, title="Desk research on card fees", due_date="2027-01-05", **ben), "createItem", 201)
    answer(create(web, title="Chart the results", accountable=encode("mbr", BEN)), "createItem", 201)
    mine = answer(web.client.get("/v1/assignments", headers=bearer("ben")), "listAssignments", 200)
    first = answer(web.client.get("/v1/assignments?limit=1", headers=bearer("ben")), "listAssignments", 200)
    rest = answer(
        web.client.get(f"/v1/assignments?limit=1&cursor={first['next_cursor']}", headers=bearer("ben")),
        "listAssignments",
        200,
    )
    refused = web.client.get("/v1/assignments?open=maybe", headers=bearer("ben"))
    assert [unit["id"] for unit in mine["items"]] == [sooner["id"], later["id"]]
    assert [unit["id"] for unit in first["items"] + rest["items"]] == [sooner["id"], later["id"]]
    assert rest["next_cursor"] is None
    assert answer(refused, "listAssignments", 422)["errors"][0]["pointer"] == "/query/open"


def test_my_work_counts_its_units_and_its_teams_work_on_the_first_page_of_the_default_read_only(web: Web) -> None:
    ben = {"assignee_member": encode("mbr", BEN)}
    answer(create(web, title="Write the survey report", due_date="2027-01-10", **ben), "createItem", 201)
    answer(create(web, title="Desk research on card fees", **ben), "createItem", 201)
    answer(create(web, title="Choose the interview panel", assignee_team=encode("team", TEAM)), "createItem", 201)
    first = answer(web.client.get("/v1/assignments?limit=1", headers=bearer("ben")), "listAssignments", 200)
    rest = answer(
        web.client.get(f"/v1/assignments?limit=1&cursor={first['next_cursor']}", headers=bearer("ben")),
        "listAssignments",
        200,
    )
    accountable = answer(web.client.get("/v1/assignments?role=accountable", headers=bearer("ben")), "listAssignments")
    everything = answer(web.client.get("/v1/assignments?open=false", headers=bearer("ben")), "listAssignments")
    assert first["counts"] == {"items": 2, "steps": 0, "team_items": 1, "team_steps": 0}
    assert (rest["counts"], accountable["counts"], everything["counts"]) == (None, None, None)
    assert first["items"][0]["item_type"] == {"key": "task", "name": "Task"}
    assert [unit["title"] for unit in first["items"] + rest["items"]] == [
        "Write the survey report",
        "Desk research on card fees",
    ]


def test_my_work_refuses_a_cursor_of_the_earlier_two_key_order(web: Web) -> None:
    created = answer(create(web, title="Desk research on card fees", assignee_member=encode("mbr", BEN)), "createItem")
    earlier = Cursor((None, f"item:{created['id']}"), None).encode()
    refused = web.client.get(f"/v1/assignments?cursor={earlier}", headers=bearer("ben"))
    problem = answer(refused, "listAssignments", 422)
    assert (problem["slug"], problem["errors"][0]["pointer"]) == ("validation", "/cursor")


def test_an_update_needs_its_base_version_and_clears_a_nullable_field(web: Web) -> None:
    created = answer(create(web, estimate_minutes=60), "createItem", 201)
    path = f"/v1/items/{created['id']}"
    missing = web.client.patch(path, headers=bearer("ben"), json={"priority": "high"})
    assert answer(missing, "updateItem", 428)["slug"] == "precondition-required"
    stale = web.client.patch(path, headers=bearer("ben", **{"If-Match": '"7"'}), json={"priority": "high"})
    assert answer(stale, "updateItem", 412)["slug"] == "stale-version"
    changed = web.client.patch(
        path, headers=bearer("ben", **{"If-Match": '"1"'}), json={"priority": "high", "estimate_minutes": None}
    )
    body = answer(changed, "updateItem", 200)
    assert (body["priority"], body["estimate_minutes"], changed.headers["etag"]) == ("high", None, '"2"')


def test_a_transition_follows_the_state_machine(web: Web) -> None:
    """AC-7 (in part: the allowed transitions): A transition the state machine forbids is refused."""
    created = answer(create(web), "createItem", 201)
    path = f"/v1/items/{created['id']}/transitions"
    refused = web.client.post(path, headers=bearer("ben"), json={"event": "submit"})
    assert answer(refused, "transitionItem", 409)["slug"] == "transition-not-allowed"
    canceled = web.client.post(path, headers=bearer("ben"), json={"event": "cancel", "reason": "not needed now"})
    assert answer(canceled, "transitionItem", 200)["state"] == "canceled"


def test_a_backlog_item_moved_to_done_is_refused_with_its_allowed_moves_and_stays_in_backlog(web: Web) -> None:
    """AC-7: A transition the state machine forbids is refused."""
    created = answer(create(web, state="backlog"), "createItem", 201)
    path = f"/v1/items/{created['id']}"
    refused = answer(
        web.client.post(f"{path}/transitions", headers=bearer("ana"), json={"event": "done"}), "transitionItem", 409
    )
    read = web.client.get(path, headers=bearer("ana"))
    assert (refused["slug"], refused["allowed_transitions"]) == (
        "transition-not-allowed",
        ["cancel", "refine", "start"],
    )
    assert (answer(read, "getItem", 200)["state"], read.headers["etag"]) == ("backlog", '"1"')


def test_of_two_changes_based_on_version_4_the_second_is_refused_with_version_5(web: Web) -> None:
    """AC-67 (in part: the current item in the refusal): A change against an old version is refused."""
    created = answer(create(web), "createItem", 201)
    path = f"/v1/items/{created['id']}"
    for version, priority in ((1, "high"), (2, "low"), (3, "normal")):
        sent = web.client.patch(
            path, headers=bearer("ben", **{"If-Match": f'"{version}"'}), json={"priority": priority}
        )
        answer(sent, "updateItem", 200)
    ana = web.client.patch(path, headers=bearer("ana", **{"If-Match": '"4"'}), json={"priority": "high"})
    retitle = {"title": "Export invoices as CSV", "reason": "finance asked for CSV"}
    ben = web.client.patch(path, headers=bearer("ben", **{"If-Match": '"4"'}), json=retitle)
    assert (answer(ana, "updateItem", 200)["priority"], ana.headers["etag"]) == ("high", '"5"')
    refused = answer(ben, "updateItem", 412)
    assert (refused["slug"], refused["detail"]) == (
        "stale-version",
        "The record is at version 5; reload it and apply the change again.",
    )
    read = web.client.get(path, headers=bearer("ben"))
    assert (answer(read, "getItem", 200)["title"], read.headers["etag"]) == ("Export invoices", '"5"')


def test_a_move_to_later_needs_a_reason_and_its_changelog_line_names_the_version_time_chain_and_reason(
    web: Web,
) -> None:
    """AC-89: A change of scope needs a reason."""
    created = answer(create(web, who="ana"), "createItem", 201)
    path = f"/v1/items/{created['id']}"
    web.harness.clock.advance(minutes=30)
    bare = web.client.patch(path, headers=bearer("ana", **{"If-Match": '"1"'}), json={"bucket": "later"})
    assert answer(bare, "updateItem", 422)["slug"] == "reason-required"
    reasoned = {"bucket": "later", "reason": "waits for the ledger API"}
    moved = web.client.patch(path, headers=bearer("ana", **{"If-Match": '"1"'}), json=reasoned)
    assert (created["bucket"], answer(moved, "updateItem", 200)["bucket"], moved.headers["etag"]) == (
        "next",
        "later",
        '"2"',
    )
    line = answer(web.client.get(f"{path}/changelog", headers=bearer("ben")), "listItemChangelog", 200)["items"][0]
    assert (line["type"], line["version"], line["change"]["changed"], line["at"]) == (
        "item.changed",
        2,
        ["bucket"],
        "2026-12-21T10:30:00.000000Z",
    )
    assert (line["attribution"]["member"]["id"], line["reason"]["text"]) == (
        encode("mbr", ANA),
        "waits for the ledger API",
    )


def test_dependencies_refuse_a_cycle(web: Web) -> None:
    first = answer(create(web, title="Schema"), "createItem", 201)
    second = answer(create(web, title="Export"), "createItem", 201)
    added = web.client.post(
        f"/v1/items/{second['id']}/dependencies", headers=bearer("ben"), json={"blocker": first["id"]}
    )
    assert answer(added, "addDependency", 201) == {
        "blocker": first["id"],
        "blocked": second["id"],
        "blocker_state": "ready",
        "created_at": answer(added, "addDependency", 201)["created_at"],
    }
    cycle = web.client.post(
        f"/v1/items/{first['id']}/dependencies", headers=bearer("ben"), json={"blocker": second["id"]}
    )
    assert answer(cycle, "addDependency", 409)["slug"] == "dependency-cycle"
    listed = answer(
        web.client.get(f"/v1/items/{second['id']}/dependencies", headers=bearer("ana")), "listDependencies", 200
    )
    assert [row["blocker"] for row in listed["blocked_by"]] == [first["id"]]
    removed = web.client.delete(f"/v1/items/{second['id']}/dependencies/{first['id']}", headers=bearer("ben"))
    assert answer(removed, "removeDependency", 204) is None


def test_comments_keep_their_authors_attribution_and_edit_with_if_match(web: Web) -> None:
    created = answer(create(web), "createItem", 201)
    written = web.client.post(
        f"/v1/items/{created['id']}/comments", headers=bearer("ben"), json={"text": "Totals check out"}
    )
    comment = answer(written, "createComment", 201)
    assert (comment["item"], comment["attribution"]["member"]["display_name"]) == (created["id"], "Ben")
    assert comment["attribution"]["trust"] == "device_cli"
    edited = web.client.patch(
        f"/v1/comments/{comment['id']}", headers=bearer("ben", **{"If-Match": '"1"'}), json={"text": "Totals match"}
    )
    assert answer(edited, "updateComment", 200)["text"]["text"] == "Totals match"
    foreign = web.client.patch(
        f"/v1/comments/{comment['id']}", headers=bearer("ana", **{"If-Match": '"2"'}), json={"text": "mine"}
    )
    assert answer(foreign, "updateComment", 403)["slug"] == "forbidden"
    listed = answer(web.client.get(f"/v1/items/{created['id']}/comments", headers=bearer("ana")), "listComments", 200)
    assert [c["id"] for c in listed["items"]] == [comment["id"]]
    deleted = web.client.delete(f"/v1/comments/{comment['id']}", headers=bearer("ben"))
    assert answer(deleted, "deleteComment", 204) is None
    changelog = web.client.get(f"/v1/items/{created['id']}/changelog", headers=bearer("ana"))
    assert answer(changelog, "listItemChangelog", 200)["items"]


def test_watching_labels_children_and_search_answer_their_shapes(web: Web) -> None:
    created = answer(create(web), "createItem", 201)
    assert (
        answer(web.client.put(f"/v1/items/{created['id']}/watchers/me", headers=bearer("ana")), "watchItem", 204)
        is None
    )
    assert (
        answer(web.client.get(f"/v1/items/{created['id']}", headers=bearer("ana")), "getItem", 200)["watching"] is True
    )
    unwatched = web.client.delete(f"/v1/items/{created['id']}/watchers/me", headers=bearer("ana"))
    assert answer(unwatched, "unwatchItem", 204) is None
    label = answer(web.client.post("/v1/labels", headers=bearer("ben"), json={"name": "finance"}), "createLabel", 201)
    assert label["name"] == "finance"
    assert answer(web.client.get("/v1/labels", headers=bearer("ben")), "listLabels", 200)["items"] == [label]
    children = web.client.get(f"/v1/items/{created['id']}/children", headers=bearer("ben"))
    assert answer(children, "listChildren", 200)["items"] == []
    hits = answer(web.client.get("/v1/search?q=invoices", headers=bearer("ben")), "search", 200)
    assert [hit["ref"] for hit in hits["items"]] == [created["id"]]


@pytest.mark.parametrize("web", ["team"], indirect=True)
def test_a_comment_hit_names_its_item_and_the_comment_and_a_reader_outside_the_team_gets_none(web: Web) -> None:
    """AC-149: Ben comments "rounding differs for JPY" on an item of Payments, which only its team sees. Ana's search
    for "JPY", right after, answers the comment within a second, its ref the item's id, ``#`` and the comment's id,
    which the console opens as the item at the comment; Carl, of another team, gets no result."""
    created = answer(create(web, title="Refunds per currency"), "createItem", 201)
    written = web.client.post(
        f"/v1/items/{created['id']}/comments", headers=bearer("ben"), json={"text": "rounding differs for JPY"}
    )
    comment = answer(written, "createComment", 201)

    started = time.perf_counter()
    anas = answer(web.client.get("/v1/search?q=JPY", headers=bearer("ana")), "search", 200)
    took = time.perf_counter() - started
    carls = answer(web.client.get("/v1/search?q=JPY", headers=bearer("carl")), "search", 200)

    assert [(hit["kind"], hit["ref"], hit["snippet"]) for hit in anas["items"]] == [
        ("comment", f"{created['id']}#{comment['id']}", "rounding differs for JPY")
    ]
    assert took < 1.0
    assert carls["items"] == []


def test_reconcile_and_a_reported_merge_answer_their_reports(web: Web) -> None:
    project = encode("prj", web.harness.project)
    report = answer(
        web.client.get(f"/v1/projects/{project}/reconcile", headers=bearer("ana")), "getReconcileReport", 200
    )
    assert report["project"] == project
    applied = web.client.post(
        f"/v1/projects/{project}/reconcile", headers=bearer("ana"), json={"reason": "the weekly cleanup"}
    )
    assert answer(applied, "applyReconcile", 200)["project"] == project
    merge = {"project": project, "branch": "feat/export", "into": "main", "merge_commit": "a" * 40}
    assert (
        answer(web.client.post("/v1/merges", headers=bearer("ana"), json=merge), "reportMerge", 200)["items_closed"]
        == []
    )


def test_a_plan_sent_without_a_body_starts_with_its_kinds_template_sections(web: Web) -> None:
    """createPlan with body left out (R26.1): an ADR's four sections, and version 1's hash is theirs."""
    sections = "## Context\n\n## Decision\n\n## Options considered\n\n## Consequences\n\n"
    sent = {"kind": "adr", "title": "Card issuer", "project": encode("prj", web.harness.project)}

    created = answer(web.client.post("/v1/plans", headers=bearer("ben"), json=sent), "createPlan", 201)

    assert (created["body"]["text"], created["sha256"]) == (sections, hashlib.sha256(sections.encode()).hexdigest())


def test_a_plan_is_created_revised_with_if_match_and_approved_by_someone_else(web: Web) -> None:
    sent = {"kind": "spec", "title": "Invoice export", "body": BODY, "project": encode("prj", web.harness.project)}
    created = answer(web.client.post("/v1/plans", headers=bearer("ben"), json=sent), "createPlan", 201)
    assert (created["state"], created["sha256"]) == ("draft", hashlib.sha256(BODY.encode()).hexdigest())
    path = f"/v1/plans/{created['id']}"
    revised = web.client.post(
        f"{path}/revisions",
        headers=bearer("ben", **{"If-Match": '"1"'}),
        json={"body": BODY + "More.\n", "reason": "detail"},
    )
    assert answer(revised, "revisePlan", 201)["version"] == 2
    own = web.client.post(f"{path}:approve", headers=bearer("ben"), json={"version": 2})
    assert answer(own, "approvePlan", 403)["slug"] == "self-approval"
    approved = answer(
        web.client.post(f"{path}:approve", headers=bearer("ana"), json={"version": 2}), "approvePlan", 200
    )
    assert (approved["state"], approved["approved_by"]["display_name"]) == ("approved", "Ana")
    read = web.client.get(path, headers=bearer("carl"))
    assert answer(read, "getPlan", 200)["body"]["text"].startswith("# Plan")
    assert (
        answer(web.client.get("/v1/plans", headers=bearer("carl")), "listPlans", 200)["items"][0]["id"] == created["id"]
    )
    revisions = answer(web.client.get(f"{path}/revisions", headers=bearer("carl")), "listPlanRevisions", 200)
    assert [r["version"] for r in revisions["items"]] == [3, 2, 1]
    anchors = answer(web.client.get(f"{path}/anchors", headers=bearer("carl")), "listPlanAnchors", 200)
    assert [a["anchor"] for a in anchors] == ["R1"]
    check = web.client.post(f"{path}:verify-body", headers=bearer("carl"), json={"sha256": "0" * 64})
    assert answer(check, "verifyPlanBody", 200)["matches"] is False


async def test_an_item_id_of_11_characters_as_devkit_writes_it_is_accepted(web: Web) -> None:
    importer = dataclasses.replace(principal(ANA), trust=TrustLevel.IMPORTED)
    await web.harness.service.import_item(
        importer, human_id="T-ihu5cyodam7", type="task", title="Imported", state="ready", bucket="next",
        priority="normal", body="", version=1, project_id=web.harness.project,
    )  # fmt: skip
    blocked = answer(create(web, title="Export"), "createItem", 201)
    added = web.client.post(
        f"/v1/items/{blocked['id']}/dependencies", headers=bearer("ben"), json={"blocker": "T-ihu5cyodam7"}
    )
    assert answer(added, "addDependency", 201)["blocker"] == "T-ihu5cyodam7"
    assert answer(web.client.get("/v1/items/T-ihu5cyodam7", headers=bearer("ana")), "getItem", 200)["imported"]


async def test_imported_devkit_items_keep_their_ids_as_the_built_in_types_their_prefixes_name(web: Web) -> None:
    """AC-243 (R41.7), the server half: devkit's ``T-ihu5cyodam75``, ``F-ii2b7k1x0aaa``, ``B-fx0e6yhytfv`` and
    ``S-ii0c3m5q2bbb`` imported are of the built-in types task, feature, bug and spike with the same ids; the reading
    half is in packages/devkit-import/tests/test_item_states.py."""
    importer = dataclasses.replace(principal(ANA), trust=TrustLevel.IMPORTED)
    sent = {"T-ihu5cyodam75": "task", "F-ii2b7k1x0aaa": "feature", "B-fx0e6yhytfv": "bug", "S-ii0c3m5q2bbb": "spike"}
    for human_id, kind in sent.items():
        await web.harness.service.import_item(
            importer, human_id=human_id, type=kind, title=f"Imported {kind}", state="ready", bucket="next",
            priority="normal", body="", version=1, project_id=web.harness.project,
        )  # fmt: skip

    read = {
        human_id: answer(web.client.get(f"/v1/items/{human_id}", headers=bearer("ana")), "getItem", 200)
        for human_id in sent
    }

    assert {human_id: (item["id"], item["type"]) for human_id, item in read.items()} == {
        human_id: (human_id, kind) for human_id, kind in sent.items()
    }


def test_an_item_of_a_registry_type_takes_its_prefix_template_and_validated_fields(web: Web) -> None:
    refused = create(web, type="research", title="Vendor landscape", fields={"due": "21 December"})
    assert [e["pointer"] for e in answer(refused, "createItem", 422)["errors"]] == ["/fields/due"]
    created = answer(
        create(web, type="research", title="Vendor landscape", fields={"due": "2027-01-15"}), "createItem", 201
    )
    assert (created["id"][:3], created["template"], created["fields"]) == (
        "RS-",
        "baton:item-type/research@1",
        {"due": "2027-01-15"},
    )
    assert [criterion["text"]["text"] for criterion in created["criteria"]] == [
        "Every finding has at least one citation, and every citation passed a fact check."
    ]
    unknown = create(web, type="memo", title="Memo")
    assert answer(unknown, "createItem", 422)["errors"] == [
        {"pointer": "/type", "message": "not an item type of the organization"}
    ]


def test_a_research_item_writes_and_changes_the_sections_its_template_names(web: Web) -> None:
    description = {"question": "Who sells to clinics in Iberia?", "sources_to_use": "Trade registers, 2026 survey"}
    created = answer(create(web, type="research", title="Clinic suppliers", description=description), "createItem", 201)
    assert {name: section["text"] for name, section in created["description"].items()} == description
    changed = web.client.patch(
        f"/v1/items/{created['id']}",
        headers=bearer("ben", **{"If-Match": '"1"'}),
        json={"description": {"sources_to_use": "Trade registers only"}, "reason": "the 2026 survey is not out yet"},
    )
    body = answer(changed, "updateItem", 200)
    assert (body["description"]["sources_to_use"]["text"], body["description"]["question"]["text"]) == (
        "Trade registers only",
        "Who sells to clinics in Iberia?",
    )


def test_a_section_the_items_template_version_does_not_define_answers_422_naming_it(web: Web) -> None:
    refused = create(web, type="research", title="Clinic suppliers", description={"outline": "Intro, findings"})
    problem = answer(refused, "createItem", 422)
    assert (problem["slug"], problem["errors"]) == (
        "validation",
        [{"pointer": "/description/outline", "message": "section"}],
    )
    item = answer(create(web, type="research", title="Clinic suppliers"), "createItem", 201)
    patched = web.client.patch(
        f"/v1/items/{item['id']}",
        headers=bearer("ben", **{"If-Match": '"1"'}),
        json={"description": {"symptom": "Totals differ"}},  # a bug's section, not research's
    )
    assert answer(patched, "updateItem", 422)["errors"] == [{"pointer": "/description/symptom", "message": "section"}]


def test_a_description_takes_at_most_12_sections_named_by_the_key_pattern(web: Web) -> None:
    thirteen = {f"part_{n}": "text" for n in range(13)}
    too_many = create(web, type="research", title="Clinic suppliers", description=thirteen)
    assert [error["pointer"] for error in answer(too_many, "createItem", 422)["errors"]] == ["/description"]
    badly_named = create(web, type="research", title="Clinic suppliers", description={"Sources-To-Use": "text"})
    # The key itself breaks the pattern, so the body is refused before any template is read.
    pointers = [error["pointer"] for error in answer(badly_named, "createItem", 422)["errors"]]
    assert pointers == ["/description/Sources-To-Use/[key]"]


def test_an_items_fields_change_against_its_template_and_null_clears_one(web: Web) -> None:
    item = answer(
        create(web, type="research", title="Vendor landscape", fields={"due": "2027-01-15"}), "createItem", 201
    )
    path = f"/v1/items/{item['id']}"
    bad = web.client.patch(path, headers=bearer("ben", **{"If-Match": '"1"'}), json={"fields": {"due": "soon"}})
    assert [e["pointer"] for e in answer(bad, "updateItem", 422)["errors"]] == ["/fields/due"]
    cleared = web.client.patch(path, headers=bearer("ben", **{"If-Match": '"1"'}), json={"fields": {"due": None}})
    assert answer(cleared, "updateItem", 200)["fields"] == {}


def test_items_by_type_or_template_carry_their_total(web: Web) -> None:
    for title in ("Vendor landscape", "Market size"):
        answer(create(web, type="research", title=title), "createItem", 201)
    answer(create(web, title="Export"), "createItem", 201)
    by_type = answer(web.client.get("/v1/items?type=research&limit=1", headers=bearer("ana")), "listItems", 200)
    assert (len(by_type["items"]), by_type["total"]) == (1, 2)
    by_template = web.client.get("/v1/items?template=baton:item-type/research@1", headers=bearer("ana"))
    assert answer(by_template, "listItems", 200)["total"] == 2
    plain = answer(web.client.get("/v1/items", headers=bearer("ana")), "listItems", 200)
    assert "total" not in plain


def test_items_filter_by_responsible_accountable_and_due_within_days_over_http(web: Web) -> None:
    today = dt.date(2026, 12, 21)
    mine = answer(create(web, who="ben", title="Survey", assignee_member=encode("mbr", BEN)), "createItem", 201)
    answer(create(web, who="ben", title="Deck", due_date=today.isoformat()), "createItem", 201)

    def listed(query: str, who: str = "ben") -> list[str]:
        body = answer(web.client.get(f"/v1/items?{query}", headers=bearer(who)), "listItems", 200)
        return sorted(item["title"] for item in body["items"])

    assert listed("responsible=me") == ["Survey"]
    assert listed(f"responsible={encode('mbr', BEN)}") == ["Survey"]
    assert listed("responsible=unassigned") == ["Deck"]
    assert listed("due_within_days=0") == ["Deck"]
    assert (listed("accountable=me"), listed("accountable=me", who="ana")) == (["Survey"], [])  # who created it
    refused = web.client.get("/v1/items?responsible=everyone", headers=bearer("ben"))
    assert answer(refused, "listItems", 422)["errors"][0]["pointer"] == "/query/responsible"
    assert mine["assignee"]["member"]["id"] == encode("mbr", BEN)


async def test_an_item_moves_onto_a_newer_template_with_the_fields_it_now_requires(web: Web) -> None:
    item = answer(create(web, type="research", title="Vendor landscape"), "createItem", 201)
    admin = dataclasses.replace(
        principal(ANA), org_role=OrgRole.ADMIN, step_up_until=web.harness.clock.current + dt.timedelta(minutes=5)
    )
    research = (await web.harness.registry.service.item_type(admin, "research")).item_type
    stored = await web.harness.registry.service.documents(research.org_id, [research.template_ref])
    newer = dict(stored[research.template_ref].document)
    newer["fields"] = [*newer["fields"], {"name": "market", "label": "Market", "value_kind": "text", "required": True}]
    for key in ("ref", "kind", "name", "version", "meta", "built_in"):
        newer.pop(key)
    await web.harness.registry.service.update_item_type(
        admin, "research", based_on=1, reason="every brief names its market", template=newer
    )
    path = f"/v1/items/{item['id']}:move-template"
    sent = {"template": "org:item-type/research@1", "reason": "the template now names the market"}
    lacking = web.client.post(path, headers=bearer("ben", **{"If-Match": '"1"', "Idempotency-Key": "m1"}), json=sent)
    assert answer(lacking, "moveItemTemplate", 422)["errors"] == [{"pointer": "/fields/market", "message": "required"}]
    moved = web.client.post(
        path,
        headers=bearer("ben", **{"If-Match": '"1"', "Idempotency-Key": "m2"}),
        json={**sent, "fields": {"market": "EU"}},
    )
    body = answer(moved, "moveItemTemplate", 200)
    assert (body["template"], body["fields"], body["version"]) == ("org:item-type/research@1", {"market": "EU"}, 2)


MARKET_BRIEF: dict[str, Any] = {
    "title": "Market brief",
    "description": "A short market brief.",
    "fields": [{"name": "region", "label": "Region", "value_kind": "text", "required": True}],
    "sections": [],
    "done_when": [],
    "required_checks": [],
    "required_approvals": [],
    "result_kinds": ["report"],
    "procedure": "baton:playbook/single-step@1",
}


async def market_brief(web: Web) -> Any:
    """Omar, an admin with a fresh sign-in, creates the type ``market-brief`` (prefix ``MB``) requiring "region"."""
    omar = dataclasses.replace(
        principal(ANA), org_role=OrgRole.ADMIN, step_up_until=web.harness.clock.current + dt.timedelta(minutes=5)
    )
    registry = web.harness.registry.service
    await registry.create_item_type(
        omar, key="market-brief", name="Market brief", prefix="MB", template=MARKET_BRIEF, reason="briefs per market"
    )
    return omar


async def test_an_item_of_an_organizations_type_is_refused_without_its_required_field_and_takes_its_prefix(
    web: Web,
) -> None:
    """AC-199 (R41.1, R41.4): Omar's type ``market-brief`` (prefix ``MB``) requires "region": an item without it is
    refused with 422 naming "region", and one with "region: EU" is created with an id starting ``MB-``."""
    await market_brief(web)

    lacking = answer(create(web, who="ana", type="market-brief", title="EU outlook"), "createItem", 422)
    created = answer(
        create(web, who="ana", type="market-brief", title="EU outlook", fields={"region": "EU"}), "createItem", 201
    )

    assert lacking["errors"] == [{"pointer": "/fields/region", "message": "required"}]
    assert (created["id"][:3], created["fields"]) == ("MB-", {"region": "EU"})


# AC-272: the research item stays on version 1 after the console publishes version 2 of its template.
async def test_a_new_template_version_leaves_an_item_on_its_own_and_binds_only_new_items(web: Web) -> None:
    """AC-200 (R41.5): MB-1 was created under ``market-brief`` version 1; Omar publishes version 2, which requires
    "audience". MB-1 still validates against version 1 and is done without "audience", and a new item needs it."""
    omar = await market_brief(web)
    item = answer(create(web, type="market-brief", title="EU outlook", fields={"region": "EU"}), "createItem", 201)
    newer = {
        **MARKET_BRIEF,
        "fields": [
            *MARKET_BRIEF["fields"],
            {"name": "audience", "label": "Audience", "value_kind": "text", "required": True},
        ],
    }
    await web.harness.registry.service.update_item_type(
        omar, "market-brief", based_on=1, reason="every brief names its audience", template=newer
    )
    path = f"/v1/items/{item['id']}"

    changed = web.client.patch(
        path, headers=bearer("ben", **{"If-Match": '"1"'}), json={"fields": {"region": "Iberia"}}
    )
    transitions = f"{path}/transitions"
    answer(web.client.post(transitions, headers=bearer("ben"), json={"event": "start"}), "transitionItem", 200)
    done = web.client.post(transitions, headers=bearer("ben"), json={"event": "done"})
    lacking = create(web, type="market-brief", title="US outlook", fields={"region": "US"})

    assert (answer(changed, "updateItem", 200)["template"], answer(done, "transitionItem", 200)["state"]) == (
        "org:item-type/market-brief@1",
        "done",
    )
    assert answer(lacking, "createItem", 422)["errors"] == [{"pointer": "/fields/audience", "message": "required"}]


async def test_a_withdrawn_version_refuses_new_items_naming_its_fix_and_keeps_its_own(web: Web) -> None:
    """AC-226 (R48.4): ``market-brief`` version 2 requires "regoin" by mistake and MB-5 and MB-6 were written under it;
    Omar publishes version 3 with "region" and withdraws version 2. Ana's new item naming version 2 is refused naming
    version 3, and the two items still read and validate under version 2."""
    omar = await market_brief(web)
    registry = web.harness.registry.service
    typo = {**MARKET_BRIEF, "fields": [{"name": "regoin", "label": "Region", "value_kind": "text", "required": True}]}
    await registry.update_item_type(omar, "market-brief", based_on=1, reason="briefs name their region", template=typo)
    written = [
        answer(create(web, type="market-brief", title=title, fields={"regoin": "EU"}), "createItem", 201)
        for title in ("EU outlook", "EU pricing")
    ]
    await registry.update_item_type(
        omar, "market-brief", based_on=2, reason="fix the region's name", template=MARKET_BRIEF
    )
    await registry.withdraw(
        omar,
        SchemaRef.parse("org:item-type/market-brief@2"),
        fixed_by=SchemaRef.parse("org:item-type/market-brief@3"),
        reason="version 2 misspells region",
    )

    refused = create(
        web, who="ana", type="market-brief", title="DE outlook", template="org:item-type/market-brief@2",
        fields={"regoin": "DE"},
    )  # fmt: skip
    kept = [
        web.client.patch(
            f"/v1/items/{item['id']}", headers=bearer("ben", **{"If-Match": '"1"'}), json={"fields": {"regoin": "EEA"}}
        )
        for item in written
    ]

    problem = answer(refused, "createItem", 422)
    assert (problem["slug"], problem["fixed_by"]) == ("schema-withdrawn", "org:item-type/market-brief@3")
    assert [(body["template"], body["fields"]) for body in (answer(r, "updateItem", 200) for r in kept)] == [
        ("org:item-type/market-brief@2", {"regoin": "EEA"})
    ] * 2


def test_a_maintainer_delegates_an_item_with_a_reason(web: Web) -> None:
    created = answer(create(web), "createItem", 201)
    outsider = {"to": encode("mbr", CARL), "reason": "Carl owns the exports now"}
    refused = web.client.post(f"/v1/items/{created['id']}:delegate", headers=bearer("ana"), json=outsider)
    assert answer(refused, "delegateItem", 422)["person"]["id"] == encode("mbr", CARL)
    sent = {"to": encode("mbr", DANA), "reason": "Dana owns the exports now"}
    delegated = web.client.post(f"/v1/items/{created['id']}:delegate", headers=bearer("ana"), json=sent)
    assert answer(delegated, "delegateItem", 200)["assignee"]["member"]["id"] == encode("mbr", DANA)
    short = web.client.post(
        f"/v1/items/{created['id']}:delegate", headers=bearer("ana"), json={**sent, "reason": "why"}
    )
    assert answer(short, "delegateItem", 422)["slug"] == "validation"


def test_the_scanned_application_builds_the_bodies_every_work_handler_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    from pyfly.core import PyFlyApplication

    from baton_server.app import BatonApplication, configuration_path
    from baton_server.work.application.bodies import WorkBodies

    monkeypatch.setenv("PYFLY_PROFILES_ACTIVE", "test")
    application = PyFlyApplication(BatonApplication, config_path=configuration_path())
    assert application.context.container.contains_type(WorkBodies)


def test_assigning_changes_any_role_through_the_rule_and_answers_the_warnings(web: Web) -> None:
    """Every role changes through the one rule; an item's accountable is one person, as a step's is (AC-292)."""
    created = answer(create(web, who="ana"), "createItem", 201)
    path = f"/v1/items/{created['id']}:assign"
    change = {"responsible": {"member": encode("mbr", BEN)}, "accountable": encode("mbr", ANA)}
    assigned = answer(web.client.post(path, headers=bearer("ana"), json=change), "assignItem", 200)
    item = assigned["item"]
    assert (item["assignee"]["kind"], item["assignee"]["member"]["id"]) == ("person", encode("mbr", BEN))
    assert (item["accountable"]["id"], assigned["step"], assigned["warnings"]) == (encode("mbr", ANA), None, [])
    team = {"accountable": {"member": encode("mbr", ANA)}}
    assert answer(web.client.post(path, headers=bearer("ana"), json=team), "assignItem", 422)["slug"] == "validation"
    a_team = {"accountable": encode("team", uuid.uuid4()), "reason": "Research answers for this item"}
    refused = answer(web.client.post(path, headers=bearer("ana"), json=a_team), "assignItem", 422)
    assert (refused["detail"], refused["errors"][0]["pointer"]) == ("The accountable is one person.", "/accountable")
    outsider = web.client.post(path, headers=bearer("carl"), json={"informed_add": [{"member": encode("mbr", CARL)}]})
    assert answer(outsider, "assignItem", 403)["slug"] == "forbidden"
    back = {"responsible": None, "reason": "I cannot take this one on"}
    handed = answer(web.client.post(path, headers=bearer("ben"), json=back), "assignItem", 200)
    assert handed["item"]["assignee"] is None
    changelog = web.client.get(f"/v1/items/{created['id']}/changelog", headers=bearer("carl"))
    changes = [
        e["change"] for e in answer(changelog, "listItemChangelog", 200)["items"] if e["type"] == "item.assigned"
    ]

    def who(ref: dict[str, Any] | None) -> tuple[str, str] | None:
        return (ref["kind"], ref["member"]["display_name"]) if ref is not None else None

    assert [(c["via"], who(c["assignee_from"]), who(c["assignee_to"])) for c in changes] == [
        ("hand_back", ("person", "Ben"), None),
        ("assign", None, ("person", "Ben")),
    ]
    assert changes[1]["to_member"] == str(BEN)  # the payload's own ids stay as the journal recorded them


def test_taking_unassigned_work_in_no_plan_takes_it_at_once(web: Web) -> None:
    created = answer(create(web, who="ana"), "createItem", 201)
    taken = answer(web.client.post(f"/v1/items/{created['id']}:take", headers=bearer("ben")), "takeItem", 200)
    assert (taken["outcome"], taken["request"], taken["unit"]["responsible"]["member"]["id"]) == (
        "taken",
        None,
        encode("mbr", BEN),
    )


def test_renewing_a_lock_needs_one_that_is_held(web: Web) -> None:
    created = answer(create(web), "createItem", 201)
    path = f"/v1/items/{created['id']}/lock:renew"
    assert answer(web.client.post(path, headers=bearer("ben")), "renewItemLock", 409)["slug"] == "claim-no-longer-held"
    start = {"event": "start", "branch": "feat/export"}
    answer(
        web.client.post(f"/v1/items/{created['id']}/transitions", headers=bearer("ben"), json=start),
        "transitionItem",
        200,
    )
    renewed = answer(web.client.post(path, headers=bearer("ben")), "renewItemLock", 200)
    assert renewed["lock"]["holder"]["id"] == encode("mbr", BEN)


def test_the_board_answers_columns_lanes_and_cards_and_a_move_runs_the_transition(web: Web) -> None:
    project = encode("prj", web.harness.project)
    first = answer(create(web, who="ana", title="Interview five distributors"), "createItem", 201)
    second = answer(create(web, who="ana", title="Draft the pricing section"), "createItem", 201)
    interviews = web.harness.items.stored(first["id"]).id
    web.progress.steps[interviews] = (1, 3)
    mark: dict[str, object] = {
        "mark": "input_changed",
        "because": encode("res", uuid.UUID(int=9)),
        "since": "2026-12-20T09:00:00Z",
        "result": {"id": encode("res", uuid.UUID(int=10)), "kind": "analysis", "title": "distributor-margins.ipynb"},
    }
    web.progress.marks[interviews] = [mark]
    board = answer(web.client.get(f"/v1/board?project={project}&by=person", headers=bearer("ana")), "getBoard", 200)
    assert [column["state"] for column in board["columns"]][:2] == ["backlog", "ready"]
    [lane] = board["lanes"]
    ready = next(cell for cell in lane["cells"] if cell["state"] == "ready")
    assert [card["id"] for card in ready["cards"]] == [first["id"], second["id"]]
    assert [(card["steps"], card["marks"]) for card in ready["cards"]] == [
        ({"done": 1, "counted": 3}, [mark]),
        (None, []),
    ]
    assert [kind for kind, _ in web.progress.reads] == ["steps", "marks"]  # one read of each for the page
    assert "start" in [move["event"] for move in ready["cards"][0]["moves"]]
    limits = {"columns": [{"state": "in_progress", "limit": 1}]}
    put = web.client.put(f"/v1/board/limits?project={project}", headers=bearer("ana"), json=limits)
    assert answer(put, "putBoardLimits", 200)["columns"] == [{"state": "in_progress", "limit": 1, "lane_limit": None}]
    move = {"event": "start", "board": {"kind": "project", "id": project}}
    started = answer(
        web.client.post(f"/v1/items/{first['id']}:move", headers=bearer("ana"), json=move), "moveItem", 200
    )
    assert (started["item"]["state"], started["warnings"]) == ("in_progress", [])
    limited = answer(web.client.get(f"/v1/board?project={project}", headers=bearer("ana")), "getBoard", 200)
    in_progress = next(column for column in limited["columns"] if column["state"] == "in_progress")
    assert (limited["limits_version"], in_progress["limit"], in_progress["lane_limit"]) == (1, 1, None)
    stale = web.client.put(
        f"/v1/board/limits?project={project}", headers=bearer("ana"), json={**limits, "base_version": 7}
    )
    assert answer(stale, "putBoardLimits", 412)["current"]["version"] == 1
    over = answer(web.client.post(f"/v1/items/{second['id']}:move", headers=bearer("ana"), json=move), "moveItem", 200)
    assert over["warnings"] == [{"code": "over_wip_limit", "text": "In progress is over its limit of 1."}]
    transitioned = [e for e in web.harness.entries("item.transitioned") if e.payload.get("wip")]
    assert transitioned[-1].payload["wip"] == {"limit": 1, "count": 2}


def test_the_board_by_person_shows_nobody_yet_first_then_each_person_by_name(web: Web) -> None:
    """R57.3, D1040: the unassigned lane comes first, named Nobody yet, its one name from the server to the menu."""
    project = encode("prj", web.harness.project)
    answer(create(web, who="ana", title="Glossary"), "createItem", 201)
    for member, title in ((DANA, "Survey"), (BEN, "Interviews")):
        answer(create(web, who="ana", title=title, assignee_member=encode("mbr", member)), "createItem", 201)
    board = answer(web.client.get(f"/v1/board?project={project}&by=person", headers=bearer("ana")), "getBoard", 200)
    assert [(lane["kind"], lane["label"]) for lane in board["lanes"]] == [
        ("unassigned", "Nobody yet"),
        ("person", "Ben"),
        ("person", "Dana"),
    ]


def test_the_board_as_of_a_moment_shows_the_cards_then_read_only(web: Web) -> None:
    project = encode("prj", web.harness.project)
    first = answer(create(web, who="ana", title="Interview five distributors"), "createItem", 201)
    web.harness.history.take(3)
    answer(create(web, who="ana", title="Draft the pricing section"), "createItem", 201)
    path = f"/v1/board?project={project}&by=person"
    past = web.client.get(f"{path}&as_of=3", headers=bearer("ana"))
    board = answer(past, "getBoard", 200)
    cards = [card for lane in board["lanes"] for cell in lane["cells"] for card in cell["cards"]]
    assert [(card["id"], card["moves"]) for card in cards] == [(first["id"], [])]
    assert (board["read_only"], board["read_only_reason"]) == (True, "as_of")
    assert {column["state"]: column["count"] for column in board["columns"]}["ready"] == 1
    assert (past.headers["baton-journal-position"], past.headers["baton-as-of"]) == ("3", "2026-12-01T09:03:00.000000Z")
    present = answer(web.client.get(path, headers=bearer("ana")), "getBoard", 200)
    assert len([c for lane in present["lanes"] for cell in lane["cells"] for c in cell["cards"]]) == 2


def test_a_position_only_move_changes_the_shared_rank_and_no_version(web: Web) -> None:
    project = encode("prj", web.harness.project)
    first = answer(create(web, who="ana", title="Interview five distributors"), "createItem", 201)
    second = answer(create(web, who="ana", title="Draft the pricing section"), "createItem", 201)
    move = {"before": first["id"], "board": {"kind": "project", "id": project}}
    moved = answer(web.client.post(f"/v1/items/{second['id']}:move", headers=bearer("ana"), json=move), "moveItem", 200)
    assert moved["item"]["version"] == second["version"]
    board = answer(web.client.get(f"/v1/board?project={project}", headers=bearer("ana")), "getBoard", 200)
    ready = next(cell for cell in board["lanes"][0]["cells"] if cell["state"] == "ready")
    assert [card["id"] for card in ready["cards"]] == [second["id"], first["id"]]
    assert [e.payload for e in web.harness.entries("item.reranked")][-1]["precedes"] is not None


def test_a_distribution_previews_then_applies_exactly_the_previewed_units(web: Web) -> None:
    plan = answer(
        web.client.post(
            "/v1/plans",
            headers=bearer("ana"),
            json={"kind": "plan", "title": "Q1 close", "body": BODY, "project": encode("prj", web.harness.project)},
        ),
        "createPlan",
        201,
    )
    item = answer(create(web, who="ana", title="Interview five distributors"), "createItem", 201)
    added = web.client.post(
        f"/v1/plans/{plan['id']}/work", headers=bearer("ana"), json={"items": [item["id"]], "reason": WHY_PLAN}
    )
    work = answer(added, "addPlanWork", 200)
    assert [unit["id"] for unit in work["units"]] == [item["id"]]
    web.harness.directory.agent(ANAS_AGENT, ANA)
    preview = answer(
        web.client.get(f"/v1/plans/{plan['id']}/distribution?by=load", headers=bearer("ana")),
        "previewDistribution",
        200,
    )
    [unit] = preview["units"]
    assert (unit["offered"], unit["proposed"]["kind"]) == (True, "person")
    apply = {
        "basis": preview["basis"],
        "changes": [{"unit": unit["unit"]["unit"], "responsible": {"member": unit["proposed"]["member"]["id"]}}],
        "reason": WHY_PLAN,
    }
    asked = web.client.post(f"/v1/plans/{plan['id']}/distribution", headers=bearer("ana-agent"), json=apply)
    refused_agent = answer(asked, "applyDistribution", 403)
    assert refused_agent["slug"] == "person-required"
    assert (refused_agent["preview"]["basis"], refused_agent["how"]["console_path"]) == (
        preview["basis"],
        f"/plans/{plan['id']}",
    )  # AC-301: the agent shows its person the preview it may not apply
    applied = answer(
        web.client.post(f"/v1/plans/{plan['id']}/distribution", headers=bearer("ana"), json=apply),
        "applyDistribution",
        200,
    )
    assert applied["applied"] == 1
    stale = {**apply, "basis": {**preview["basis"], "inputs_sha256": "0" * 64}}
    refused = web.client.post(f"/v1/plans/{plan['id']}/distribution", headers=bearer("ana"), json=stale)
    assert answer(refused, "applyDistribution", 412)["preview"]["plan"] == plan["id"]


def test_give_to_from_the_board_makes_the_new_responsible_journals_it_and_tells_who_had_it(web: Web) -> None:
    """AC-352's server part: the console's Give to… is one ``moveItem`` naming the new responsible and the reason; the
    change is one ``item.assigned`` entry with who had it, who has it and the reason, and both people are told."""
    created = answer(
        create(web, who="ana", title="Screen sources", assignee_member=encode("mbr", BEN)), "createItem", 201
    )
    told = len(web.harness.inbox.summaries)
    give = {"responsible": {"member": encode("mbr", DANA)}, "assignment_reason": "Dana screens the DE sources"}

    moved = answer(
        web.client.post(f"/v1/items/{created['id']}:move", headers=bearer("ana"), json=give), "moveItem", 200
    )

    assert moved["item"]["assignee"]["member"]["id"] == encode("mbr", DANA)
    [entry] = web.harness.entries("item.assigned")[-1:]
    assert (entry.payload["from_member"], entry.payload["to_member"], entry.payload["via"]) == (
        str(BEN),
        str(DANA),
        "board",
    )
    assert entry.attribution.member_id == ANA
    assert sorted(web.harness.inbox.summaries[told:]) == sorted(
        [
            ((DANA,), "assignment", f"{created['id']} assigned to you by Ana"),
            ((BEN,), "assignment", f"{created['id']} is no longer yours, changed by Ana"),
        ]
    )
    assert sorted(web.harness.inbox.reasons[-2:]) == sorted(
        [((m,), "Dana screens the DE sources", ANA) for m in (DANA, BEN)]
    )
