"""``/v1/data-requests`` over HTTP: the six operations send their commands and queries on pyfly's buses, every
answer validates against contracts/openapi.yaml, an idempotency key replays the first answer (the link's replay
issues a new link), and the refusals carry the contract's problem slugs."""

import datetime as dt
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from urllib.parse import parse_qs, urlsplit

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import decode, encode
from baton_server.journal.application.api import Journal
from baton_server.privacy.adapters.web.controller import DataRequestController
from baton_server.privacy.application.bodies import DataRequestBodies
from baton_server.privacy.application.handlers import (
    ApproveDataRequestHandler,
    CreateDataRequestHandler,
    CreateDataRequestLinkHandler,
    DownloadDataRequestArtifactHandler,
    GetDataRequestHandler,
    ListDataRequestsHandler,
)
from baton_server.privacy.application.services import DataRequestService
from baton_server.privacy.application.work import DataRequestWork, ExportDue
from baton_server.privacy.domain.references import digest_of
from baton_server.shared.kernel.principal import OrgRole, Scope
from baton_server.shared.web.as_of import StateReads
from packages.server.tests.unit.coordination.fakes import MemoryPositions
from packages.server.tests.unit.privacy.fakes import ORG, MemberRow, World, member, person
from packages.server.tests.unit.shared.clock import START
from packages.server.tests.web.support import FakeReferences, answer, bearer, web_client

BEANS = (
    DataRequestController,
    CreateDataRequestHandler,
    ApproveDataRequestHandler,
    CreateDataRequestLinkHandler,
    DownloadDataRequestArtifactHandler,
    GetDataRequestHandler,
    ListDataRequestsHandler,
)
ADA = person("ada", role=OrgRole.ADMIN, stepped_up=START + dt.timedelta(minutes=10))
CALLERS = {
    "ana": person("ana"),
    "ben": person("ben"),
    "agent": person("ana", token_kind="session"),  # noqa: S106 - a token kind, not a secret
    "ada": ADA,
    "ada-stale": person("ada", role=OrgRole.ADMIN),
    "no-admin-scope": replace(ADA, scopes=frozenset({Scope.READ})),
}


@dataclass
class Web:
    client: PyFlyTestClient
    world: World

    async def completed_export(self) -> str:
        created = self.client.post("/v1/data-requests", json={"kind": "export"}, headers=bearer("ana"))
        request_id = answer(created, "createDataRequest", 201)["id"]
        work = DataRequestWork(
            self.world.requests,
            self.world.people,
            self.world.profiles,
            self.world.source_list(),
            self.world.sweep,
            self.world.notices,
            self.world.journal,
            self.world.clock,
        )
        (stored,) = self.world.requests.rows
        due = await work.process(ORG, stored)
        assert isinstance(due, ExportDue), due
        await work.finish_export(ORG, stored, await work.document(ORG, due.member_id))
        return request_id


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    world = World()
    references = FakeReferences()
    for name, shown in (("ana", "Ana"), ("ben", "Ben"), ("ada", "Ada")):
        references.person(member(name), shown)
    service = DataRequestService(world.requests, world.people, world.notices, world.journal, world.clock)
    reads = StateReads(Journal(world.store, world.clock, positions=MemoryPositions()))
    overrides = {DataRequestService: service, DataRequestBodies: DataRequestBodies(references), StateReads: reads}
    async with web_client(*BEANS, callers=CALLERS, overrides=overrides) as client:
        yield Web(client, world)


def test_an_export_is_created_201_and_a_replay_answers_the_first_one(web: Web) -> None:
    headers = bearer("ana", **{"Idempotency-Key": "dsr-1"})
    first = web.client.post("/v1/data-requests", json={"kind": "export"}, headers=headers)
    created = answer(first, "createDataRequest", 201)
    assert (created["kind"], created["state"], created["member"]["display_name"]) == ("export", "requested", "Ana")
    assert created["due_at"] == "2026-12-21T11:00:00.000000Z"
    again = web.client.post("/v1/data-requests", json={"kind": "export"}, headers=headers)
    assert answer(again, "createDataRequest", 201) == created
    assert again.headers["idempotency-replayed"] == "true"
    assert len(web.world.requests.rows) == 1


def test_a_second_open_export_answers_409_and_another_members_data_403(web: Web) -> None:
    web.client.post("/v1/data-requests", json={"kind": "export"}, headers=bearer("ana"))
    second = web.client.post("/v1/data-requests", json={"kind": "export"}, headers=bearer("ana"))
    assert answer(second, "createDataRequest", 409)["slug"] == "transition-not-allowed"
    other = {"kind": "export", "member": encode("mbr", member("ana"))}
    assert answer(web.client.post("/v1/data-requests", json=other, headers=bearer("ben")), "createDataRequest", 403)


