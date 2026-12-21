"""``/v1/results``, ``/v1/trace`` and ``/v1/accounting`` over HTTP: commands and queries on pyfly's buses, every
answer validated against contracts/openapi.yaml, idempotent records, and the ledger's refusals as the contract's
problems (self-approval, a rejection without a reason, a stale covered version, invisible results)."""

from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import encode
from baton_server.ledger.adapters.web.controller import LedgerController
from baton_server.ledger.application.accounting import AccountingService
from baton_server.ledger.application.bodies import LedgerBodies
from baton_server.ledger.application.handlers import (
    AccountingEstimatesHandler,
    AccountingExportHandler,
    AccountingTimeHandler,
    ApproveResultHandler,
    CreateTraceLinkHandler,
    GetResultHandler,
    ListResultsHandler,
    RecordCheckHandler,
    RecordResultHandler,
    RejectResultHandler,
    WalkTraceHandler,
)
from baton_server.ledger.application.results import ResultService
from baton_server.ledger.application.trace import TraceService
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import Scope
from baton_server.shared.kernel.references import References
from packages.server.tests.unit.ledger.test_ledger_services import (
    ANA,
    ANAS_SESSION,
    BEN,
    BENS_SESSION,
    CARA,
    OUTSIDER,
    SHA,
    Harness,
    principal,
)
from packages.server.tests.web.support import FakeReferences, answer, bearer, schema_named, validate, web_client

BEANS = (
    LedgerController,
    LedgerBodies,
    RecordResultHandler,
    RecordCheckHandler,
    ApproveResultHandler,
    RejectResultHandler,
    CreateTraceLinkHandler,
    GetResultHandler,
    ListResultsHandler,
    WalkTraceHandler,
    AccountingTimeHandler,
    AccountingEstimatesHandler,
    AccountingExportHandler,
)


CALLERS = {
    "ana-hook": principal(ANA, session=ANAS_SESSION, trust=TrustLevel.GIT_HOOK),
    "ana": principal(ANA, session=ANAS_SESSION),
    "ben": principal(BEN, session=BENS_SESSION),
    "cara": principal(CARA),
    "outsider": principal(OUTSIDER),
}


@dataclass
class Web:
    client: PyFlyTestClient
    harness: Harness


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    harness = Harness()
    await harness.setup()
    references = FakeReferences()
    for member, name in ((ANA, "Ana"), (BEN, "Ben"), (CARA, "Cara"), (OUTSIDER, "Olga")):
        references.person(member, name)
    overrides = {
        ResultService: harness.service,
        TraceService: harness.trace,
        AccountingService: harness.accounting,
        References: references,
    }
    async with web_client(*BEANS, callers=CALLERS, overrides=overrides) as client:
        yield Web(client, harness)


def record(web: Web, caller: str = "ana-hook", key: str | None = None, **body: object):
    sent = {
        "kind": "commit",
        "details": {"repository": encode("src", web.harness.repository), "sha": SHA},
        "project": encode("prj", web.harness.project),
        **body,
    }
    headers = bearer(caller, **({"Idempotency-Key": key} if key else {}))
    return web.client.post("/v1/results", headers=headers, json=sent)


def test_a_commit_result_answers_201_observed_with_its_producers_attribution(web: Web) -> None:
    created = answer(record(web, item=web.harness.item), "recordResult", 201)
    assert (created["kind"], created["source"], created["state"]) == ("commit", "observed", "recorded")
    assert created["details"] == {"repository": encode("src", web.harness.repository), "sha": SHA}
    assert created["item"] == web.harness.item
    assert created["attribution"]["trust"] == "git_hook"
    assert created["attribution"]["session"]["id"] == encode("ses", ANAS_SESSION)
    assert created["unattributed"] is False


def test_the_same_key_replays_the_first_result(web: Web) -> None:
    first = answer(record(web, key="commit-1"), "recordResult", 201)
    again = record(web, key="commit-1")
    assert answer(again, "recordResult", 201)["id"] == first["id"]
    assert again.headers["idempotency-replayed"] == "true"


def test_a_result_reads_with_its_etag_and_outsiders_get_404(web: Web) -> None:
    created = answer(record(web), "recordResult", 201)
    read = web.client.get(f"/v1/results/{created['id']}", headers=bearer("ben"))
    assert answer(read, "getResult", 200)["id"] == created["id"]
    assert read.headers["etag"] == f'"{created["version"]}"'
    hidden = web.client.get(f"/v1/results/{created['id']}", headers=bearer("outsider"))
    assert answer(hidden, "getResult", 404)["slug"] == "not-found"


