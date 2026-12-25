"""Results of every kind, findings with citations, fact checks and marks, and step approvals against the step's own
results and checks, through the ledger's services with the registry's built-in kinds (R33, R44, ADR 0032, ADR 0043).

The work is a market study: dataset versions of a sales table, an analysis of them, a finding that cites a statistics
page and a journal article, and the report built on the finding; then a pull request, the only code here."""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import uuid
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.ledger.application.commands import (
    CreateTraceLink,
    GetFinding,
    GetResult,
    ListFindings,
    RecordCheck,
    RecordFinding,
    RecordResult,
    WalkTrace,
)
from baton_server.ledger.application.views import FindingView, TraceView
from baton_server.ledger.domain.approvals import EvidenceKind, Verdict
from baton_server.ledger.domain.findings import CitationOutcome, CitationTarget, NewCitation, Quote, quote_sha256
from baton_server.ledger.domain.marks import MarkKind
from baton_server.ledger.domain.refs import NodeRef, source_key
from baton_server.ledger.domain.results import DatasetRef, ResultDetails, ResultKind
from baton_server.shared.kernel.errors import Conflict, NotFound, ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from packages.server.tests.unit.ledger.test_ledger_services import (
    ANA,
    ANAS_SESSION,
    BEN,
    BENS_SESSION,
    CARA,
    ORG,
    OUTSIDER,
    STEP,
    Harness,
    principal,
)

PAGE = "https://stats.example.org/heat-pumps/2025"
DOI = "10.1016/j.energy.2025.01.002"
PASSAGE = "The European market for heat pumps grew 12 percent in 2025."
ARTICLE = "Installed capacity rose by a tenth across the EU."
RETRIEVED = dt.datetime(2026, 12, 20, 16, 5, tzinfo=dt.UTC)
ORDERS = DatasetRef("postgres://db.acme.example:5432", "sales.public.orders")


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    return built


def wire(**cited: Any) -> dict[str, Any]:
    return {"retrieved_at": "2026-12-20T16:05:00Z", **cited}


async def record_finding(
    harness: Harness, *, by: uuid.UUID = ANA, session: uuid.UUID | None = ANAS_SESSION, **changes: Any
) -> FindingView:
    page = NewCitation(CitationTarget.of(uri=PAGE), RETRIEVED, Quote.of(PASSAGE, prefix="In its yearly review, "))
    article = NewCitation(CitationTarget.of(doi=DOI), RETRIEVED, Quote.of(ARTICLE))
    citations = changes.pop("citations", (page, article))
    sent = changes.pop(
        "citation_wire",
        (
            wire(
                uri=PAGE, selector={"type": "TextQuoteSelector", "exact": PASSAGE, "prefix": "In its yearly review, "}
            ),
            wire(doi=DOI, selector={"type": "TextQuoteSelector", "exact": ARTICLE}),
        ),
    )
    command = RecordFinding(
        principal(by, session=session),
        "Heat pump sales in Europe grew by about a tenth in 2025.",
        tuple(citations),
        tuple(sent),
        confidence="high",
        topic="question:How fast is the European heat pump market growing?",
        project_id=harness.project,
        **changes,
    )
    return await harness.finding_service.record_finding(command)


async def dataset_version(harness: Harness, tool_ref: str) -> uuid.UUID:
    details = ResultDetails(dataset=ORDERS, tool="lakefs", tool_ref=tool_ref, row_count=48_120, schema_digest="a" * 64)
    view = await harness.service.record_result(
        RecordResult(principal(ANA, session=ANAS_SESSION), "dataset_version", details, project_id=harness.project)
    )
    return view.result.id


# -- results by registry kind -----------------------------------------------------------------------------------


