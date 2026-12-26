"""``/v1/results``, ``/v1/findings``, ``/v1/trace`` and ``/v1/accounting`` over HTTP: commands and queries on pyfly's
buses, every answer validated against contracts/openapi.yaml, idempotent records, registry kinds, findings with their
citations and fact checks, and the ledger's refusals as the contract's problems (self-approval, a rejection without a
reason, a stale covered version, a finding without a citation, invisible results)."""

import dataclasses
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import encode
from baton_server.journal.application.api import Journal
from baton_server.ledger.adapters.web.controller import LedgerController
from baton_server.ledger.application.accounting import AccountingService
from baton_server.ledger.application.bodies import LedgerBodies
from baton_server.ledger.application.findings import FindingService
from baton_server.ledger.application.handlers import (
    AccountingEstimatesHandler,
    AccountingExportHandler,
    AccountingTimeHandler,
    ApproveResultHandler,
    CreateTraceLinkHandler,
    GetFindingHandler,
    GetResultHandler,
    ListFindingsHandler,
    ListResultsHandler,
    RecordCheckHandler,
    RecordFindingHandler,
    RecordResultHandler,
    RejectResultHandler,
    WalkTraceHandler,
)
from baton_server.ledger.application.ports import Execution
from baton_server.ledger.application.results import ResultService
from baton_server.ledger.application.trace import TraceService
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import Scope
from baton_server.shared.kernel.references import References
from baton_server.shared.web.as_of import StateReads
from packages.server.tests.unit.coordination.fakes import MemoryPositions
from packages.server.tests.unit.ledger.test_ledger_services import (
    ANA,
    ANAS_SESSION,
    BEN,
    BENS_SESSION,
    CARA,
    LEA,
    OTHER_SHA,
    OUTSIDER,
    SHA,
    STEP,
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
    RecordFindingHandler,
    GetFindingHandler,
    ListFindingsHandler,
)


