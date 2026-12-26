"""The registry over HTTP: schemas, versions, withdrawal, validation, item types and playbooks on pyfly's buses, every
answer validated against contracts/openapi.yaml, the step-up rule on publication and the 422 problems of ADR 0033."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import encode
from baton_server.journal.application.api import Journal
from baton_server.registry.adapters.web.controller import RegistryController
from baton_server.registry.application import handlers
from baton_server.registry.application.bodies import RegistryBodies
from baton_server.registry.application.services import BuiltInCatalog, RegistryService
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.principal import OrgRole
from baton_server.shared.kernel.references import References
from baton_server.shared.web.as_of import StateReads
from packages.server.tests.unit.coordination.fakes import MemoryPositions
from packages.server.tests.unit.registry.test_registry_services import (
    ADA,
    MAY,
    REASON,
    Harness,
    catalog,
    memo,
    vendor_review,
)
from packages.server.tests.web.support import FakeReferences, answer, bearer, web_client

__all__ = ["catalog"]  # the session's built-in documents, read once

HANDLERS = tuple(
    value
    for name, value in vars(handlers).items()
    if name.endswith("Handler") and isinstance(value, type) and not name.startswith("_")
)


@dataclass
class Web:
    client: PyFlyTestClient
    harness: Harness


@pytest.fixture
async def web(catalog: BuiltInCatalog) -> AsyncIterator[Web]:
    harness = Harness(catalog)
    await harness.setup()
    references = FakeReferences()
    for member, name in ((ADA, "Ada"), (MAY, "May")):
        references.person(member, name)
    callers = {
        "ada": harness.person(ADA, role=OrgRole.ADMIN),
        "ada-stale": harness.person(ADA, role=OrgRole.ADMIN, fresh=False),
        "may": harness.person(MAY),
        "may-agent": harness.agent_of(MAY),
    }
    reads = StateReads(Journal(harness.memory, harness.clock, positions=MemoryPositions()))
    overrides = {
        RegistryService: harness.service,
        References: references,
        DatabaseClock: harness.clock,
        StateReads: reads,
    }
    async with web_client(
        RegistryController, RegistryBodies, *HANDLERS, callers=callers, overrides=overrides
    ) as client:
        yield Web(client, harness)


def publish(web: Web, who: str, kind: str, name: str, **body: Any) -> Any:
    return web.client.post(
        f"/v1/schemas/{kind}/{name}/versions",
        headers=bearer(who, **{"Idempotency-Key": body.pop("key", "k1")}),
        json=body,
    )


def test_listing_schemas_pages_the_built_ins_without_their_documents(web: Web) -> None:
    page = answer(
        web.client.get("/v1/schemas?kind=item-type&namespace=baton&limit=3", headers=bearer("may")), "listSchemas", 200
    )
    assert [item["ref"] for item in page["items"]] == [
        "baton:item-type/analysis@1",
        "baton:item-type/bug@1",
        "baton:item-type/data@1",
    ]
    assert all("document" not in item for item in page["items"])
    assert page["next_cursor"] is not None


def test_a_version_reads_whole_or_as_the_document_alone(web: Web) -> None:
    path = "/v1/schemas/result-kind/finding/versions/1?namespace=baton"
    body = answer(web.client.get(path, headers=bearer("may")), "getSchemaVersion", 200)
    assert (body["ref"], body["meta"], body["document"]["key"]) == (
        "baton:result-kind/finding@1",
        "baton:meta/result-kind@1",
        "finding",
    )
    alone = web.client.get(path, headers=bearer("may", Accept="application/schema+json"))
    assert alone.headers["content-type"].startswith("application/schema+json")
    assert alone.json()["ref"] == "baton:result-kind/finding@1"
    assert answer(
        web.client.get("/v1/schemas/result-kind/finding/versions/9?namespace=baton", headers=bearer("may")),
        "getSchemaVersion",
        404,
    )


def test_an_admin_publishes_then_withdraws_a_version_in_favor_of_its_fix(web: Web) -> None:
    first = answer(
        publish(web, "ada", "result-kind", "memo", document=memo(), reason=REASON), "publishSchemaVersion", 201
    )
    second = answer(
        publish(web, "ada", "result-kind", "memo", document=memo(), reason=REASON, based_on=first["ref"], key="k2"),
        "publishSchemaVersion",
        201,
    )
    assert (first["version"], second["version"], second["published_by"]["display_name"]) == (1, 2, "Ada")
    withdrawn = web.client.post(
        "/v1/schemas/result-kind/memo/versions/1:withdraw",
        headers=bearer("ada", **{"Idempotency-Key": "w1"}),
        json={"fixed_by": second["ref"], "reason": REASON},
    )
    body = answer(withdrawn, "withdrawSchemaVersion", 200)
    assert (body["withdrawn_by"], body["withdraw_reason"]["text"]) == (second["ref"], REASON)
    assert body["withdraw_reason"]["author"]["id"] == encode("mbr", ADA)  # who withdrew it (D436)
    versions = answer(
        web.client.get("/v1/schemas/result-kind/memo/versions", headers=bearer("may")), "listSchemaVersions", 200
    )
    assert [item["version"] for item in versions["items"]] == [2, 1]


# AC-273: publishing an organization definition with an old sign-in is refused until the console's fresh sign-in.
def test_publishing_without_a_fresh_sign_in_answers_403_recent_sign_in_required(web: Web) -> None:
    stale = publish(web, "ada-stale", "result-kind", "memo", document=memo(), reason=REASON)
    assert answer(stale, "publishSchemaVersion", 403)["slug"] == "recent-sign-in-required"
    project = encode("prj", web.harness.project)
    agent = publish(
        web, "may-agent", "playbook", "vendor-review", document=vendor_review(), reason=REASON, project=project
    )
    assert answer(agent, "publishSchemaVersion", 403)["slug"] == "recent-sign-in-required"
    fresh = publish(
        web, "may", "playbook", "vendor-review", document=vendor_review(), reason=REASON, project=project, key="k3"
    )
    assert answer(fresh, "publishSchemaVersion", 201)["project"] == project


def test_an_invalid_document_answers_422_with_pointers(web: Web) -> None:
    refused = publish(web, "ada", "result-kind", "memo", document=memo(document_like="yes"), reason=REASON)
    assert answer(refused, "publishSchemaVersion", 422)["errors"][0]["pointer"] == "/document/document_like"


def test_validation_answers_each_error_with_its_pointer(web: Web) -> None:
    sent = {"schema": "baton:result-kind/finding@1", "pointer": "/details_schema", "instance": {"statement": ""}}
    body = answer(
        web.client.post("/v1/schemas:validate", headers=bearer("may"), json=sent), "validateAgainstSchema", 200
    )
    assert (body["valid"], [error["pointer"] for error in body["errors"]]) == (False, ["/citations", "/statement"])
    unknown = {"schema": "org:result-kind/nothing@1", "instance": {}}
    refused = web.client.post("/v1/schemas:validate", headers=bearer("may"), json=unknown)
    assert answer(refused, "validateAgainstSchema", 404)["slug"] == "not-found"


def test_item_types_are_listed_created_and_changed_by_an_admin(web: Web) -> None:
    listed = answer(web.client.get("/v1/item-types", headers=bearer("may")), "listItemTypes", 200)
    assert [item["key"] for item in listed][:4] == ["analysis", "bug", "data", "decision"]
    research = answer(web.client.get("/v1/item-types/research", headers=bearer("may")), "getItemType", 200)
    assert (research["prefix"], research["template"], research["procedure"]) == (
        "RS",
        "baton:item-type/research@1",
        "baton:playbook/single-step@1",
    )
    # The template's default done-when criteria, which a new research item starts with.
    assert research["done_when"] == ["Every finding has at least one citation, and every citation passed a fact check."]
    template = {
        "title": "Market brief",
        "description": "A short market brief.",
        "fields": [{"name": "market", "label": "Market", "value_kind": "text", "required": True}],
        "sections": [],
        "done_when": [],
        "required_checks": [],
        "required_approvals": [],
        "result_kinds": [],
        "procedure": "baton:playbook/single-step@1",
    }
    created = web.client.post(
        "/v1/item-types",
        headers=bearer("ada", **{"Idempotency-Key": "t1"}),
        json={"key": "market-brief", "name": "Market brief", "prefix": "MB", "template": template, "reason": REASON},
    )
    assert answer(created, "createItemType", 201)["template"] == "org:item-type/market-brief@1"
    taken = web.client.post(
        "/v1/item-types",
        headers=bearer("ada", **{"Idempotency-Key": "t2"}),
        json={"key": "brief", "name": "Brief", "prefix": "RS", "template": template, "reason": REASON},
    )
    assert answer(taken, "createItemType", 409)["slug"] == "item-type-taken"
    hidden = web.client.patch(
        "/v1/item-types/market-brief",
        headers=bearer("ada", **{"Idempotency-Key": "t3", "If-Match": '"1"'}),
        json={"hidden": True, "reason": REASON},
    )
    assert answer(hidden, "updateItemType", 200)["hidden"] is True
    unconditional = web.client.patch(
        "/v1/item-types/market-brief",
        headers=bearer("ada", **{"Idempotency-Key": "t4"}),
        json={"name": "X", "reason": REASON},
    )
    assert answer(unconditional, "updateItemType", 428)["slug"] == "precondition-required"


def test_playbooks_list_the_newest_versions_and_read_one_with_its_steps(web: Web) -> None:
    page = answer(web.client.get("/v1/playbooks?item_type=research", headers=bearer("may")), "listPlaybooks", 200)
    assert [(item["ref"], item["capabilities"]) for item in page["items"]] == [
        ("baton:playbook/market-research@1", page["items"][0]["capabilities"])
    ]
    assert page["items"][0]["steps"] >= 1
    single = answer(web.client.get("/v1/playbooks/baton/single-step", headers=bearer("may")), "getPlaybook", 200)
    assert (single["summary"]["ref"], single["summary"]["steps"], len(single["digest"])) == (
        "baton:playbook/single-step@1",
        1,
        64,
    )