async def test_an_analysis_of_an_older_dataset_version_shows_the_newer_one_until_it_is_redone(
    harness: Harness,
) -> None:
    january = await dataset_version(harness, "c0ffee01")
    details = ResultDetails(
        inputs=(january,),
        method_uri="https://notebooks.example.com/churn.ipynb",
        method_sha256="c" * 64,
        output_digest="d" * 64,
    )
    analysis = await harness.service.record_result(
        RecordResult(principal(BEN, session=BENS_SESSION), "analysis", details, project_id=harness.project)
    )
    assert analysis.result.kind_ref == "baton:result-kind/analysis@1"
    assert (str(analysis.result.node), "wasDerivedFrom", f"result:{encode('res', january)}") in harness.edges()
    harness.clock.advance(minutes=30)
    february = await dataset_version(harness, "c0ffee02")
    read = await harness.service.get(GetResult(principal(CARA), analysis.result.id))
    assert [(m.kind, m.because) for m in read.marks] == [(MarkKind.INPUT_CHANGED, encode("res", february))]


async def test_details_follow_the_kind_version_they_name_and_a_finding_has_its_own_operation(harness: Harness) -> None:
    with pytest.raises(ValidationFailed) as missing:
        await harness.service.record_result(
            RecordResult(principal(ANA, session=ANAS_SESSION), "dataset_version", ResultDetails(tool="dbt"))
        )
    assert {e["pointer"] for e in missing.value.extensions["errors"]} == {
        "/details/dataset",
        "/details/row_count",
        "/details/schema_digest",
        "/details/tool_ref",
    }
    with pytest.raises(ValidationFailed) as unknown:
        await harness.service.record_result(
            RecordResult(
                principal(ANA, session=ANAS_SESSION),
                "dataset_version",
                ResultDetails(dataset=ORDERS, tool="lakefs", tool_ref="x", row_count=1, schema_digest="a" * 64),
                kind_ref="baton:result-kind/dataset_version@9",
            )
        )
    assert unknown.value.slug is ProblemType.SCHEMA_VERSION_UNKNOWN
    with pytest.raises(ValidationFailed) as finding:
        await harness.service.record_result(RecordResult(principal(ANA), "finding", ResultDetails()))
    assert finding.value.extensions["errors"][0]["pointer"] == "/kind"


async def test_a_merge_reads_the_pull_request_number_from_its_url(harness: Harness) -> None:
    ids = await harness.service.record_merge(
        principal(ANA),
        project_id=harness.project,
        branch="feat/refunds",
        merge_commit="3cff637466e3a1b2c3d4e5f60718293a4b5c6d7e",
        pull_request="https://github.com/acme/payments/pull/12",
        item_ids=[],
    )
    pulls = [harness.results.rows[i] for i in ids if harness.results.rows[i].kind is ResultKind.PULL_REQUEST]
    assert [(r.details.number, r.natural_key) for r in pulls] == [(12, "pr:https://github.com/acme/payments/pull/12")]
    with pytest.raises(ValidationFailed) as refused:
        await harness.service.record_merge(
            principal(ANA),
            project_id=harness.project,
            branch="feat/refunds",
            merge_commit="9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a0b",
            pull_request="https://review.example.com/changes/latest",
            item_ids=[],
        )
    assert refused.value.extensions["errors"][0]["pointer"] == "/pull_request"


# -- findings and citations -------------------------------------------------------------------------------------


async def test_a_finding_keeps_its_quotes_as_erasable_texts_and_journals_only_their_hashes(harness: Harness) -> None:
    view = await record_finding(harness)
    finding = view.finding
    assert view.result.result.kind is ResultKind.FINDING
    assert [c.target_key for c in finding.citations] == ["https://stats.example.org/heat-pumps/2025", f"doi:{DOI}"]
    assert [c.exact.text if c.exact else None for c in finding.citations] == [PASSAGE, ARTICLE]
    (entry,) = harness.entries("finding.recorded")
    assert [c["quote_sha256"] for c in entry.payload["citations"]] == [quote_sha256(PASSAGE), quote_sha256(ARTICLE)]
    assert PASSAGE not in str(entry.payload)
    me = str(finding.node)
    first, second = (str(c.node) for c in finding.citations)
    assert {(me, "baton:cites", first), (me, "baton:cites", second)} <= harness.edges()
    assert (me, "hadPrimarySource", str(finding.citations[0].target.node({}))) in harness.edges()