CALLERS = {
    "ana-hook": principal(ANA, session=ANAS_SESSION, trust=TrustLevel.GIT_HOOK),
    "ana": principal(ANA, session=ANAS_SESSION),
    "ben": principal(BEN, session=BENS_SESSION),
    # Ben in the console: approvals are the person's, and a device token makes them only with a confirmation.
    "ben-console": dataclasses.replace(
        principal(BEN, session=BENS_SESSION), token_kind=None, token_id=None, console_session_id=uuid.UUID(int=0xC0)
    ),
    "cara": principal(CARA),
    "lea": principal(LEA),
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
        Execution: harness.execution,
        TraceService: harness.trace,
        AccountingService: harness.accounting,
        FindingService: harness.finding_service,
        References: references,
        StateReads: StateReads(Journal(harness.memory, harness.clock, positions=MemoryPositions())),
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


def test_a_result_of_a_run_step_names_its_run_and_a_result_of_no_step_names_none(web: Web) -> None:
    """``Result.run``: the run of the step a result names, in getResult and in a page alike; null without a step."""
    run = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-57e9000000aa")
    web.harness.execution.runs[run] = frozenset({STEP})
    stepped = answer(record(web, step=encode("stp", STEP)), "recordResult", 201)
    plain = answer(
        record(web, details={"repository": encode("src", web.harness.repository), "sha": OTHER_SHA}),
        "recordResult",
        201,
    )
    read = answer(web.client.get(f"/v1/results/{stepped['id']}", headers=bearer("ana")), "getResult", 200)
    listed = answer(web.client.get("/v1/results", headers=bearer("ana")), "listResults", 200)
    assert (stepped.get("run"), read.get("run")) == (encode("run", run), encode("run", run))
    assert {found["id"]: found.get("run", "absent") for found in listed["items"]} == {
        stepped["id"]: encode("run", run),
        plain["id"]: None,
    }


def test_a_page_of_results_or_findings_reads_the_runs_of_all_its_steps_at_once(web: Web) -> None:
    """``Result.run`` of a page, and of a findings page's results, comes from one read of the runs of every step the
    page names, never one read per result."""
    run = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-57e9000000aa")
    sources = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-57e9000000ab")
    web.harness.execution.sites[sources] = web.harness.execution.sites[STEP]
    web.harness.execution.runs[run] = frozenset({STEP, sources})
    for step, country in ((STEP, "DE"), (sources, "NL")):
        statement = f"Heat pump sales in {country} grew by about a tenth in 2025."
        answer(finding(web, step=encode("stp", step), statement=statement), "recordFinding", 201)
    before = len(web.harness.execution.step_run_reads)
    results = answer(web.client.get("/v1/results", headers=bearer("ana")), "listResults", 200)
    findings = answer(web.client.get("/v1/findings", headers=bearer("ana")), "listFindings", 200)
    assert [found["run"] for found in results["items"]] == [encode("run", run)] * 2
    assert [found["result"]["run"] for found in findings["items"]] == [encode("run", run)] * 2
    assert web.harness.execution.step_run_reads[before:] == [{STEP, sources}, {STEP, sources}]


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
    unconfirmed = web.client.post(
        f"/v1/results/{created['id']}:approve", headers=bearer("ben"), json={"evidence": [checked["id"]]}
    )
    assert answer(unconfirmed, "approveResult", 403)["slug"] == "person-required"  # the device token alone
    approved = web.client.post(
        f"/v1/results/{created['id']}:approve", headers=bearer("ben-console"), json={"evidence": [checked["id"]]}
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
    bare = web.client.post(f"/v1/results/{created['id']}:reject", headers=bearer("ben-console"), json={})
    assert answer(bare, "rejectResult", 422)["slug"] == "reason-required"
    stale = web.client.post(
        f"/v1/results/{created['id']}:approve", headers=bearer("ben-console"), json={"covers_version": 9}
    )
    # The contract's approveResult lists no 412 yet; the answer is the convention's stale-version problem.
    assert stale.status_code == 412
    validate(stale.json(), schema_named("Problem"))
    assert stale.json()["slug"] == "stale-version"


PASSAGE = "The European market for heat pumps grew 12 percent in 2025."


def finding(web: Web, **changes: object):
    sent = {
        "statement": "Heat pump sales in Europe grew by about a tenth in 2025.",
        "confidence": "high",
        "topic": "question:How fast is the European heat pump market growing?",
        "project": encode("prj", web.harness.project),
        "citations": [
            {
                "uri": "https://stats.example.org/heat-pumps/2025",
                "retrieved_at": "2026-12-20T16:05:00Z",
                "etag": '"5f2a"',
                "selector": {"type": "TextQuoteSelector", "exact": PASSAGE, "prefix": "In its yearly review, "},
            }
        ],
        **changes,
    }
    return web.client.post("/v1/findings", headers=bearer("ana"), json=sent)


def test_a_finding_answers_its_citations_and_an_independent_fact_check_marks_it_source_changed(web: Web) -> None:
    created = answer(finding(web), "recordFinding", 201)
    (citation,) = created["citations"]
    assert (created["result"]["kind"], created["result"]["kind_ref"]) == ("finding", "baton:result-kind/finding@1")
    assert (citation["ordinal"], citation["quote"]["exact"], citation["etag"]) == (1, PASSAGE, '"5f2a"')
    result_id = created["result"]["id"]
    check = web.client.post(
        f"/v1/results/{result_id}/checks",
        headers=bearer("ben"),
        json={
            "kind": "fact_check",
            "outcome": "failed",
            "evidence": {"citations": [{"citation": citation["id"], "outcome": "gone", "http_status": 404}]},
        },
    )
    recorded = answer(check, "recordCheck", 201)
    assert (recorded["kind"], recorded["independent"], recorded["command"]) == ("fact_check", True, "fact_check")
    read = answer(web.client.get(f"/v1/findings/{result_id}", headers=bearer("cara")), "getFinding", 200)
    assert read["citations"][0]["latest_check"] == "gone"
    assert [(m["mark"], m["because"]) for m in read["result"]["marks"]] == [("source_missing", citation["id"])]
    missing = web.client.get("/v1/findings?mark=source_missing", headers=bearer("cara"))
    assert [f["result"]["id"] for f in answer(missing, "listFindings", 200)["items"]] == [result_id]
    cited = web.client.get("/v1/findings?cites=https://stats.example.org/heat-pumps/2025", headers=bearer("cara"))
    assert len(answer(cited, "listFindings", 200)["items"]) == 1


def test_a_finding_without_a_citation_answers_citation_required(web: Web) -> None:
    refused = answer(finding(web, citations=[]), "recordFinding", 422)
    assert refused["slug"] == "citation-required"
    wrong = finding(
        web,
        citations=[
            {
                "doi": "10.1016/j.energy.2025.01.002",
                "retrieved_at": "2026-12-20T16:05:00Z",
                "selector": {"type": "TextQuoteSelector", "exact": PASSAGE},
                "quote_sha256": "0" * 64,
            }
        ],
    )
    assert answer(wrong, "recordFinding", 422)["errors"][0]["pointer"] == "/citations/0/quote_sha256"


def test_a_finding_is_validated_against_the_version_it_names_and_one_naming_none_follows_version_1(
    web: Web,
) -> None:
    """AC-223 (R48.2; D925 words its third case as the contract's default): ``finding@1`` requires at least one
    citation. A finding naming it with no citations is refused with 422 and the pointer ``/citations``, one naming
    ``finding@9`` is refused as an unknown version, and one naming none follows version 1 (the REST API's version
    names it), so it is refused without citations too and stored as version 1 with them."""
    named = answer(finding(web, citations=[], kind_ref="baton:result-kind/finding@1"), "recordFinding", 422)
    unknown = answer(finding(web, kind_ref="baton:result-kind/finding@9"), "recordFinding", 422)
    unnamed = answer(finding(web, citations=[]), "recordFinding", 422)
    stored = answer(finding(web), "recordFinding", 201)

    assert [error["pointer"] for error in named["errors"]] == ["/citations"]
    assert (unknown["slug"], [error["pointer"] for error in unknown["errors"]]) == (
        "schema-version-unknown",
        ["/kind_ref"],
    )
    assert [error["pointer"] for error in unnamed["errors"]] == ["/citations"]
    assert stored["result"]["kind_ref"] == "baton:result-kind/finding@1"


def test_a_result_names_its_kind_version_and_a_check_its_kind(web: Web) -> None:
    dataset = {
        "dataset": {"namespace": "postgres://db.acme.example:5432", "name": "sales.public.orders"},
        "tool": "lakefs",
        "tool_ref": "c0ffee01",
        "row_count": 48120,
        "schema_digest": "a" * 64,
    }
    created = answer(
        record(web, "ana", kind="dataset_version", details=dataset, kind_ref="baton:result-kind/dataset_version@1"),
        "recordResult",
        201,
    )
    assert (created["kind_ref"], created["marks"]) == ("baton:result-kind/dataset_version@1", [])
    unknown = record(
        web, "ana", kind="dataset_version", details=dataset, kind_ref="baton:result-kind/dataset_version@7"
    )
    assert answer(unknown, "recordResult", 422)["slug"] == "schema-version-unknown"
    validation = web.client.post(
        f"/v1/results/{created['id']}/checks",
        headers=bearer("ben"),
        json={
            "kind": "data_validation",
            "outcome": "passed",
            "evidence": {"validator": "great_expectations", "rules": [{"name": "no null ids", "outcome": "passed"}]},
        },
    )
    assert answer(validation, "recordCheck", 201)["evidence"]["validator"] == "great_expectations"


NOTEBOOK = "https://git.acme.example/notebooks/eu.ipynb"


def test_an_analysis_keeps_its_notebook_as_a_uri_and_a_hash_and_one_sending_its_text_is_refused(web: Web) -> None:
    """AC-213 (R44.1, D77): Ana records an analysis with the notebook ``https://git.acme.example/notebooks/eu.ipynb``,
    its SHA-256 and an output digest, and another that sends the notebook's text: the first is stored with the URI,
    the hash and the digest, and the second is refused with 422."""
    dataset = {
        "dataset": {"namespace": "postgres://db.acme.example:5432", "name": "sales.public.orders"},
        "tool": "lakefs",
        "tool_ref": "c0ffee02",
        "row_count": 48120,
        "schema_digest": "a" * 64,
    }
    orders = answer(record(web, "ana", kind="dataset_version", details=dataset), "recordResult", 201)
    analysis = {
        "inputs": [orders["id"]],
        "method_uri": NOTEBOOK,
        "method_sha256": "b" * 64,
        "language": "notebook",
        "output_digest": "c" * 64,
    }
    text = '{"cells": [{"cell_type": "code", "source": ["prices.groupby(\'country\').mean()"]}]}'

    stored = answer(record(web, "ana", kind="analysis", details=analysis), "recordResult", 201)
    refused = record(web, "ana", kind="analysis", details={**analysis, "output_digest": "d" * 64, "notebook": text})

    read = answer(web.client.get(f"/v1/results/{stored['id']}", headers=bearer("ana")), "getResult", 200)
    assert read["details"] == analysis
    problem = answer(refused, "recordResult", 422)
    assert [error["pointer"] for error in problem["errors"]] == ["/details/notebook"]
    assert "prices.groupby" not in refused.body.decode()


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


def test_accounting_answers_one_month_and_refuses_any_other_period(web: Web) -> None:
    """D986: the three accounting reads take month=YYYY-MM; from, to and tz, and weeks, answer 422 naming them."""
    time = web.client.get(
        f"/v1/accounting/time?scope=project&id={encode('prj', web.harness.project)}&month=2026-12",
        headers=bearer("ana"),
    )
    figures = answer(time, "accountingTime", 200)
    assert figures["scope"] == {"kind": "project", "id": encode("prj", web.harness.project)}
    assert (figures["month"], figures["from"], figures["to"]) == (
        "2026-12",
        "2026-12-01T00:00:00.000000Z",
        "2026-12-21T00:00:00.000000Z",
    )
    estimates = web.client.get(
        f"/v1/accounting/estimates?project={encode('prj', web.harness.project)}&month=2026-12", headers=bearer("ana")
    )
    report = answer(estimates, "accountingEstimates", 200)
    assert (report["rows"], report["month"], report["final_from"]) == ([], "2026-12", "2027-01-08T00:00:00.000000Z")
    export = web.client.get("/v1/accounting/export?scope=member&id=me&month=2026-12", headers=bearer("ana"))
    assert all(row["scope"] == "member" for row in answer(export, "accountingExport", 200)["rows"])
    for path, operation in (
        ("/v1/accounting/time?scope=member&id=me", "accountingTime"),
        ("/v1/accounting/estimates?", "accountingEstimates"),
        ("/v1/accounting/export?scope=member&id=me", "accountingExport"),
    ):
        refused = web.client.get(
            f"{path}&month=2026-12&from=2026-12-01T00:00:00Z&to=2026-12-02T00:00:00Z&tz=UTC", headers=bearer("ana")
        )
        assert [error["pointer"] for error in answer(refused, operation, 422)["errors"]] == ["/from", "/to", "/tz"]
    weeks = web.client.get("/v1/accounting/time?scope=member&id=me&group_by=week&month=2026-12", headers=bearer("ana"))
    assert [error["pointer"] for error in answer(weeks, "accountingTime", 422)["errors"]] == ["/group_by"]
    for month in ("2026-13", "2027-01"):  # no such month; one that has not started
        refused = web.client.get(f"/v1/accounting/time?scope=member&id=me&month={month}", headers=bearer("ana"))
        assert [error["pointer"] for error in answer(refused, "accountingTime", 422)["errors"]] == ["/month"]


def test_lea_reading_the_estimates_from_and_to_one_day_answers_422_validation(web: Web) -> None:
    """AC-522: Lea asks the estimates report for 14 December with from and to and no month: 422 validation, naming
    both."""
    refused = web.client.get(
        f"/v1/accounting/estimates?project={encode('prj', web.harness.project)}"
        "&from=2026-12-14T00:00:00Z&to=2026-12-15T00:00:00Z",
        headers=bearer("lea"),
    )
    problem = answer(refused, "accountingEstimates", 422)
    assert (problem["type"].rsplit("/", 1)[-1], [e["pointer"] for e in problem["errors"]]) == (
        "validation",
        ["/from", "/to"],
    )


def test_a_month_the_pattern_admits_whose_bounds_no_date_holds_answers_422_at_month(web: Web) -> None:
    """Year 0 has no January, December 9999 ends in year 10,000, and January of year 1 starts before year 1 in UTC
    for an organization east of UTC: each answers 422 at /month, never a server error."""
    pointers: list[list[str]] = []
    for month, zone in (("0000-01", None), ("9999-12", None), ("0001-01", "Asia/Tokyo")):
        web.harness.members.zone = zone
        refused = web.client.get(f"/v1/accounting/time?scope=member&id=me&month={month}", headers=bearer("ana"))
        pointers.append([error["pointer"] for error in answer(refused, "accountingTime", 422)["errors"]])
    assert pointers == [["/month"]] * 3


def test_reads_need_read_and_records_need_the_ledger_scope(web: Web) -> None:
    assert answer(web.client.get("/v1/results"), "listResults", 401)["slug"] == "unauthorized"
    assert Scope.LEDGER in CALLERS["cara"].scopes


SENT_TIMES = pytest.mark.parametrize(
    "sent", ["2026-12-23T19:19:43Z", "2026-12-23T21:19:43+02:00"], ids=["whole-seconds-in-utc", "another-offset"]
)
TIMED_DETAILS = {
    "deployed_at": ("deployment", {"environment": "production", "deploy_version": "2026.12.3"}),
    "expires_hint": (
        "dataset_version",
        {
            "dataset": {"namespace": "postgres://db.acme.example:5432", "name": "sales.public.orders"},
            "tool": "lakefs",
            "tool_ref": "c0ffee01",
            "row_count": 48120,
            "schema_digest": "a" * 64,
        },
    ),
}


@SENT_TIMES
@pytest.mark.parametrize("field", sorted(TIMED_DETAILS))
def test_a_time_in_a_results_details_takes_any_rfc_3339_form_with_an_offset_and_answers_it_in_utc(
    web: Web, field: str, sent: str
) -> None:
    kind, details = TIMED_DETAILS[field]
    created = answer(record(web, "ana", kind=kind, details={**details, field: sent}), "recordResult", 201)
    assert created["details"][field] == "2026-12-23T19:19:43.000000Z"


@pytest.mark.parametrize("field", sorted(TIMED_DETAILS))
def test_a_time_in_a_results_details_without_an_offset_answers_422(web: Web, field: str) -> None:
    kind, details = TIMED_DETAILS[field]
    refused = record(web, "ana", kind=kind, details={**details, field: "2026-12-23T19:19:43"})
    problem = answer(refused, "recordResult", 422)
    assert (problem["slug"], [error["pointer"] for error in problem["errors"]]) == ("validation", [f"/details/{field}"])


@SENT_TIMES
@pytest.mark.parametrize("field", ["retrieved_at", "archive_datetime"])
def test_a_citations_time_takes_any_rfc_3339_form_with_an_offset_and_answers_it_in_utc(
    web: Web, field: str, sent: str
) -> None:
    cited = {
        "uri": "https://stats.example.org/heat-pumps/2025",
        "retrieved_at": "2026-12-20T16:05:00Z",
        "archive_url": "https://web.archive.org/web/2026/https://stats.example.org/heat-pumps/2025",
        "selector": {"type": "TextQuoteSelector", "exact": PASSAGE},
    }
    created = answer(finding(web, citations=[{**cited, field: sent}]), "recordFinding", 201)
    assert created["citations"][0][field] == "2026-12-23T19:19:43.000000Z"


@pytest.mark.parametrize("field", ["retrieved_at", "archive_datetime"])
def test_a_citations_time_without_an_offset_answers_422(web: Web, field: str) -> None:
    cited = {
        "uri": "https://stats.example.org/heat-pumps/2025",
        "retrieved_at": "2026-12-20T16:05:00Z",
        "selector": {"type": "TextQuoteSelector", "exact": PASSAGE},
        field: "2026-12-23T19:19:43",
    }
    problem = answer(finding(web, citations=[cited]), "recordFinding", 422)
    assert (problem["slug"], [error["pointer"] for error in problem["errors"]]) == (
        "validation",
        [f"/citations/0/{field}"],
    )