def test_a_malformed_body_answers_422(web: Web) -> None:
    refused = web.client.post("/v1/data-requests", json={"kind": "copy"}, headers=bearer("ana"))
    assert answer(refused, "createDataRequest", 422)["slug"] == "validation"


def test_an_agent_asking_for_an_erasure_answers_person_required(web: Web) -> None:
    refused = web.client.post("/v1/data-requests", json={"kind": "erasure"}, headers=bearer("agent"))
    assert answer(refused, "createDataRequest", 403)["slug"] == "person-required"


def test_the_list_answers_the_callers_own_requests_and_the_admin_everyones(web: Web) -> None:
    web.client.post("/v1/data-requests", json={"kind": "export"}, headers=bearer("ana"))
    web.world.clock.advance(minutes=1)
    web.client.post("/v1/data-requests", json={"kind": "erasure"}, headers=bearer("ben"))
    mine = web.client.get("/v1/data-requests", headers=bearer("ana"))
    assert [item["member"]["display_name"] for item in answer(mine, "listDataRequests", 200)["items"]] == ["Ana"]
    assert mine.headers["baton-journal-position"] == "9"
    everyone = answer(web.client.get("/v1/data-requests?limit=1", headers=bearer("ada")), "listDataRequests", 200)
    assert [item["kind"] for item in everyone["items"]] == ["erasure"]
    rest = web.client.get(f"/v1/data-requests?limit=1&cursor={everyone['next_cursor']}", headers=bearer("ada"))
    assert [item["kind"] for item in answer(rest, "listDataRequests", 200)["items"]] == ["export"]


def test_reads_refuse_as_of_because_requests_keep_no_versions(web: Web) -> None:
    refused = web.client.get("/v1/data-requests?as_of=3", headers=bearer("ana"))
    assert answer(refused, "listDataRequests", 422)["slug"] == "validation"


def test_a_read_of_another_members_request_answers_404(web: Web) -> None:
    created = web.client.post("/v1/data-requests", json={"kind": "export"}, headers=bearer("ana"))
    request_id = answer(created, "createDataRequest", 201)["id"]
    assert answer(web.client.get(f"/v1/data-requests/{request_id}", headers=bearer("ana")), "getDataRequest", 200)
    assert answer(web.client.get(f"/v1/data-requests/{request_id}", headers=bearer("ben")), "getDataRequest", 404)
    assert answer(web.client.get("/v1/data-requests/not-an-id", headers=bearer("ana")), "getDataRequest", 404)


def test_an_admin_approves_an_erasure_with_a_recent_sign_in_only(web: Web) -> None:
    created = web.client.post("/v1/data-requests", json={"kind": "erasure"}, headers=bearer("ana"))
    web.world.people.people[member("ana")] = MemberRow("deactivated")  # an erasure is approved once deactivated (D579)
    path = f"/v1/data-requests/{answer(created, 'createDataRequest', 201)['id']}:approve"
    stale = web.client.post(path, json={"approve": True}, headers=bearer("ada-stale"))
    assert answer(stale, "approveDataRequest", 403)["slug"] == "recent-sign-in-required"
    member_only = web.client.post(path, json={"approve": True}, headers=bearer("ana"))
    assert answer(member_only, "approveDataRequest", 403)["slug"] == "insufficient-scope"
    no_scope = web.client.post(path, json={"approve": True}, headers=bearer("no-admin-scope"))
    assert answer(no_scope, "approveDataRequest", 403)["slug"] == "insufficient-scope"
    approved = answer(web.client.post(path, json={"approve": True}, headers=bearer("ada")), "approveDataRequest", 200)
    assert approved["state"] == "approved"


def test_approving_an_active_members_erasure_answers_deactivate_first(web: Web) -> None:
    created = web.client.post("/v1/data-requests", json={"kind": "erasure"}, headers=bearer("ana"))
    path = f"/v1/data-requests/{answer(created, 'createDataRequest', 201)['id']}:approve"
    problem = answer(web.client.post(path, json={"approve": True}, headers=bearer("ada")), "approveDataRequest", 409)
    assert problem["slug"] == "transition-not-allowed"
    assert "deactivate the member first" in problem["detail"].lower()