async def test_an_organization_that_keeps_hashes_only_stores_no_quote(harness: Harness) -> None:
    fresh = dataclasses.replace(principal(ANA), step_up_until=harness.clock.current + dt.timedelta(minutes=10))
    await harness.portfolio.put_project_policy(
        fresh, harness.project, {"store_quotes": False}, reason="keep hashes of quotes only", based_on=1
    )
    view = await record_finding(harness)
    assert [c.exact for c in view.finding.citations] == [None, None]
    assert view.finding.citations[0].quote_sha256 == quote_sha256(PASSAGE)


EU_PRICES = "https://example.org/eu-prices"
EU_PASSAGE = "Retail prices of heat pumps fell by 6% across the EU in 2025."


def eu_prices() -> dict[str, Any]:
    """Ben's finding citing ``https://example.org/eu-prices`` with a quoted passage."""
    page = NewCitation(CitationTarget.of(uri=EU_PRICES), RETRIEVED, Quote.of(EU_PASSAGE))
    sent = wire(uri=EU_PRICES, selector={"type": "TextQuoteSelector", "exact": EU_PASSAGE})
    return {"citations": (page,), "citation_wire": (sent,)}


async def test_a_finding_needs_a_citation_and_the_journal_keeps_only_the_passages_hash(harness: Harness) -> None:
    """AC-210 (R44.1, R44.2; D920 words it as D89): Ben records a finding with no citation, then one citing
    ``https://example.org/eu-prices`` with a quoted passage. The first is refused with 422; the second is stored with
    the URI, the retrieval date and the passage's SHA-256, no journal entry holds the passage, and its text is only the
    citation's erasable text; an organization that keeps hashes only stores no passage at all."""
    with pytest.raises(ValidationFailed) as refused:
        await record_finding(harness, by=BEN, session=None, citations=(), citation_wire=())
    view = await record_finding(harness, by=BEN, session=None, **eu_prices())
    (citation,) = view.finding.citations
    journaled = repr([entry for chain in harness.memory.entries_by_chain.values() for entry in chain])
    held = [text.field for text in harness.memory.texts.values() if EU_PASSAGE in text.body]

    assert (refused.value.status, refused.value.slug) == (422, ProblemType.CITATION_REQUIRED)
    assert (citation.target_key, citation.retrieved_at, citation.quote_sha256) == (
        EU_PRICES,
        RETRIEVED,
        hashlib.sha256(EU_PASSAGE.encode()).hexdigest(),
    )
    assert EU_PASSAGE not in journaled
    assert quote_sha256(EU_PASSAGE) in journaled
    assert (citation.exact.text if citation.exact else None, len(held)) == (EU_PASSAGE, 1)

    fresh = dataclasses.replace(principal(ANA), step_up_until=harness.clock.current + dt.timedelta(minutes=10))
    await harness.portfolio.put_project_policy(
        fresh, harness.project, {"store_quotes": False}, reason="keep hashes of quotes only", based_on=1
    )
    hashes_only = await record_finding(harness, by=BEN, session=None, **eu_prices())
    assert hashes_only.finding.citations[0].exact is None
    assert len([text for text in harness.memory.texts.values() if EU_PASSAGE in text.body]) == 1, "only the first"


async def test_a_citation_of_a_result_names_one_the_author_may_see(harness: Harness) -> None:
    missing = uuid.UUID(int=4242)
    citation = NewCitation(CitationTarget.of(result=missing), RETRIEVED, Quote.of(PASSAGE))
    with pytest.raises(ValidationFailed) as refused:
        await record_finding(
            harness,
            citations=(citation,),
            citation_wire=(
                wire(result=encode("res", missing), selector={"type": "TextQuoteSelector", "exact": PASSAGE}),
            ),
        )
    assert refused.value.extensions["errors"][0]["pointer"] == "/citations/0/result"


