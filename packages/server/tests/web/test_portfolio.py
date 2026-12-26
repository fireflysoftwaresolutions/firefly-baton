"""Projects, sources, grants, the note, policies, delivery policies, operations and initiatives over HTTP: commands
and queries on pyfly's buses, every answer validated against contracts/openapi.yaml, versioned writes with
If-Match, and the portfolio's rules (team leads, maintainers, the admin's step-up, overlapping prefixes) as the
contract's problems."""

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient
from pyfly.testing.client import TestResponse

import baton_server.identity.adapters.web.support  # noqa: F401 - registers the typeid path convertor the routes use
from baton_protocol.ids import encode
from baton_server.journal.application.api import Journal
from baton_server.portfolio.adapters.web.controller import PortfolioController
from baton_server.portfolio.application import handlers
from baton_server.portfolio.application.bodies import PortfolioBodies
from baton_server.portfolio.application.milestones import MilestoneService
from baton_server.portfolio.application.moves import ProjectMoves
from baton_server.portfolio.application.services import PortfolioService
from baton_server.portfolio.application.sources import SourceService
from baton_server.shared.kernel.principal import OrgRole
from baton_server.shared.kernel.references import References
from baton_server.shared.web.as_of import ReadPositionFilter, StateReads
from packages.server.tests.unit.portfolio.fakes import MemoryMilestones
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
from packages.server.tests.unit.portfolio.test_portfolio_sources import LIBRARY, Sources
from packages.server.tests.unit.portfolio.test_project_moves import Sources as HandOverWork
from packages.server.tests.unit.work.fakes import MemoryPositions
from packages.server.tests.web.support import FakeReferences, answer, bearer, web_client

RETRIEVED = "2026-12-01T09:00:00.000000Z"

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
    "ana-fresh": principal(ANA, step_up=True),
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
    milestones = MilestoneService(
        harness.projects, harness.service.access, harness.journal, harness.clock, milestones=MemoryMilestones()
    )
    overrides = {
        PortfolioService: harness.service,
        SourceService: Sources(harness).service,
        MilestoneService: milestones,
        References: references,
        StateReads: StateReads(Journal(harness.memory, harness.clock, positions=MemoryPositions())),
        ProjectMoves: ProjectMoves(harness.service, HandOverWork()),
    }
    beans = (PortfolioController, PortfolioBodies, *HANDLERS, ReadPositionFilter)  # the guard refuses as_of (D850)
    async with web_client(*beans, callers=CALLERS, overrides=overrides) as client:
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


def test_a_project_created_with_no_team_is_refused_at_team(web: Web) -> None:
    """AC-139 (in part: no team, at the web layer): a project needs its one owning team, named at create."""
    no_team = web.client.post("/v1/projects", headers=bearer("ana"), json={"key": "acme/payments", "name": "Payments"})
    assert answer(no_team, "createProject", 422)["errors"] == [{"pointer": "/team", "message": "Field required"}]
    listed = answer(web.client.get("/v1/projects", headers=bearer("ana")), "listProjects", 200)
    assert listed["items"] == []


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
    unexplained = web.client.post(f"{path}:archive", headers=bearer("ana"))
    assert answer(unexplained, "archiveProject", 422)["slug"] == "reason-required"
    why = {"reason": "the study is published and nothing is left open"}
    archived = answer(web.client.post(f"{path}:archive", headers=bearer("ana"), json=why), "archiveProject", 200)
    assert archived["status"] == "archived"
    again = web.client.post(f"{path}:unarchive", headers=bearer("ana"), json=why)
    assert answer(again, "unarchiveProject", 200)["status"] == "paused"


