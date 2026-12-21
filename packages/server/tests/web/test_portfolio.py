"""Projects, sources, grants, the note, policies, delivery policies, operations and initiatives over HTTP: commands
and queries on pyfly's buses, every answer validated against contracts/openapi.yaml, versioned writes with
If-Match, and the portfolio's rules (team leads, maintainers, the admin's step-up, overlapping prefixes) as the
contract's problems."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient
from pyfly.testing.client import TestResponse

from baton_protocol.ids import encode
from baton_server.portfolio.adapters.web.controller import PortfolioController
from baton_server.portfolio.application import handlers
from baton_server.portfolio.application.bodies import PortfolioBodies
from baton_server.portfolio.application.services import PortfolioService
from baton_server.shared.kernel.principal import OrgRole
from baton_server.shared.kernel.references import References
from packages.server.tests.unit.portfolio.test_portfolio_services import (
    ANA,
    BEN,
    CARL,
    PAYMENTS_TEAM,
    REASON,
    ROOT,
    WEB_TEAM,
    Harness,
    principal,
)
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
    "root": principal(ROOT, role=OrgRole.ADMIN, step_up=True),
}


@dataclass
class Web:
    client: PyFlyTestClient
    harness: Harness


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    harness = Harness()
    references = FakeReferences()
    for member, name in ((ANA, "Ana"), (BEN, "Ben"), (CARL, "Carl"), (ROOT, "Root")):
        references.person(member, name)
    overrides = {PortfolioService: harness.service, References: references}
    async with web_client(
        PortfolioController, PortfolioBodies, *HANDLERS, callers=CALLERS, overrides=overrides
    ) as client:
        yield Web(client, harness)


def register(web: Web, who: str = "ana", key: str = "acme/payments", **body: Any) -> TestResponse:
    sent = {"key": key, "name": key.split("/")[-1], "team": encode("team", PAYMENTS_TEAM), **body}
    return web.client.post("/v1/projects", headers=bearer(who), json=sent)


def test_a_lead_registers_a_project_and_reads_it_with_its_etag(web: Web) -> None:
    created = answer(register(web, tags=["billing"]), "createProject", 201)
    assert (created["key"], created["team"]["name"], created["your_role"]) == (
        "acme/payments",
        "Payments",
        "maintainer",
    )
    read = web.client.get(f"/v1/projects/{created['id']}", headers=bearer("ben"))
    assert answer(read, "getProject", 200)["your_role"] == "contributor"
    assert read.headers["etag"] == '"1"'
    listed = answer(web.client.get("/v1/projects?tag=billing", headers=bearer("carl")), "listProjects", 200)
    assert [p["id"] for p in listed["items"]] == [created["id"]]
    resolved = answer(
        web.client.get("/v1/projects:resolve?key=acme/payments", headers=bearer("ben")), "resolveProject", 200
    )
    assert (resolved["project"]["id"], resolved["coordinated"]) == (created["id"], True)


def test_a_member_who_does_not_lead_the_team_cannot_register_its_project(web: Web) -> None:
    refused = register(web, "ben")
    assert answer(refused, "createProject", 403)["slug"] == "forbidden"


def test_an_update_needs_its_version_and_archiving_closes_the_project(web: Web) -> None:
    created = answer(register(web), "createProject", 201)
    path = f"/v1/projects/{created['id']}"
    missing = web.client.patch(path, headers=bearer("ana"), json={"status": "paused"})
    assert answer(missing, "updateProject", 428)["slug"] == "precondition-required"
    changed = web.client.patch(
        path, headers=bearer("ana", **{"If-Match": '"1"'}), json={"status": "paused", "milestone": "Q1 close"}
    )
    body = answer(changed, "updateProject", 200)
    assert (body["status"], body["milestone"], changed.headers["etag"]) == ("paused", "Q1 close", '"2"')
    archived = answer(web.client.post(f"{path}:archive", headers=bearer("ana")), "archiveProject", 200)
    assert archived["status"] == "archived"
    again = answer(web.client.post(f"{path}:unarchive", headers=bearer("ana")), "unarchiveProject", 200)
    assert again["status"] != "archived"


def test_sources_bind_once_per_prefix_and_unbind(web: Web) -> None:
    created = answer(register(web), "createProject", 201)
    path = f"/v1/projects/{created['id']}/sources"
    sent = {"url": "https://github.com/acme/mono", "kind": "git", "path_prefix": "services"}
    bound = answer(web.client.post(path, headers=bearer("ana"), json=sent), "bindSource", 201)
    assert (bound["path_prefix"], bound["source"]["kind"]) == ("services", "git")
    overlapping = web.client.post(path, headers=bearer("ana"), json={**sent, "path_prefix": "services/pay"})
    assert answer(overlapping, "bindSource", 409)["slug"] == "binding-overlap"
    folder = web.client.post(path, headers=bearer("ana"), json={**sent, "kind": "folder"})
    assert answer(folder, "bindSource", 422)["errors"] == [{"pointer": "/kind", "message": "not supported yet"}]
    assert [b["id"] for b in answer(web.client.get(path, headers=bearer("ben")), "listBindings", 200)] == [bound["id"]]
    removed = web.client.delete(f"{path}/{bound['id']}", headers=bearer("ana"))
    assert answer(removed, "unbindSource", 204) is None


def test_a_grant_gives_an_outsider_a_role_and_is_removed(web: Web) -> None:
    created = answer(register(web, visibility="team"), "createProject", 201)
    path = f"/v1/projects/{created['id']}/grants/{encode('mbr', CARL)}"
    hidden = web.client.get(f"/v1/projects/{created['id']}", headers=bearer("carl"))
    assert answer(hidden, "getProject", 404)["slug"] == "not-found"
    granted = web.client.put(path, headers=bearer("ana"), json={"role": "contributor", "reason": REASON})
    assert answer(granted, "putProjectGrant", 200)["member"]["display_name"] == "Carl"
    grants = answer(
        web.client.get(f"/v1/projects/{created['id']}/grants", headers=bearer("ana")), "listProjectGrants", 200
    )
    assert [g["member"]["id"] for g in grants] == [encode("mbr", CARL)]
    assert answer(web.client.delete(path, headers=bearer("ana")), "deleteProjectGrant", 204) is None


def test_the_note_keeps_each_sections_writer_and_version(web: Web) -> None:
    created = answer(register(web), "createProject", 201)
    path = f"/v1/projects/{created['id']}/note/sections/current_state"
    written = web.client.put(path, headers=bearer("ben"), json={"text": "Export in review", "reason": "standup"})
    section = answer(written, "updateNoteSection", 200)
    assert (section["version"], section["updated_by"]["member"]["display_name"]) == (1, "Ben")
    assert section["updated_by"]["trust"] == "console"
    stale = web.client.put(
        path, headers=bearer("ana", **{"If-Match": '"5"'}), json={"text": "Done", "reason": "standup"}
    )
    assert answer(stale, "updateNoteSection", 412)["slug"] == "stale-version"
    revised = web.client.put(
        path, headers=bearer("ana", **{"If-Match": '"1"'}), json={"text": "Export merged", "reason": "standup"}
    )
    body = answer(revised, "updateNoteSection", 200)
    assert (body["version"], body["updated_by"]["member"]["display_name"]) == (2, "Ana")
    note = answer(web.client.get(f"/v1/projects/{created['id']}/note", headers=bearer("ana")), "getNote", 200)
    assert [s["section"] for s in note["sections"]] == ["current_state"]


def test_a_maintainer_overrides_the_policy_and_an_admin_changes_the_defaults(web: Web) -> None:
    created = answer(register(web), "createProject", 201)
    path = f"/v1/projects/{created['id']}/policy"
    policy = answer(web.client.get(path, headers=bearer("ben")), "getProjectPolicy", 200)
    put = {"document": {"enforcement": "enforce"}, "reason": REASON}
    changed = web.client.put(path, headers=bearer("ana", **{"If-Match": f'"{policy["version"]}"'}), json=put)
    body = answer(changed, "putProjectPolicy", 200)
    assert (body["effective"]["enforcement"], body["overrides"]) == ("enforce", ["enforcement"])
    assert body["created_by"]["member"]["display_name"] == "Ana"
    refused = web.client.put(path, headers=bearer("ben", **{"If-Match": '"2"'}), json=put)
    assert answer(refused, "putProjectPolicy", 403)["slug"] == "forbidden"
    versions = answer(web.client.get(f"{path}/versions", headers=bearer("ben")), "listPolicyVersions", 200)
    assert versions["items"][0]["version"] == 2
    defaults = answer(web.client.get("/v1/policy-defaults", headers=bearer("ben")), "getPolicyDefaults", 200)
    root = web.client.put(
        "/v1/policy-defaults",
        headers=bearer("root", **{"If-Match": f'"{defaults["version"]}"'}),
        json={"document": {**defaults["document"], "lock_hours": 12}, "reason": REASON},
    )
    assert answer(root, "putPolicyDefaults", 200)["document"]["lock_hours"] == 12
    member = web.client.put("/v1/policy-defaults", headers=bearer("ana"), json={"document": {}, "reason": REASON})
    assert answer(member, "putPolicyDefaults", 403)["slug"] == "forbidden"


def test_a_delivery_policy_keeps_its_versions_and_digest(web: Web) -> None:
    created = answer(register(web), "createProject", 201)
    path = f"/v1/projects/{created['id']}/delivery-policy"
    put = {"document": {"versioning": "calver", "changelog": True}, "reason": REASON}
    first = answer(web.client.put(path, headers=bearer("ana"), json=put), "putDeliveryPolicy", 200)
    read = web.client.get(path, headers=bearer("ben"))
    assert answer(read, "getDeliveryPolicy", 200)["sha256"] == first["sha256"]
    assert read.headers["etag"] == f'"{first["version"]}"'


def test_an_operation_report_lands_and_answers_204(web: Web) -> None:
    created = answer(register(web), "createProject", 201)
    sent = {"kind": "deploy", "target": "production", "project": created["id"]}
    assert answer(web.client.post("/v1/operations", headers=bearer("ana"), json=sent), "reportOperation", 204) is None


def test_an_initiative_spans_projects_with_workstreams_contracts_and_risks(web: Web) -> None:
    payments = answer(register(web), "createProject", 201)
    web_project = answer(register(web, "carl", "acme/web", team=encode("team", WEB_TEAM)), "createProject", 201)
    sent = {"slug": "checkout", "name": "Checkout", "projects": [payments["id"]], "goal": "One checkout"}
    created = answer(web.client.post("/v1/initiatives", headers=bearer("ana"), json=sent), "createInitiative", 201)
    path = f"/v1/initiatives/{created['id']}"
    assert [w["project"]["key"] for w in created["workstreams"]] == ["acme/payments"]
    grant = f"/v1/projects/{payments['id']}/grants/{encode('mbr', CARL)}"
    answer(
        web.client.put(grant, headers=bearer("ana"), json={"role": "contributor", "reason": REASON}),
        "putProjectGrant",
        200,
    )
    joined = web.client.post(
        f"{path}/projects", headers=bearer("carl"), json={"project": web_project["id"], "reason": REASON}
    )
    assert answer(joined, "joinInitiative", 201)["project"]["key"] == "acme/web"
    stream = web.client.put(
        f"{path}/workstreams/{payments['id']}",
        headers=bearer("ana", **{"If-Match": '"1"'}),
        json={"state": "blocked", "owner": encode("mbr", BEN), "next_step": "Wait for the API"},
    )
    assert answer(stream, "putWorkstream", 200)["owner"]["display_name"] == "Ben"
    contract = {"kind": "api", "name": "Payments API", "version_label": "v2", "owner_project": payments["id"]}
    made = answer(
        web.client.post(f"{path}/contracts", headers=bearer("ana"), json=contract), "createInitiativeContract", 201
    )
    changed = web.client.put(
        f"{path}/contracts/{made['id']}",
        headers=bearer("ana", **{"If-Match": '"1"'}),
        json={**contract, "version_label": "v3"},
    )
    assert answer(changed, "updateInitiativeContract", 200)["version_label"] == "v3"
    risk = {"title": "Card network delay", "likelihood": "medium", "impact": "high"}
    raised = answer(web.client.post(f"{path}/risks", headers=bearer("ana"), json=risk), "createRisk", 201)
    closed = web.client.put(
        f"{path}/risks/{raised['id']}", headers=bearer("ana", **{"If-Match": '"1"'}), json={**risk, "status": "closed"}
    )
    assert answer(closed, "updateRisk", 200)["status"] == "closed"
    updated = web.client.patch(
        path, headers=bearer("ana", **{"If-Match": '"1"'}), json={"name": "Checkout v2", "reason": REASON}
    )
    assert answer(updated, "updateInitiative", 200)["name"] == "Checkout v2"
    read = answer(web.client.get(path, headers=bearer("ben")), "getInitiative", 200)
    assert (len(read["contracts"]), len(read["risks"]), len(read["workstreams"])) == (1, 1, 2)
    listed = answer(web.client.get("/v1/initiatives", headers=bearer("ben")), "listInitiatives", 200)
    assert [i["slug"] for i in listed["items"]] == ["checkout"]
    policy = web.client.put(
        f"{path}/delivery-policy", headers=bearer("ana"), json={"document": {"train": True}, "reason": REASON}
    )
    assert answer(policy, "putInitiativeDeliveryPolicy", 200)["scope"]["initiative"] == created["id"]
    assert answer(web.client.get(f"{path}/delivery-policy", headers=bearer("ben")), "getInitiativeDeliveryPolicy", 200)
    left = web.client.delete(f"{path}/projects/{web_project['id']}", headers=bearer("carl"))
    assert answer(left, "leaveInitiative", 204) is None


def test_a_project_of_another_kind_of_id_is_unknown(web: Web) -> None:
    unknown = web.client.get(f"/v1/projects/{encode('ini', uuid.uuid4())}", headers=bearer("ana"))
    assert answer(unknown, "getProject", 404)["slug"] == "not-found"