async def test_findings_are_listed_by_the_source_they_cite(harness: Harness) -> None:
    view = await record_finding(harness)
    listed = await harness.finding_service.list_findings(
        ListFindings(principal(CARA), PageRequest.of(None, None), cites="HTTPS://stats.example.org/heat-pumps/2025")
    )
    by_doi = await harness.finding_service.list_findings(
        ListFindings(principal(CARA), PageRequest.of(None, None), cites=DOI.upper())
    )
    assert [f.finding.id for f in listed.items] == [view.finding.id]
    assert [f.finding.id for f in by_doi.items] == [view.finding.id]


# -- the trace of a cited source --------------------------------------------------------------------------------


@pytest.mark.parametrize("named_by", ["address", "node"])
async def test_a_walk_starts_at_a_cited_source_for_a_reader_who_may_see_a_finding_that_cites_it(
    harness: Harness, named_by: str
) -> None:
    """R44.6: from a source URI to every finding that used it. The walk starts at the source's ``uri`` node, named by
    the cited address or by the node a walk shows; for a reader who may see no finding that cites it, and for an
    address nobody cited, there is no such node (404)."""
    view = await record_finding(harness)
    source = NodeRef.source(source_key(uri=PAGE))
    node = f"uri:{PAGE}" if named_by == "address" else str(source)

    async def walk(who: uuid.UUID, start: str) -> TraceView:
        return await harness.trace.walk(
            WalkTrace(principal(who), start, PageRequest.of(50, None), direction="down", hops=2)
        )

    walked = await walk(CARA, node)

    assert walked.start.ref == source
    assert view.finding.node in {n.ref for n in walked.nodes}
    for who, start in ((OUTSIDER, node), (CARA, "uri:https://stats.example.org/heat-pumps/2024")):
        with pytest.raises(NotFound):
            await walk(who, start)


# -- fact checks and marks --------------------------------------------------------------------------------------


def fact_check_of(view: FindingView, *outcomes: tuple[int, str, dict[str, Any]]) -> dict[str, Any]:
    return {
        "citations": [
            {"citation": encode("cit", view.finding.citations[index].id), "outcome": outcome, **seen}
            for index, outcome, seen in outcomes
        ]
    }


async def test_an_independent_fact_check_that_finds_a_quote_changed_marks_the_finding_and_the_report_built_on_it(
    harness: Harness,
) -> None:
    view = await record_finding(harness)
    report = await harness.service.record_result(
        RecordResult(
            principal(ANA, session=ANAS_SESSION),
            "report",
            ResultDetails(uri="https://docs.example.com/market-study", document_version_id="v4", content_hash="b" * 64),
            project_id=harness.project,
        )
    )
    await harness.trace.link(
        CreateTraceLink(principal(ANA), str(report.result.node), "wasDerivedFrom", str(view.finding.node))
    )
    evidence = fact_check_of(
        view,
        (0, "changed", {"observed_quote": "The European market for heat pumps grew 9 percent in 2025."}),
        (1, "unchanged", {"observed_quote_sha256": quote_sha256(ARTICLE)}),
    )
    check = await harness.service.record_check(
        RecordCheck(
            principal(BEN, session=BENS_SESSION), view.finding.id, None, "failed", kind="fact_check", evidence=evidence
        )
    )
    assert (check.check.kind, check.check.independent) == ("fact_check", True)
    stored = check.check.evidence["citations"]
    assert "observed_quote" not in str(stored)
    cited = await harness.finding_service.get_finding(GetFinding(principal(CARA), view.finding.id))
    assert [c.latest_outcome for c in cited.finding.citations] == [CitationOutcome.CHANGED, CitationOutcome.UNCHANGED]
    changed = encode("cit", view.finding.citations[0].id)
    assert [(m.kind, m.because) for m in cited.result.marks] == [(MarkKind.SOURCE_CHANGED, changed)]
    built = await harness.service.get(GetResult(principal(CARA), report.result.id))
    assert [(m.kind, m.because) for m in built.marks] == [(MarkKind.SOURCE_CHANGED, changed)]
    assert cited.used_by == [report.result.id]