def test_sources_bind_once_per_prefix_and_unbind(web: Web) -> None:
    """AC-470: A source is split between projects only by disjoint prefixes."""
    created = answer(register(web), "createProject", 201)
    path = f"/v1/projects/{created['id']}/sources"
    sent = {"url": "https://github.com/acme/mono", "kind": "git", "path_prefix": "services"}
    bound = answer(web.client.post(path, headers=bearer("ana"), json=sent), "bindSource", 201)
    assert (bound["path_prefix"], bound["source"]["kind"]) == ("services", "git")
    overlapping = web.client.post(path, headers=bearer("ana"), json={**sent, "path_prefix": "services/pay"})
    refused = answer(overlapping, "bindSource", 409)
    assert (refused["slug"], refused["detail"]) == (
        "binding-overlap",
        "The source already has a binding whose path prefix overlaps this one; prefixes of one source are disjoint.",
    )
    folder = web.client.post(path, headers=bearer("ana"), json={**sent, "kind": "folder"})
    assert answer(folder, "bindSource", 422)["errors"] == [
        {"pointer": "/url", "message": "not a urn:baton:folder name"}
    ]
    assert [b["id"] for b in answer(web.client.get(path, headers=bearer("ben")), "listBindings", 200)] == [bound["id"]]
    removed = web.client.delete(f"{path}/{bound['id']}", headers=bearer("ana"))
    assert answer(removed, "unbindSource", 204) is None


def test_a_document_library_a_research_corpus_and_a_dataset_bind_with_their_settings(web: Web) -> None:
    created = answer(register(web), "createProject", 201)
    path = f"/v1/projects/{created['id']}/sources"
    library = {"url": LIBRARY, "kind": "documents"}
    bound = answer(web.client.post(path, headers=bearer("ana"), json=library), "bindSource", 201)["source"]
    assert (bound["provider"], bound["path_case"], bound["corpus_version"]) == ("sharepoint", "insensitive", None)
    corpus = {"url": "urn:baton:corpus:vendor-studies", "kind": "corpus", "name": "Vendor studies"}
    bound = answer(web.client.post(path, headers=bearer("ana"), json=corpus), "bindSource", 201)["source"]
    assert (bound["display_url"], bound["corpus_version"], bound["provider"]) == ("Vendor studies", 1, "other")
    secret = {"url": "https://acme.sharepoint.com/sites/x?sig=abc", "kind": "documents"}
    refused = web.client.post(path, headers=bearer("ana"), json=secret)
    assert answer(refused, "bindSource", 422)["slug"] == "credentials-in-address"


