"""Each mark names the record whose own mark it is (``ResultMark.result``): the finding whose citation's fact check
failed, or the analysis that read an older dataset version. A result derived from several such records shows one
mark per mark, cause and record (R44.4, R44.5, D434).

The work is a market study of instant payout fees: findings on two countries citing one fee table that changed, and
two analyses of a merchants table, each of an older version than the newest.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.ledger.application.bodies import LedgerBodies
from baton_server.ledger.application.commands import (
    CreateTraceLink,
    GetResult,
    RecordCheck,
    RecordFinding,
    RecordResult,
)
from baton_server.ledger.application.views import FindingView
from baton_server.ledger.domain.findings import CitationTarget, NewCitation, Quote
from baton_server.ledger.domain.marks import Mark, MarkKind, merged
from baton_server.ledger.domain.results import DatasetRef, ResultDetails, ResultKind
from baton_server.ledger.domain.titles import ResultLabel
from packages.server.tests.unit.ledger.test_findings_services import fact_check_of, wire
from packages.server.tests.unit.ledger.test_ledger_services import (
    ANA,
    ANAS_SESSION,
    BEN,
    BENS_SESSION,
    CARA,
    Harness,
    principal,
)
from packages.server.tests.web.support import FakeReferences

FEE_TABLE = "https://fees.example.org/eu/instant-payouts"
RETRIEVED = dt.datetime(2026, 12, 20, 16, 5, tzinfo=dt.UTC)
MERCHANTS = DatasetRef("postgres://db.acme.example:5432", "sales.public.merchants")
NOW = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    return built


async def finding(harness: Harness, country: str, *, topic: bool = True) -> FindingView:
    passage = f"Instant payouts in {country} carry a fee of 1.5 percent."
    return await harness.finding_service.record_finding(
        RecordFinding(
            principal(ANA, session=ANAS_SESSION),
            f"{country} merchants pay 1.5 percent on instant payouts.",
            (NewCitation(CitationTarget.of(uri=FEE_TABLE), RETRIEVED, Quote.of(passage)),),
            (wire(uri=FEE_TABLE, selector={"type": "TextQuoteSelector", "exact": passage}),),
            confidence="high",
            topic=f"topic:{country} fees" if topic else None,
            project_id=harness.project,
        )
    )


async def changed(harness: Harness, view: FindingView) -> None:
    """Ben's fact check finds the fee table's passage changed."""
    evidence = fact_check_of(view, (0, "changed", {"observed_quote": "Instant payouts carry a fee of 2 percent."}))
    await harness.service.record_check(
        RecordCheck(
            principal(BEN, session=BENS_SESSION), view.finding.id, None, "failed", kind="fact_check", evidence=evidence
        )
    )


async def recorded(harness: Harness, kind: str, details: ResultDetails) -> uuid.UUID:
    view = await harness.service.record_result(
        RecordResult(principal(BEN, session=BENS_SESSION), kind, details, project_id=harness.project)
    )
    return view.result.id


async def merchants(harness: Harness, tool_ref: str) -> uuid.UUID:
    harness.clock.advance(minutes=30)
    details = ResultDetails(
        dataset=MERCHANTS, tool="lakefs", tool_ref=tool_ref, row_count=1_200, schema_digest="a" * 64
    )
    return await recorded(harness, "dataset_version", details)


async def analysis(harness: Harness, version: uuid.UUID, notebook: str, digest: str) -> uuid.UUID:
    details = ResultDetails(
        inputs=(version,),
        method_uri=f"https://notebooks.acme.example/{notebook}",
        method_sha256="c" * 64,
        output_digest=digest * 64,
    )
    return await recorded(harness, "analysis", details)


async def report_marks(harness: Harness, *uses: str) -> list[dict[str, Any]]:
    """The marks of a report derived from ``uses`` (trace nodes), as getResult answers them."""
    details = ResultDetails(
        uri="https://docs.acme.example/reports/fees.docx", document_version_id="v1", content_hash="b" * 64
    )
    report = await harness.service.record_result(
        RecordResult(principal(ANA, session=ANAS_SESSION), "report", details, project_id=harness.project)
    )
    for used in uses:
        await harness.trace.link(CreateTraceLink(principal(ANA), str(report.result.node), "wasDerivedFrom", used))
    view = await harness.service.get(GetResult(principal(CARA), report.result.id))
    return list((await LedgerBodies(FakeReferences(), harness.execution).result(view))["marks"])


def named(marks: list[dict[str, Any]]) -> list[tuple[str, str | None]]:
    return sorted((mark["mark"], mark["result"]["title"]) for mark in marks)


async def test_each_mark_names_the_finding_it_is_on(harness: Harness) -> None:
    de, fr = await finding(harness, "DE"), await finding(harness, "FR")
    for view in (de, fr):
        await changed(harness, view)
    marks = await report_marks(harness, str(de.finding.node), str(fr.finding.node))
    assert named(marks) == [("source_changed", "DE fees"), ("source_changed", "FR fees")]
    assert {mark["result"]["id"] for mark in marks} == {encode("res", de.finding.id), encode("res", fr.finding.id)}
    assert {mark["result"]["kind"] for mark in marks} == {"finding"}


async def test_two_analyses_of_one_dataset_each_keep_their_mark(harness: Harness) -> None:
    """One newer version of the merchants table marks both analyses for the same cause; the report built on both
    shows the mark once per analysis."""
    january, february = await merchants(harness, "c0ffee01"), await merchants(harness, "c0ffee02")
    churn = await analysis(harness, january, "churn.ipynb", "d")
    fees = await analysis(harness, february, "fees.ipynb", "e")
    march = await merchants(harness, "c0ffee03")
    marks = await report_marks(harness, f"result:{encode('res', churn)}", f"result:{encode('res', fees)}")
    assert named(marks) == [("input_changed", "churn.ipynb"), ("input_changed", "fees.ipynb")]
    assert {mark["because"] for mark in marks} == {encode("res", march)}


async def test_a_finding_without_a_topic_has_no_title(harness: Harness) -> None:
    nl = await finding(harness, "NL", topic=False)
    await changed(harness, nl)
    marks = await report_marks(harness, str(nl.finding.node))
    assert [(mark["result"]["id"], mark["result"]["title"]) for mark in marks] == [(encode("res", nl.finding.id), None)]


def test_merged_keeps_one_mark_per_mark_cause_and_record() -> None:
    churn = ResultLabel(uuid.UUID(int=1), ResultKind.ANALYSIS, "churn.ipynb")
    fees = ResultLabel(uuid.UUID(int=2), ResultKind.ANALYSIS, "fees.ipynb")
    cause = encode("res", uuid.UUID(int=3))
    on_churn = Mark(MarkKind.INPUT_CHANGED, cause, NOW, churn)
    on_fees = Mark(MarkKind.INPUT_CHANGED, cause, NOW, fees)
    assert merged([on_churn], [on_churn, on_fees]) == [on_churn, on_fees]