async def test_a_fact_check_outcome_follows_from_its_citations(harness: Harness) -> None:
    view = await record_finding(harness)
    evidence = fact_check_of(view, (0, "unchanged", {"observed_quote": PASSAGE}))
    with pytest.raises(ValidationFailed) as claimed:
        await harness.service.record_check(
            RecordCheck(
                principal(BEN, session=BENS_SESSION),
                view.finding.id,
                None,
                "passed",
                kind="fact_check",
                evidence=evidence,
            )
        )
    assert claimed.value.extensions["errors"][0]["pointer"] == "/outcome"
    partial = await harness.service.record_check(
        RecordCheck(
            principal(BEN, session=BENS_SESSION), view.finding.id, None, "partial", kind="fact_check", evidence=evidence
        )
    )
    assert partial.check.outcome.value == "partial"


@pytest.mark.parametrize(
    ("found", "outcome"),
    [
        (((0, "unchanged", {"observed_quote": PASSAGE}), (1, "unchanged", {})), "passed"),
        (((0, "unchanged", {"observed_quote": PASSAGE}),), "partial"),
        (((0, "unchanged", {}), (1, "changed", {"observed_quote": "Installed capacity fell."})), "failed"),
    ],
)
async def test_a_fact_check_sent_without_an_outcome_records_the_one_its_citations_give(
    harness: Harness, found: tuple[tuple[int, str, dict[str, Any]], ...], outcome: str
) -> None:
    view = await record_finding(harness)
    check = await harness.service.record_check(
        RecordCheck(
            principal(BEN, session=BENS_SESSION),
            view.finding.id,
            None,
            None,
            kind="fact_check",
            evidence=fact_check_of(view, *found),
        )
    )
    assert check.check.outcome.value == outcome


async def test_a_check_of_another_kind_names_its_outcome(harness: Harness) -> None:
    view = await record_finding(harness)
    with pytest.raises(ValidationFailed) as refused:
        await harness.service.record_check(
            RecordCheck(principal(BEN, session=BENS_SESSION), view.finding.id, None, None, kind="peer_review")
        )
    assert refused.value.extensions["errors"][0]["pointer"] == "/outcome"


async def test_the_authors_own_fact_check_is_recorded_but_neither_sets_nor_clears_a_mark(harness: Harness) -> None:
    view = await record_finding(harness)
    gone = fact_check_of(view, (0, "gone", {"http_status": 410}), (1, "unchanged", {}))
    own = await harness.service.record_check(
        RecordCheck(
            principal(ANA, session=ANAS_SESSION), view.finding.id, None, "failed", kind="fact_check", evidence=gone
        )
    )
    assert own.check.independent is False
    read = await harness.finding_service.get_finding(GetFinding(principal(CARA), view.finding.id))
    assert read.result.marks == []
    assert [c.latest_outcome for c in read.finding.citations] == [None, None]


async def test_a_check_kind_checks_only_the_result_kinds_it_names(harness: Harness) -> None:
    commit = await harness.commit()
    with pytest.raises(ValidationFailed) as refused:
        await harness.service.record_check(
            RecordCheck(
                principal(BEN),
                commit,
                None,
                "passed",
                kind="data_validation",
                evidence={"validator": "great_expectations", "rules": [{"name": "no nulls", "outcome": "passed"}]},
            )
        )
    assert refused.value.extensions["errors"][0]["pointer"] == "/kind"


