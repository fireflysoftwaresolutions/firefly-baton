"""Findings, citations and fact checks (R44.1, R44.2, R44.4, ADR 0032): the quote hash baton computes itself, the
rules a finding and its citations follow, what the journal holds of them, how a fact check's outcome follows from
what the client observed, and the marks computed from the latest checks and dataset versions."""

from __future__ import annotations

import datetime as dt
import hashlib
import uuid

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.ledger.domain.findings import (
    Citation,
    CitationOutcome,
    CitationTarget,
    Confidence,
    Finding,
    NewCitation,
    Quote,
    StoredQuote,
    fact_check,
    fact_check_outcome,
    observe,
    quote_sha256,
)
from baton_server.ledger.domain.marks import MarkKind, citation_marks, input_marks
from baton_server.ledger.domain.refs import NodeRef, NodeType
from baton_server.ledger.domain.results import CheckOutcome, DatasetRef, ResultKind
from baton_server.ledger.domain.titles import ResultLabel
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.events import TextField

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
FINDING = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-f1d000000001")
REPORT_PDF = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-d0c000000001")
NOW = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC)
RETRIEVED = dt.datetime(2026, 12, 20, 16, 5, tzinfo=dt.UTC)
PASSAGE = "The European market for heat pumps grew 12 percent in 2025."
PASSAGE_SHA = hashlib.sha256(PASSAGE.encode("utf-8")).hexdigest()


def text(value: str) -> TextField:
    return TextField("quote", value, ANA)


def cited(
    passage: str = PASSAGE,
    *,
    client_sha256: str | None = None,
    doi: str | None = None,
    result: uuid.UUID | None = None,
) -> NewCitation:
    uri = "https://stats.example.org/heat-pumps/2025" if doi is None and result is None else None
    return NewCitation(
        target=CitationTarget.of(uri=uri, doi=doi, result=result),
        retrieved_at=RETRIEVED,
        quote=Quote.of(passage, prefix="In its yearly review, ", suffix=" Sales rose", client_sha256=client_sha256),
    )


def stored(new: NewCitation) -> StoredQuote:
    quote = new.quote
    return StoredQuote(
        text(quote.exact),
        text(quote.prefix) if quote.prefix else None,
        text(quote.suffix) if quote.suffix else None,
    )


def finding(*citations: NewCitation, store_quotes: bool = True) -> tuple[Finding, list[object]]:
    given = citations or (cited(),)
    found, drafts = Finding.record(
        result_id=FINDING,
        org_id=ORG,
        project_id=None,
        statement=TextField("statement", "Heat pump sales in Europe grew by about a tenth in 2025.", ANA),
        confidence=Confidence.HIGH,
        topic="question:How fast is the European heat pump market growing?",
        citations=given,
        ids=iter(uuid.UUID(int=n) for n in range(1, 60)),
        quotes=[stored(new) if store_quotes else StoredQuote() for new in given],
    )
    return found, list(drafts)


# -- the quote hash ---------------------------------------------------------------------------------------------


def test_the_quote_hash_is_sha256_of_the_nfc_text_with_white_space_runs_as_one_space_trimmed() -> None:
    spaced = "  The European market for heat pumps grew 12\u00a0percent\n\tin 2025.  "
    assert quote_sha256(spaced) == PASSAGE_SHA
    decomposed = "Cafe\u0301 au lait"
    assert quote_sha256(decomposed) == hashlib.sha256("Caf\u00e9 au lait".encode()).hexdigest()


def test_the_quote_hash_keeps_the_case_of_the_passage() -> None:
    assert quote_sha256(PASSAGE.upper()) != PASSAGE_SHA


# -- findings and citations -------------------------------------------------------------------------------------


def test_a_finding_without_a_citation_is_refused_with_citation_required() -> None:
    """AC-210 (in part: the stored citation): A finding needs a citation and keeps only the passage's hash."""
    with pytest.raises(ValidationFailed) as refused:
        Finding.record(
            result_id=FINDING,
            org_id=ORG,
            project_id=None,
            statement=TextField("statement", "Heat pumps are popular.", ANA),
            confidence=None,
            topic=None,
            citations=(),
            ids=iter([uuid.UUID(int=1)]),
            quotes=(),
        )
    assert refused.value.slug is ProblemType.CITATION_REQUIRED


def test_a_quote_is_at_most_500_characters_and_its_prefix_and_suffix_at_most_64() -> None:
    with pytest.raises(ValidationFailed) as long_quote:
        Quote.of("x" * 501)
    assert long_quote.value.extensions["errors"][0]["pointer"] == "/selector/exact"
    with pytest.raises(ValidationFailed) as long_prefix:
        Quote.of(PASSAGE, prefix="p" * 65)
    assert long_prefix.value.extensions["errors"][0]["pointer"] == "/selector/prefix"
    assert Quote.of("x" * 500).sha256 == quote_sha256("x" * 500)