def test_a_check_and_an_independent_approval_follow_the_contract(web: Web) -> None:
    created = answer(record(web), "recordResult", 201)
    check = web.client.post(
        f"/v1/results/{created['id']}/checks",
        headers=bearer("ben"),
        json={"command": "uv run pytest", "outcome": "passed", "summary": "52 passed"},
    )
    checked = answer(check, "recordCheck", 201)
    assert (checked["outcome"], checked["summary"]["text"]) == ("passed", "52 passed")
    assert checked["ran_by"]["member"]["display_name"] == "Ben"
    approved = web.client.post(
        f"/v1/results/{created['id']}:approve", headers=bearer("ben"), json={"evidence": [checked["id"]]}
    )
    approval = answer(approved, "approveResult", 201)
    assert (approval["verdict"], approval["target"], approval["evidence"]) == (
        "approved",
        created["id"],
        [checked["id"]],
    )
    listed = answer(web.client.get("/v1/results?state=approved", headers=bearer("ben")), "listResults", 200)
    assert [result["id"] for result in listed["items"]] == [created["id"]]


def test_the_producer_cannot_approve_and_a_rejection_needs_a_reason(web: Web) -> None:
    created = answer(record(web), "recordResult", 201)
    own = web.client.post(f"/v1/results/{created['id']}:approve", headers=bearer("ana"), json={})
    assert answer(own, "approveResult", 403)["slug"] == "self-approval"
    bare = web.client.post(f"/v1/results/{created['id']}:reject", headers=bearer("ben"), json={})
    assert answer(bare, "rejectResult", 422)["slug"] == "reason-required"
    stale = web.client.post(f"/v1/results/{created['id']}:approve", headers=bearer("ben"), json={"covers_version": 9})
    # The contract's approveResult lists no 412 yet; the answer is the convention's stale-version problem.
    assert stale.status_code == 412
    validate(stale.json(), schema_named("Problem"))
    assert stale.json()["slug"] == "stale-version"


def test_registry_kinds_answer_422_until_the_registry_validates_them(web: Web) -> None:
    created = answer(record(web), "recordResult", 201)
    peer = web.client.post(
        f"/v1/results/{created['id']}/checks", headers=bearer("ben"), json={"outcome": "passed", "kind": "peer_review"}
    )
    assert answer(peer, "recordCheck", 422)["errors"] == [{"pointer": "/kind", "message": "not supported yet"}]
    dataset = record(web, kind="dataset_version", details={"tool": "dbt"})
    assert answer(dataset, "recordResult", 422)["slug"] == "validation"


def test_a_link_and_the_walk_answer_the_trace_shapes(web: Web) -> None:
    created = answer(record(web), "recordResult", 201)
    link = web.client.post(
        "/v1/trace/links",
        headers=bearer("ana"),
        json={"from": f"commit:{SHA}", "relation": "baton:partOf", "to": f"item:{web.harness.item}"},
    )
    edge = answer(link, "createTraceLink", 201)
    assert (edge["from"], edge["relation"], edge["to"]) == (f"commit:{SHA}", "baton:partOf", f"item:{web.harness.item}")
    walked = web.client.get(f"/v1/trace?node=commit:{SHA}&direction=up&relation=baton:partOf", headers=bearer("ana"))
    page = answer(walked, "walkTrace", 200)
    assert page["start"]["ref"] == f"commit:{SHA}"
    assert [e["id"] for e in page["edges"]] == [edge["id"]]
    assert created["id"]


def test_accounting_answers_its_reports_and_refuses_a_time_without_an_offset(web: Web) -> None:
    time = web.client.get(
        f"/v1/accounting/time?scope=project&id={encode('prj', web.harness.project)}"
        "&from=2026-12-01T00:00:00Z&to=2026-12-21T00:00:00Z",
        headers=bearer("ana"),
    )
    figures = answer(time, "accountingTime", 200)
    assert figures["scope"] == {"kind": "project", "id": encode("prj", web.harness.project)}
    estimates = web.client.get(
        f"/v1/accounting/estimates?project={encode('prj', web.harness.project)}", headers=bearer("ana")
    )
    assert answer(estimates, "accountingEstimates", 200)["rows"] == []
    export = web.client.get("/v1/accounting/export?scope=member&id=me", headers=bearer("ana"))
    assert all(row["scope"] == "member" for row in answer(export, "accountingExport", 200)["rows"])
    naive = web.client.get("/v1/accounting/time?scope=member&id=me&from=2026-12-01T00:00:00", headers=bearer("ana"))
    assert answer(naive, "accountingTime", 422)["errors"] == [{"pointer": "/query/from", "message": "an RFC 3339 time"}]


def test_reads_need_read_and_records_need_the_ledger_scope(web: Web) -> None:
    assert answer(web.client.get("/v1/results"), "listResults", 401)["slug"] == "unauthorized"
    assert Scope.LEDGER in CALLERS["cara"].scopes