async def test_a_peer_reviews_comments_are_its_erasable_summary_not_its_evidence(harness: Harness) -> None:
    view = await record_finding(harness)
    review = await harness.service.record_check(
        RecordCheck(
            principal(BEN, session=BENS_SESSION),
            view.finding.id,
            None,
            "passed",
            kind="peer_review",
            evidence={"criteria_checked": ["each claim cites a source"], "comments": "Both sources hold up."},
        )
    )
    assert review.check.evidence == {"criteria_checked": ["each claim cites a source"]}
    assert review.check.summary is not None
    assert review.check.summary.text == "Both sources hold up."
    assert review.check.command == "peer_review"


async def test_a_tests_check_keeps_only_the_safe_words_of_its_command(harness: Harness) -> None:
    commit = await harness.commit()
    check = await harness.service.record_check(
        RecordCheck(principal(BEN), commit, "uv run pytest tests/unit -q", "passed", output_sha256="e" * 64)
    )
    assert (check.check.command, check.check.evidence["command"]) == (
        "uv run pytest <10> <2>",
        "uv run pytest <10> <2>",
    )


# -- step approvals ----------------------------------------------------------------------------------------------


async def step_result(harness: Harness) -> uuid.UUID:
    view = await harness.service.record_result(
        RecordResult(
            principal(ANA, session=ANAS_SESSION),
            "report",
            ResultDetails(uri="https://docs.example.com/market-study", document_version_id="v5", content_hash="f" * 64),
            step_id=STEP,
        )
    )
    return view.result.id


async def approve(harness: Harness, who: uuid.UUID, session: uuid.UUID | None, **changes: Any) -> dict[str, Any]:
    return await harness.api.approve_step(
        principal(who, session=session),
        step_id=STEP,
        run_id=uuid.UUID(int=7),
        project_id=harness.project,
        kind_of_work="research",
        producer_member_id=None,
        producer_session_id=None,
        **changes,
    )


async def test_a_producer_of_the_steps_results_or_their_checks_cannot_approve_it(harness: Harness) -> None:
    report = await step_result(harness)
    await harness.service.record_check(
        RecordCheck(principal(CARA), report, None, "passed", kind="peer_review", evidence={})
    )
    for who in (ANA, CARA):
        with pytest.raises(Conflict) as refused:
            await approve(harness, who, None)
        assert refused.value.slug is ProblemType.SELF_APPROVAL
    body = await approve(harness, BEN, BENS_SESSION)
    assert body["verdict"] == Verdict.APPROVED.value


async def test_a_step_that_requires_no_check_is_approved_against_its_own_results(harness: Harness) -> None:
    report = await step_result(harness)
    body = await approve(
        harness, BEN, BENS_SESSION, evidence=[report], evidence_kind=EvidenceKind.RESULT, requires_checks=False
    )
    assert body["evidence"] == [encode("res", report)]
    (entry,) = harness.entries("approval.recorded")
    assert entry.payload["evidence_kind"] == "result"
    with pytest.raises(ValidationFailed) as refused:
        await approve(
            harness, BEN, BENS_SESSION, evidence=[report], evidence_kind=EvidenceKind.RESULT, requires_checks=True
        )
    assert refused.value.extensions["errors"][0]["pointer"] == "/evidence"


async def test_an_approval_of_a_step_that_requires_a_fact_check_naming_only_a_peer_review_is_refused(
    harness: Harness,
) -> None:
    """A step that requires a fact check is not approved on its peer review alone: the refusal names the fact check,
    and an approval naming the fact check is recorded."""
    report = await step_result(harness)
    review = await harness.service.record_check(
        RecordCheck(principal(CARA), report, None, "passed", kind="peer_review", evidence={})
    )

    with pytest.raises(ValidationFailed) as refused:
        await approve(harness, BEN, BENS_SESSION, evidence=[review.check.id], required_checks=("fact_check",))
    approved = await approve(harness, BEN, BENS_SESSION, evidence=[review.check.id], required_checks=("peer_review",))

    assert refused.value.extensions["errors"] == [
        {"pointer": "/evidence", "message": "this step requires a fact_check check: name the checks it relies on"}
    ]
    assert approved["evidence"] == [encode("chk", review.check.id)]