def test_a_dataset_address_with_a_password_is_refused_and_no_source_answer_entry_or_log_line_holds_it(
    web: Web, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-205 (R42.5): Ana adds the dataset source ``postgresql://ana:s3cret@db.acme.example/sales/public.orders``; it
    is refused with 422 naming the user information, and no source, answer, journal entry or log line holds the
    password."""
    created = answer(register(web), "createProject", 201)
    path = f"/v1/projects/{created['id']}/sources"
    sent = {"url": "postgresql://ana:s3cret@db.acme.example/sales/public.orders", "kind": "dataset"}

    refused = web.client.post(path, headers=bearer("ana"), json=sent)

    problem = answer(refused, "bindSource", 422)
    assert (problem["slug"], problem["errors"]) == (
        "credentials-in-address",
        [{"pointer": "/url", "message": "password"}],
    )
    assert web.harness.sources.rows == {}
    entries = [entry for chain in web.harness.memory.entries_by_chain.values() for entry in chain]
    captured = capsys.readouterr()
    written = [refused.body.decode(), repr(entries), caplog.text, captured.out, captured.err]
    assert [text for text in written if "s3cret" in text] == []


def corpus_of(web: Web) -> str:
    created = answer(register(web), "createProject", 201)
    sent = {"url": "urn:baton:corpus:vendor-studies", "kind": "corpus", "name": "Vendor studies"}
    bound = web.client.post(f"/v1/projects/{created['id']}/sources", headers=bearer("ana"), json=sent)
    return answer(bound, "bindSource", 201)["source"]["id"]


def test_a_research_corpus_keeps_every_version_of_its_list(web: Web) -> None:
    source = corpus_of(web)
    path = f"/v1/sources/{source}/corpus-entries"
    sent = {"uri": "https://example.org/vendor-a.pdf", "title": "Vendor A annual review", "retrieved_at": RETRIEVED}
    added = answer(web.client.post(path, headers=bearer("ben"), json=sent), "addCorpusEntry", 201)
    assert (added["added_in_version"], added["removed_in_version"], added["added_by"]["member"]["display_name"]) == (
        2,
        None,
        "Ben",
    )
    removed = web.client.delete(f"{path}/{added['id']}", headers=bearer("ben"))
    assert answer(removed, "removeCorpusEntry", 204) is None
    now = answer(web.client.get(path, headers=bearer("carl")), "listCorpusEntries", 200)
    assert (now["corpus_version"], now["items"]) == (3, [])
    then = answer(web.client.get(f"{path}?corpus_version=2", headers=bearer("carl")), "listCorpusEntries", 200)
    assert [item["id"] for item in then["items"]] == [added["id"]]
    both = web.client.post(path, headers=bearer("ben"), json={**sent, "result": encode("res", uuid.uuid4())})
    assert answer(both, "addCorpusEntry", 422)["errors"] == [
        {"pointer": "/uri", "message": "exactly one of uri and result"}
    ]


def test_a_library_learns_a_uri_and_provider_id_pair_and_refuses_a_contradiction(web: Web) -> None:
    created = answer(register(web), "createProject", 201)
    bound = web.client.post(
        f"/v1/projects/{created['id']}/sources", headers=bearer("ana"), json={"url": LIBRARY, "kind": "documents"}
    )
    path = f"/v1/sources/{answer(bound, 'bindSource', 201)['source']['id']}/document-aliases"
    sent = {"uri": f"{LIBRARY}/Q4/Report.docx", "provider_id": "sharepoint:b!x!01A"}
    learned = answer(web.client.post(path, headers=bearer("ben"), json=sent), "reportDocumentAlias", 201)
    assert (learned["provider_id"], learned["reported_by"]["member"]["display_name"]) == ("sharepoint:b!x!01A", "Ben")
    conflict = web.client.post(path, headers=bearer("ben"), json={**sent, "provider_id": "sharepoint:b!x!02B"})
    assert answer(conflict, "reportDocumentAlias", 409)["slug"] == "alias-conflict"
    listed = answer(web.client.get(path, headers=bearer("carl")), "listDocumentAliases", 200)
    assert [item["id"] for item in listed["items"]] == [learned["id"]]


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


def test_a_viewer_grant_answers_its_reason_and_a_revoke_needs_one_and_can_keep_the_viewer(web: Web) -> None:
    created = answer(register(web, visibility="team"), "createProject", 201)
    path = f"/v1/projects/{created['id']}/grants/{encode('mbr', CARL)}"
    viewer = answer(
        web.client.put(path, headers=bearer("ana"), json={"role": "viewer", "reason": REASON}), "putProjectGrant", 200
    )
    assert (viewer["role"], viewer["reason"]["text"], viewer["reason"]["author"]["display_name"]) == (
        "viewer",
        REASON,
        "Ana",
    )
    seen = answer(web.client.get(f"/v1/projects/{created['id']}", headers=bearer("carl")), "getProject", 200)
    assert seen["your_role"] == "viewer"
    web.client.put(path, headers=bearer("ana"), json={"role": "contributor", "reason": REASON})
    preview = web.client.get(f"{path}:revoke-preview", headers=bearer("ana"))
    assert answer(preview, "previewProjectGrantRevoke", 200) == {"people": []}
    assert "baton-journal-position" in preview.headers
    past = web.client.get(f"{path}:revoke-preview?as_of=1", headers=bearer("ana"))
    assert answer(past, "previewProjectGrantRevoke", 422)["slug"] == "validation"
    refused = web.client.get(f"{path}:revoke-preview", headers=bearer("ben"))
    assert answer(refused, "previewProjectGrantRevoke", 403)["slug"] == "forbidden"
    short = web.client.post(f"{path}:revoke", headers=bearer("ana"), json={"reason": "too short"})
    assert answer(short, "revokeProjectGrant", 422)["slug"] == "reason-required"
    revoked = web.client.post(
        f"{path}:revoke", headers=bearer("ana"), json={"reason": "moved to the web launch", "keep_viewer": True}
    )
    assert answer(revoked, "revokeProjectGrant", 204) is None
    grants = answer(
        web.client.get(f"/v1/projects/{created['id']}/grants", headers=bearer("ana")), "listProjectGrants", 200
    )
    assert [(g["role"], g["reason"]["text"]) for g in grants] == [("viewer", "moved to the web launch")]


def test_the_note_keeps_each_sections_writer_and_version(web: Web) -> None:
    """AC-70 (in part: refusal carries the current text): one note section never loses an update."""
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


def test_two_sections_saved_from_version_7_both_succeed_and_a_later_save_from_7_gets_the_current_text(
    web: Web,
) -> None:
    """AC-70: Two note sections change at once; one section never loses an update."""
    created = answer(register(web), "createProject", 201)
    base = f"/v1/projects/{created['id']}/note/sections"

    def save(who: str, section: str, version: int, text: str) -> TestResponse:
        headers = bearer(who, **({"If-Match": f'"{version}"'} if version else {}))
        return web.client.put(f"{base}/{section}", headers=headers, json={"text": text, "reason": "after the standup"})

    for section in ("current_state", "links"):
        for version in range(7):  # both sections at version 7 when Ana and Ben read the note
            answer(save("ben", section, version, f"{section} as of version {version + 1}"), "updateNoteSection", 200)
    ana = save("ana", "current_state", 7, "Refunds ship Friday")
    ben = save("ben", "links", 7, "https://ci.example/refunds")
    late = save("ben", "current_state", 7, "Refunds ship Monday")

    assert (answer(ana, "updateNoteSection", 200)["version"], answer(ben, "updateNoteSection", 200)["version"]) == (
        8,
        8,
    )
    refused = answer(late, "updateNoteSection", 412)
    assert (refused["slug"], refused["current"]) == (
        "stale-version",
        {"section": "current_state", "text": "Refunds ship Friday", "version": 8},
    )
    note = answer(web.client.get(f"/v1/projects/{created['id']}/note", headers=bearer("ana")), "getNote", 200)
    assert {s["section"]: s["text"]["text"] for s in note["sections"]} == {
        "current_state": "Refunds ship Friday",
        "links": "https://ci.example/refunds",
    }


def test_the_registry_reads_back_devkits_fields_and_journals_each_change_with_its_reason(web: Web) -> None:
    """AC-86: The project registry holds devkit's fields."""
    created = answer(register(web), "createProject", 201)
    path = f"/v1/projects/{created['id']}"
    changes = [
        ({"status": "blocked"}, "waits for the bank's API keys"),
        ({"priority": "high"}, "the Q1 close depends on it"),
        ({"milestone": "v2.4"}, "ships with the refunds release"),
        ({"due_date": "2027-01-15"}, "the bank's cut-over date"),
        ({"tags": ["payments", "api"]}, "found with the other API work"),
    ]
    for version, (change, reason) in enumerate(changes, start=1):
        sent = web.client.patch(
            path, headers=bearer("ana", **{"If-Match": f'"{version}"'}), json={**change, "reason": reason}
        )
        answer(sent, "updateProject", 200)

    read = answer(web.client.get(path, headers=bearer("ben")), "getProject", 200)
    assert {key: read[key] for key in ("status", "priority", "milestone", "due_date", "tags")} == {
        "status": "blocked",
        "priority": "high",
        "milestone": "v2.4",
        "due_date": "2027-01-15",
        "tags": ["payments", "api"],
    }
    entries = [
        e for chain in web.harness.memory.entries_by_chain.values() for e in chain if e.type == "project.changed"
    ]
    journaled = [
        (entry.payload["changed"], [web.harness.memory.texts[text_id].body for _, text_id, _ in entry.text_refs])
        for entry in entries
    ]
    assert journaled == [(list(change), [reason]) for change, reason in changes]


def test_a_maintainer_overrides_the_policy_and_an_admin_changes_the_defaults(web: Web) -> None:
    created = answer(register(web), "createProject", 201)
    path = f"/v1/projects/{created['id']}/policy"
    policy = answer(web.client.get(path, headers=bearer("ben")), "getProjectPolicy", 200)
    put = {"document": {"enforcement": "enforce"}, "reason": REASON}
    stale = web.client.put(path, headers=bearer("ana", **{"If-Match": f'"{policy["version"]}"'}), json=put)
    assert answer(stale, "putProjectPolicy", 403)["slug"] == "recent-sign-in-required"
    changed = web.client.put(path, headers=bearer("ana-fresh", **{"If-Match": f'"{policy["version"]}"'}), json=put)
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
    """AC-153 (in part: invalid JSON 422): A delivery policy is a versioned document."""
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


def test_a_project_names_its_team_leads_its_next_milestone_and_its_archive(web: Web) -> None:
    created = answer(register(web), "createProject", 201)
    assert [lead["id"] for lead in created["team_leads"]] == [encode("mbr", ANA)]
    assert (created["next_milestone"], created["archived"]) == (None, None)
    path = f"/v1/projects/{created['id']}"
    for name, due in (("Q2 close", "2027-06-30"), ("Q1 close", "2027-03-31")):
        sent = {"name": name, "due_date": due}
        answer(web.client.post(f"{path}/milestones", headers=bearer("ana"), json=sent), "createMilestone", 201)
    read = answer(web.client.get(path, headers=bearer("ben")), "getProject", 200)
    assert (read["next_milestone"]["name"], read["milestone"]) == ("Q1 close", "Q1 close")
    why = {"reason": "the study is published and nothing is left open"}
    archived = answer(web.client.post(f"{path}:archive", headers=bearer("ana"), json=why), "archiveProject", 200)
    record = archived["archived"]
    assert (record["from_status"], record["reason"]["text"], record["by"]["member"]["id"]) == (
        "active",
        why["reason"],
        encode("mbr", ANA),
    )
    back = answer(web.client.post(f"{path}:unarchive", headers=bearer("ana"), json=why), "unarchiveProject", 200)
    assert back["archived"] is None


def test_a_project_move_is_previewed_with_the_open_work_of_who_leaves(web: Web) -> None:
    created = answer(register(web), "createProject", 201)
    path = f"/v1/projects/{created['id']}:move-preview?team={encode('team', WEB_TEAM)}"
    refused = web.client.get(path, headers=bearer("ana"))
    assert answer(refused, "previewProjectMove", 403)["slug"] == "forbidden"
    preview = answer(web.client.get(path, headers=bearer("root")), "previewProjectMove", 200)
    assert [(p["member"]["display_name"], p["items"], p["running_steps"]) for p in preview["people"]] == [
        ("Ana", [], []),
        ("Ben", ["T-ihu5cyodam76"], [encode("stp", uuid.UUID(int=13))]),
    ]
    assert web.client.get(path, headers=bearer("root")).headers["baton-journal-position"] == "9"


def test_the_deprecated_milestone_of_an_update_finds_or_creates_the_open_milestone_of_that_name(web: Web) -> None:
    """ADR 0045 decision 4: ``ProjectUpdate.milestone`` names a milestone record, so v1 clients and the milestone
    operations see the same one; the same name again, spaced differently, finds it rather than adding another."""
    created = answer(register(web), "createProject", 201)
    path = f"/v1/projects/{created['id']}"
    for version, name in ((1, "Q1 close"), (2, "Q1  close")):
        changed = web.client.patch(
            path, headers=bearer("ana", **{"If-Match": f'"{version}"'}), json={"milestone": name}
        )
        assert answer(changed, "updateProject", 200)["next_milestone"]["name"] == "Q1 close"
    listed = answer(web.client.get(f"{path}/milestones", headers=bearer("ben")), "listMilestones", 200)
    assert [(m["name"], m["state"]) for m in listed["items"]] == [("Q1 close", "open")]
    too_long = web.client.patch(path, headers=bearer("ana", **{"If-Match": '"3"'}), json={"milestone": "Q" * 101})
    assert [e["pointer"] for e in answer(too_long, "updateProject", 422)["errors"]] == ["/milestone"]


def test_milestones_are_created_read_listed_changed_and_closed_over_http(web: Web) -> None:
    project = answer(register(web), "createProject", 201)
    path = f"/v1/projects/{project['id']}/milestones"
    created = answer(
        web.client.post(path, headers=bearer("ana"), json={"name": "Q1 close", "due_date": "2027-03-31"}),
        "createMilestone",
        201,
    )
    assert (created["name"], created["state"], created["items_total"]) == ("Q1 close", "open", 0)
    listed = answer(web.client.get(path, headers=bearer("ben")), "listMilestones", 200)
    assert [m["id"] for m in listed["items"]] == [created["id"]]
    one = f"/v1/milestones/{created['id']}"
    read = web.client.get(one, headers=bearer("ben"))
    assert answer(read, "getMilestone", 200)["project"]["key"] == "acme/payments"
    changed = web.client.patch(one, headers=bearer("ana", **{"If-Match": '"1"'}), json={"name": "Q1 books"})
    assert answer(changed, "updateMilestone", 200)["name"] == "Q1 books"
    closed = web.client.post(f"{one}/transitions", headers=bearer("ana"), json={"event": "close", "base_version": 2})
    assert answer(closed, "transitionMilestone", 200)["state"] == "done"


@pytest.mark.parametrize(
    "sent", ["2026-12-23T19:19:43Z", "2026-12-23T21:19:43+02:00"], ids=["whole-seconds-in-utc", "another-offset"]
)
def test_a_corpus_entry_takes_its_retrieval_time_in_any_rfc_3339_form_with_an_offset_and_answers_it_in_utc(
    web: Web, sent: str
) -> None:
    path = f"/v1/sources/{corpus_of(web)}/corpus-entries"
    entry = {"uri": "https://example.org/vendor-a.pdf", "title": "Vendor A annual review", "retrieved_at": sent}
    added = answer(web.client.post(path, headers=bearer("ben"), json=entry), "addCorpusEntry", 201)
    assert added["retrieved_at"] == "2026-12-23T19:19:43.000000Z"


def test_a_corpus_entry_without_an_offset_on_its_retrieval_time_answers_422(web: Web) -> None:
    path = f"/v1/sources/{corpus_of(web)}/corpus-entries"
    entry = {"uri": "https://example.org/vendor-a.pdf", "title": "Vendor A annual review"}
    entry["retrieved_at"] = "2026-12-23T19:19:43"
    problem = answer(web.client.post(path, headers=bearer("ben"), json=entry), "addCorpusEntry", 422)
    assert (problem["slug"], [error["pointer"] for error in problem["errors"]]) == ("validation", ["/retrieved_at"])


@pytest.mark.parametrize(
    "sent", ["2026-12-23T19:19:43Z", "2026-12-23T21:19:43+02:00"], ids=["whole-seconds-in-utc", "another-offset"]
)
def test_an_operation_report_takes_its_time_in_any_rfc_3339_form_with_an_offset_and_journals_it_in_utc(
    web: Web, sent: str
) -> None:
    created = answer(register(web), "createProject", 201)
    report = {"kind": "deploy", "target": "production", "project": created["id"], "at": sent}
    assert answer(web.client.post("/v1/operations", headers=bearer("ana"), json=report), "reportOperation", 204) is None
    (entry,) = web.harness.entries("operation.reported")
    assert entry.client.time == dt.datetime(2026, 12, 23, 19, 19, 43, tzinfo=dt.UTC)


def test_an_operation_report_without_an_offset_on_its_time_answers_422(web: Web) -> None:
    created = answer(register(web), "createProject", 201)
    report = {"kind": "deploy", "project": created["id"], "at": "2026-12-23T19:19:43"}
    problem = answer(web.client.post("/v1/operations", headers=bearer("ana"), json=report), "reportOperation", 422)
    assert (problem["slug"], [error["pointer"] for error in problem["errors"]]) == ("validation", ["/at"])