def test_a_refusal_without_a_reason_and_an_approval_during_a_hold_are_refused(web: Web) -> None:
    created = web.client.post("/v1/data-requests", json={"kind": "erasure"}, headers=bearer("ana"))
    web.world.people.people[member("ana")] = MemberRow("deactivated")  # an erasure is approved once deactivated (D579)
    path = f"/v1/data-requests/{answer(created, 'createDataRequest', 201)['id']}:approve"
    no_reason = web.client.post(path, json={"approve": False}, headers=bearer("ada"))
    assert answer(no_reason, "approveDataRequest", 422)["slug"] == "reason-required"
    web.world.people.organization_row.legal_hold = True
    held = web.client.post(path, json={"approve": True}, headers=bearer("ada"))
    assert answer(held, "approveDataRequest", 409)["slug"] == "legal-hold"
    refused = web.client.post(path, json={"approve": False, "reason": "Records under audit."}, headers=bearer("ada"))
    assert answer(refused, "approveDataRequest", 200)["state"] == "refused"


async def test_the_link_downloads_the_export_once_with_no_store(web: Web) -> None:
    request_id = await web.completed_export()
    link = answer(
        web.client.post(f"/v1/data-requests/{request_id}:link", headers=bearer("ana")), "createDataRequestLink", 200
    )
    assert link["expires_at"] == "2026-12-22T10:00:00.000000Z"
    url = urlsplit(link["url"])
    assert url.path == f"/v1/data-requests/{request_id}/artifact"
    stored = web.world.requests.rows[decode(request_id, "dsr")]
    assert stored.artifact_ref_hash == digest_of(parse_qs(url.query)["ref"][0]), "only the digest is stored"
    downloaded = web.client.get(link["url"], headers=bearer("ana"))
    document = answer(downloaded, "downloadDataRequestArtifact", 200)
    assert document["format"] == "baton-member-export"
    assert downloaded.headers["cache-control"] == "no-store"
    assert answer(web.client.get(link["url"], headers=bearer("ana")), "downloadDataRequestArtifact", 404)


async def test_a_replayed_link_key_issues_a_new_link_and_the_first_stops_working(web: Web) -> None:
    request_id = await web.completed_export()
    headers = bearer("ana", **{"Idempotency-Key": "link-1"})
    first = answer(
        web.client.post(f"/v1/data-requests/{request_id}:link", headers=headers), "createDataRequestLink", 200
    )
    replayed = web.client.post(f"/v1/data-requests/{request_id}:link", headers=headers)
    second = answer(replayed, "createDataRequestLink", 200)
    assert replayed.headers["idempotency-replayed"] == "true"
    assert second["url"] != first["url"]
    assert answer(web.client.get(first["url"], headers=bearer("ana")), "downloadDataRequestArtifact", 404)
    assert answer(web.client.get(second["url"], headers=bearer("ana")), "downloadDataRequestArtifact", 200)


async def test_another_caller_and_a_wrong_reference_get_404(web: Web) -> None:
    request_id = await web.completed_export()
    assert answer(
        web.client.post(f"/v1/data-requests/{request_id}:link", headers=bearer("ada")), "createDataRequestLink", 404
    )
    link = answer(
        web.client.post(f"/v1/data-requests/{request_id}:link", headers=bearer("ana")), "createDataRequestLink", 200
    )
    assert answer(web.client.get(link["url"], headers=bearer("ben")), "downloadDataRequestArtifact", 404)
    wrong = f"/v1/data-requests/{request_id}/artifact?ref={'A' * 43}"
    assert answer(web.client.get(wrong, headers=bearer("ana")), "downloadDataRequestArtifact", 404)
    malformed = f"/v1/data-requests/{request_id}/artifact?ref=short"
    assert answer(web.client.get(malformed, headers=bearer("ana")), "downloadDataRequestArtifact", 404)
    assert answer(web.client.get(link["url"], headers=bearer("ana")), "downloadDataRequestArtifact", 200)


def test_a_link_for_an_export_not_completed_answers_404(web: Web) -> None:
    created = web.client.post("/v1/data-requests", json={"kind": "export"}, headers=bearer("ana"))
    request_id = answer(created, "createDataRequest", 201)["id"]
    refused = web.client.post(f"/v1/data-requests/{request_id}:link", headers=bearer("ana"))
    assert answer(refused, "createDataRequestLink", 404)["slug"] == "not-found"


async def test_an_agent_with_the_members_token_gets_404_for_the_download_and_403_for_a_link(web: Web) -> None:
    request_id = await web.completed_export()
    link = answer(
        web.client.post(f"/v1/data-requests/{request_id}:link", headers=bearer("ana")), "createDataRequestLink", 200
    )
    assert answer(web.client.get(link["url"], headers=bearer("agent")), "downloadDataRequestArtifact", 404)
    refused = web.client.post(f"/v1/data-requests/{request_id}:link", headers=bearer("agent"))
    assert answer(refused, "createDataRequestLink", 403)["slug"] == "person-required"
    assert answer(web.client.get(link["url"], headers=bearer("ana")), "downloadDataRequestArtifact", 200)