async def test_a_check_its_producer_ran_does_not_count_toward_a_step_approval(harness: Harness) -> None:
    report = await step_result(harness)
    own = await harness.service.record_check(
        RecordCheck(principal(ANA, session=ANAS_SESSION), report, None, "passed", kind="peer_review", evidence={})
    )
    with pytest.raises(ValidationFailed) as refused:
        await approve(harness, BEN, BENS_SESSION, evidence=[own.check.id])
    assert refused.value.extensions["errors"][0]["pointer"] == "/evidence/0"


async def test_a_fact_check_of_a_report_rechecks_the_citations_of_the_findings_it_was_built_on(
    harness: Harness,
) -> None:
    used = await record_finding(harness)
    other = await record_finding(harness)
    report = await harness.service.record_result(
        RecordResult(
            principal(ANA, session=ANAS_SESSION),
            "report",
            ResultDetails(uri="https://docs.example.com/market-study", document_version_id="v6", content_hash="9" * 64),
            project_id=harness.project,
        )
    )
    await harness.trace.link(
        CreateTraceLink(principal(ANA), str(report.result.node), "wasDerivedFrom", str(used.finding.node))
    )
    unrelated = fact_check_of(other, (0, "unchanged", {}))
    with pytest.raises(ValidationFailed) as refused:
        await harness.service.record_check(
            RecordCheck(principal(BEN), report.result.id, None, "partial", kind="fact_check", evidence=unrelated)
        )
    assert refused.value.extensions["errors"][0]["pointer"] == "/evidence/citations/0/citation"
    covered = fact_check_of(used, (0, "unchanged", {}), (1, "unchanged", {}))
    check = await harness.service.record_check(
        RecordCheck(principal(BEN), report.result.id, None, "passed", kind="fact_check", evidence=covered)
    )
    assert check.check.outcome.value == "passed"


async def test_a_steps_marks_are_those_of_the_results_it_produced_as_the_contract_writes_them(harness: Harness) -> None:
    view = await record_finding(harness, step_id=STEP)
    gone = fact_check_of(view, (0, "gone", {"http_status": 410}), (1, "unchanged", {}))
    await harness.service.record_check(
        RecordCheck(
            principal(BEN, session=BENS_SESSION), view.finding.id, None, "failed", kind="fact_check", evidence=gone
        )
    )
    marks = await harness.api.step_marks(principal(CARA).org_id, STEP, harness.project)
    assert marks == [
        {
            "mark": "source_missing",
            "because": encode("cit", view.finding.citations[0].id),
            "since": marks[0]["since"],
            "result": {
                "id": encode("res", view.finding.id),
                "kind": "finding",
                "title": "How fast is the European heat pump market growing?",
            },
        }
    ]
    assert await harness.api.step_marks(principal(CARA).org_id, uuid.UUID(int=5), harness.project) == []


async def test_the_marks_of_many_steps_read_at_once_are_each_steps_own(harness: Harness) -> None:
    other_step = uuid.UUID(int=6)
    harness.execution.sites[other_step] = harness.execution.sites[STEP]
    gone = await record_finding(harness, step_id=STEP)
    changed = await record_finding(harness, step_id=other_step)
    for view, outcome in ((gone, (0, "gone", {"http_status": 410})), (changed, (0, "changed", {}))):
        await harness.service.record_check(
            RecordCheck(
                principal(BEN, session=BENS_SESSION),
                view.finding.id,
                None,
                "failed",
                kind="fact_check",
                evidence=fact_check_of(view, outcome, (1, "unchanged", {})),
            )
        )
    org = principal(CARA).org_id
    quiet = uuid.UUID(int=7)
    batch = await harness.api.steps_marks(org, {STEP: harness.project, other_step: harness.project, quiet: None})
    assert [mark["mark"] for mark in batch[STEP]] == ["source_missing"]
    assert [mark["mark"] for mark in batch[other_step]] == ["source_changed"]
    assert batch[STEP] == await harness.api.step_marks(org, STEP, harness.project)
    assert batch[other_step] == await harness.api.step_marks(org, other_step, harness.project)
    assert batch[quiet] == []