def test_a_hash_the_client_sends_must_be_the_one_baton_computes() -> None:
    assert Quote.of(PASSAGE, client_sha256=PASSAGE_SHA).sha256 == PASSAGE_SHA
    with pytest.raises(ValidationFailed) as refused:
        Quote.of(PASSAGE, client_sha256="0" * 64)
    assert refused.value.extensions["errors"][0]["pointer"] == "/quote_sha256"


def test_a_citation_names_exactly_one_target_and_keys_it_for_the_trace_up_from_a_source() -> None:
    web = CitationTarget.of(uri="HTTPS://Stats.Example.org:443/heat-pumps/2025#table-2")
    assert web.key == "https://stats.example.org/heat-pumps/2025"
    assert CitationTarget.of(doi="10.1016/J.Energy.2025.01.002").key == "doi:10.1016/j.energy.2025.01.002"
    assert CitationTarget.of(result=REPORT_PDF).key == f"result:{REPORT_PDF}"
    with pytest.raises(ValidationFailed):
        CitationTarget.of(uri="https://stats.example.org/a", doi="10.1016/x")
    with pytest.raises(ValidationFailed):
        CitationTarget.of()


def test_the_journal_holds_each_quotes_hash_and_the_texts_hold_the_statement_and_quotes() -> None:
    found, (entry,) = finding(cited(), cited("Prices fell 3 percent.", doi="10.1016/j.energy.2025.01.002"))
    payload = entry.payload  # type: ignore[attr-defined]
    assert entry.type == "finding.recorded"  # type: ignore[attr-defined]
    assert [c["ordinal"] for c in payload["citations"]] == [1, 2]
    assert payload["citations"][0]["quote_sha256"] == PASSAGE_SHA
    assert payload["citations"][1]["target_key"] == "doi:10.1016/j.energy.2025.01.002"
    assert PASSAGE not in str(payload)
    assert "heat pump sales" not in str(payload).lower()
    stored = [field.text for field in entry.texts]  # type: ignore[attr-defined]
    assert stored[0].startswith("Heat pump sales")
    assert PASSAGE in stored
    assert (payload["confidence"], found.citations[0].finding_result_id) == ("high", FINDING)


def test_an_organization_that_keeps_hashes_only_stores_no_quote() -> None:
    found, (entry,) = finding(store_quotes=False)
    assert (found.citations[0].exact, found.citations[0].quote_sha256) == (None, PASSAGE_SHA)
    assert [field.field for field in entry.texts] == ["statement"]  # type: ignore[attr-defined]


def test_the_first_citation_is_the_primary_source_and_each_is_quoted_from_its_target() -> None:
    found, _ = finding(cited(), cited(result=REPORT_PDF))
    edges = found.edges({REPORT_PDF: NodeRef.of(NodeType.DOCUMENT, REPORT_PDF)})
    web = NodeRef.source("https://stats.example.org/heat-pumps/2025")
    me = NodeRef.of(NodeType.FINDING, FINDING)
    first, second = (NodeRef.of(NodeType.CITATION, c.id) for c in found.citations)
    assert {(str(a), r.value, str(b)) for a, r, b in edges} == {
        (str(me), "baton:cites", str(first)),
        (str(me), "baton:cites", str(second)),
        (str(first), "wasQuotedFrom", str(web)),
        (str(second), "wasQuotedFrom", f"document:{encode('res', REPORT_PDF)}"),
        (str(me), "hadPrimarySource", str(web)),
    }


# -- fact checks --------------------------------------------------------------------------------------------------


def citation(sha: str = PASSAGE_SHA, n: int = 1) -> Citation:
    found, _ = finding()
    return Citation(
        id=uuid.UUID(int=100 + n),
        finding_result_id=FINDING,
        ordinal=n,
        target=found.citations[0].target,
        retrieved_at=RETRIEVED,
        quote_sha256=sha,
    )


def test_the_passage_the_client_found_again_decides_unchanged_or_changed() -> None:
    same = observe(citation(), CitationOutcome.UNCHANGED, observed_quote=f" {PASSAGE}  ", pointer="/c/0")
    assert (same.outcome, same.observed_sha256) == (CitationOutcome.UNCHANGED, PASSAGE_SHA)
    moved = observe(citation(), CitationOutcome.CHANGED, observed_sha256="1" * 64, pointer="/c/0")
    assert moved.outcome is CitationOutcome.CHANGED
    with pytest.raises(ValidationFailed) as claimed:
        observe(citation(), CitationOutcome.UNCHANGED, observed_quote="Sales fell in 2025.", pointer="/c/0")
    assert claimed.value.extensions["errors"][0]["pointer"] == "/c/0/outcome"
    with pytest.raises(ValidationFailed):
        observe(citation(), CitationOutcome.CHANGED, observed_sha256=PASSAGE_SHA, pointer="/c/0")


