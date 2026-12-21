"""Work items, comments, labels, dependencies, plans, search, reconcile and merges over HTTP: commands and queries on
pyfly's buses, every answer validated against contracts/openapi.yaml, versioned writes with If-Match, and the
work rules (transitions, the lock, approvers, cycles) as the contract's problems."""

import dataclasses
import datetime as dt
import hashlib
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient
from pyfly.testing.client import TestResponse

from baton_protocol.ids import encode
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.principal import OrgRole
from baton_server.shared.kernel.references import References
from baton_server.work.adapters.web.controller import WorkController
from baton_server.work.application import handlers
from baton_server.work.application.bodies import WorkBodies
from baton_server.work.application.plans import PlanDeps, PlanService
from baton_server.work.application.ports import WorkItemRepository
from baton_server.work.application.services import WorkService
from packages.server.tests.unit.work.fakes import MemoryPlans, RecordingInbox, RecordingPlanApprovals
from packages.server.tests.unit.work.test_work_services import ANA, BEN, CARL, Harness, principal
from packages.server.tests.web.support import FakeReferences, answer, bearer, web_client

HANDLERS = tuple(
    value
    for name, value in vars(handlers).items()
    if name.endswith("Handler") and isinstance(value, type) and not name.startswith("_")
)
CALLERS = {"ana": principal(ANA), "ben": principal(BEN), "carl": principal(CARL)}
BODY = "# Plan\n\n## R1 Export\n\nThe export streams rows.\n"


@dataclass
class Web:
    client: PyFlyTestClient
    harness: Harness


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    harness = Harness()
    await harness.setup()
    plans = PlanService(
        PlanDeps(
            plans=MemoryPlans(),
            search=harness.search,
            portfolio=PortfolioApi(harness.portfolio),
            directory=harness.directory,
            journal=harness.journal,
            clock=harness.clock,
            inbox=RecordingInbox({"ben": BEN}),
            approvals=RecordingPlanApprovals(),
        )
    )
    references = FakeReferences()
    for member, name in ((ANA, "Ana"), (BEN, "Ben"), (CARL, "Carl")):
        references.person(member, name)
    overrides = {
        WorkService: harness.service,
        PlanService: plans,
        WorkItemRepository: harness.items,
        References: references,
        DatabaseClock: harness.clock,
    }
    async with web_client(WorkController, WorkBodies, *HANDLERS, callers=CALLERS, overrides=overrides) as client:
        yield Web(client, harness)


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
    created = answer(create(web), "createItem", 201)
    path = f"/v1/items/{created['id']}/transitions"
    refused = web.client.post(path, headers=bearer("ben"), json={"event": "submit"})
    assert answer(refused, "transitionItem", 409)["slug"] == "transition-not-allowed"
    canceled = web.client.post(path, headers=bearer("ben"), json={"event": "cancel", "reason": "not needed now"})
    assert answer(canceled, "transitionItem", 200)["state"] == "canceled"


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


def test_a_maintainer_delegates_an_item_with_a_reason(web: Web) -> None:
    created = answer(create(web), "createItem", 201)
    sent = {"to": encode("mbr", CARL), "reason": "Carl owns the exports now"}
    delegated = web.client.post(f"/v1/items/{created['id']}:delegate", headers=bearer("ana"), json=sent)
    assert answer(delegated, "delegateItem", 200)["assignee"]["member"]["id"] == encode("mbr", CARL)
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