async def test_a_steps_evidence_holds_its_results_their_checks_approvals_and_uncited_findings(
    harness: Harness,
) -> None:
    """AC-215 (in part: which findings stay uncited). What a playbook step's criteria read: the finding and report the
    step recorded, a peer review its producer ran (not independent) and one by Cara, Ben's approval, and a finding
    uncited until a fact check passes."""
    finding = await record_finding(harness, step_id=STEP)
    report = await harness.service.record_result(
        RecordResult(
            principal(ANA, session=ANAS_SESSION),
            "report",
            ResultDetails(uri="https://docs.example.com/market-study", document_version_id="v7", content_hash="7" * 64),
            project_id=harness.project,
            step_id=STEP,
        )
    )
    own = await harness.service.record_check(
        RecordCheck(
            principal(ANA, session=ANAS_SESSION), report.result.id, None, "passed", kind="peer_review", evidence={}
        )
    )
    peer = await harness.service.record_check(
        RecordCheck(principal(CARA), report.result.id, None, "passed", kind="peer_review", evidence={})
    )
    evidence = await harness.api.step_evidence(ORG, STEP, harness.project)
    assert {(r.id, r.kind) for r in evidence.results} == {
        (finding.finding.id, "finding"),
        (report.result.id, "report"),
    }
    assert {(c.id, c.kind, c.result_id, c.passed, c.independent) for c in evidence.checks} == {
        (own.check.id, "peer_review", report.result.id, True, False),
        (peer.check.id, "peer_review", report.result.id, True, True),
    }
    assert (evidence.approvals, evidence.uncited_findings) == ((), (finding.finding.id,))
    await approve(harness, BEN, BENS_SESSION, evidence=[peer.check.id])
    moved = fact_check_of(finding, (0, "changed", {"observed_quote": "The market for heat pumps grew 9 percent."}))
    await harness.service.record_check(
        RecordCheck(principal(BEN), finding.finding.id, None, "failed", kind="fact_check", evidence=moved)
    )
    assert (await harness.api.step_evidence(ORG, STEP, harness.project)).uncited_findings == (finding.finding.id,)
    covered = fact_check_of(finding, (0, "unchanged", {}), (1, "unchanged", {}))
    await harness.service.record_check(
        RecordCheck(principal(BEN), finding.finding.id, None, "passed", kind="fact_check", evidence=covered)
    )
    after = await harness.api.step_evidence(ORG, STEP, harness.project)
    assert [(a.verdict, a.member_id) for a in after.approvals] == [("approved", BEN)]
    assert after.uncited_findings == ()
    assert await harness.api.step_evidence(ORG, uuid.UUID(int=5), harness.project) == type(evidence)()


async def test_each_items_marks_are_those_of_its_live_results_read_once_for_the_board_page(harness: Harness) -> None:
    """The market study's item carries the finding whose statistics page is gone; an item without results has
    none."""
    view = await record_finding(harness, step_id=STEP)
    gone = fact_check_of(view, (0, "gone", {"http_status": 410}), (1, "unchanged", {}))
    await harness.service.record_check(
        RecordCheck(
            principal(BEN, session=BENS_SESSION), view.finding.id, None, "failed", kind="fact_check", evidence=gone
        )
    )
    study, empty = view.result.result.item_id, uuid.UUID(int=7)
    assert study is not None
    marks = await harness.api.item_marks(ORG, [study, empty], frozenset({harness.project}))
    missing = encode("cit", view.finding.citations[0].id)
    assert [(m["mark"], m["because"]) for m in marks[study]] == [("source_missing", missing)]
    assert marks[empty] == []
    assert await harness.api.item_marks(ORG, [study], frozenset()) == {study: []}