def test_a_source_that_is_gone_or_unreachable_sends_no_passage() -> None:
    gone = observe(citation(), CitationOutcome.GONE, http_status=410, pointer="/c/0")
    assert (gone.outcome, gone.http_status, gone.observed_sha256) == (CitationOutcome.GONE, 410, None)
    with pytest.raises(ValidationFailed):
        observe(citation(), CitationOutcome.UNREACHABLE, observed_quote=PASSAGE, pointer="/c/0")


@pytest.mark.parametrize(
    ("outcomes", "covered_all", "expected"),
    [
        ((CitationOutcome.UNCHANGED, CitationOutcome.UNCHANGED), True, CheckOutcome.PASSED),
        ((CitationOutcome.UNCHANGED,), False, CheckOutcome.PARTIAL),
        ((CitationOutcome.UNCHANGED, CitationOutcome.CHANGED), True, CheckOutcome.FAILED),
        ((CitationOutcome.GONE,), False, CheckOutcome.FAILED),
        ((CitationOutcome.UNCHANGED, CitationOutcome.UNREACHABLE), True, CheckOutcome.FAILED),
    ],
)
def test_all_unchanged_passes_and_any_changed_gone_or_unreachable_fails(
    outcomes: tuple[CitationOutcome, ...], covered_all: bool, expected: CheckOutcome
) -> None:
    assert fact_check(outcomes, covered_all=covered_all) is expected


@pytest.mark.parametrize(
    ("outcomes", "covered_all", "expected"),
    [
        ((CitationOutcome.UNCHANGED, CitationOutcome.UNCHANGED), True, CheckOutcome.PASSED),
        ((CitationOutcome.UNCHANGED,), False, CheckOutcome.PARTIAL),
        ((CitationOutcome.UNCHANGED, CitationOutcome.CHANGED), True, CheckOutcome.FAILED),
    ],
)
def test_a_fact_check_without_an_outcome_takes_the_one_its_citations_give(
    outcomes: tuple[CitationOutcome, ...], covered_all: bool, expected: CheckOutcome
) -> None:
    assert fact_check_outcome(None, outcomes, covered_all=covered_all) is expected


def test_a_fact_check_keeps_an_outcome_its_citations_agree_with() -> None:
    assert fact_check_outcome("partial", (CitationOutcome.UNCHANGED,), covered_all=False) is CheckOutcome.PARTIAL


@pytest.mark.parametrize(
    ("sent", "outcomes", "covered_all", "follows"),
    [
        ("partial", (CitationOutcome.UNCHANGED, CitationOutcome.CHANGED), True, "failed"),
        ("passed", (CitationOutcome.UNCHANGED,), False, "partial"),
    ],
)
def test_a_fact_check_outcome_that_contradicts_its_citations_is_refused(
    sent: str, outcomes: tuple[CitationOutcome, ...], covered_all: bool, follows: str
) -> None:
    with pytest.raises(ValidationFailed) as refused:
        fact_check_outcome(sent, outcomes, covered_all=covered_all)
    assert refused.value.extensions["errors"] == [
        {"pointer": "/outcome", "message": f"these citation outcomes make the fact check {follows}"}
    ]


# -- marks --------------------------------------------------------------------------------------------------------


def test_a_changed_citation_marks_source_changed_and_a_gone_one_source_missing_since_its_check() -> None:
    changed, gone, fine = citation(n=1), citation(n=2), citation(n=3)
    for row, outcome in ((changed, CitationOutcome.CHANGED), (gone, CitationOutcome.GONE), (fine, None)):
        if outcome is not None:
            row.checked(observe(row, outcome, pointer="/c"), check_id=uuid.UUID(int=900), at=NOW)
    on = ResultLabel(uuid.UUID(int=30), ResultKind.FINDING, "EU heat pumps")
    marks = citation_marks([changed, gone, fine], on)
    assert [(m.kind, m.because, m.since, m.on) for m in marks] == [
        (MarkKind.SOURCE_CHANGED, encode("cit", changed.id), NOW, on),
        (MarkKind.SOURCE_MISSING, encode("cit", gone.id), NOW, on),
    ]


def test_an_analysis_of_an_older_dataset_version_shows_the_newer_one_and_its_time() -> None:
    orders = DatasetRef("postgres://db.acme.example:5432", "sales.public.orders")
    used, newer = uuid.UUID(int=31), uuid.UUID(int=32)
    later = NOW + dt.timedelta(days=2)
    inputs = [(used, orders, NOW)]
    on = ResultLabel(uuid.UUID(int=33), ResultKind.ANALYSIS, "orders.ipynb")
    assert [(m.kind, m.because, m.since, m.on) for m in input_marks(inputs, {orders: (newer, later)}, on)] == [
        (MarkKind.INPUT_CHANGED, encode("res", newer), later, on)
    ]
    assert input_marks(inputs, {orders: (used, NOW)}, on) == []
