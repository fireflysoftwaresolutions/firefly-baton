"""What a step approval request shows the member it is addressed to (``ApproverInputs``, ADR 0032 decision 5, R37.9,
R44.7): the inputs the step's own results were derived from, how many of them the member wrote and which, and what
the step approves that the member produced. The same results give the step's marks.

The work is AC-276's market study: the report under the step "review and approve" was written by Ana's agent from two
findings, "DE fees" by Ana and "NL fees" by Ben; Lea, who started the run, wrote none of them.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.ledger.application.bodies import LedgerBodies
from baton_server.ledger.application.commands import (
    ApproveResult,
    CreateTraceLink,
    GetResult,
    RecordCheck,
    RecordFinding,
    RecordResult,
)
from baton_server.ledger.application.views import FindingView
from baton_server.ledger.domain.approvals import Approval, ApproverWrote, TargetKind, Verdict
from baton_server.ledger.domain.findings import CitationTarget, NewCitation, Quote
from baton_server.ledger.domain.results import ResultDetails
from baton_server.shared.kernel.events import TextField
from packages.server.tests.unit.ledger.test_findings_services import approve, fact_check_of, wire
from packages.server.tests.unit.ledger.test_ledger_services import (
    AGENT,
    ANA,
    ANAS_SESSION,
    BEN,
    BENS_SESSION,
    CARA,
    LEA,
    ORG,
    OUTSIDER,
    STEP,
    Harness,
    principal,
)
from packages.server.tests.web.support import FakeReferences

WRITING = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-57e900000002")
RETRIEVED = dt.datetime(2026, 12, 20, 16, 5, tzinfo=dt.UTC)


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    review = built.execution.sites[STEP]
    built.execution.sites[WRITING] = dataclasses.replace(review, kind_of_work="writing")
    return built


async def finding(harness: Harness, who: uuid.UUID, session: uuid.UUID, country: str) -> FindingView:
    page = f"https://fees.example.org/{country.lower()}/instant-payouts"
    passage = f"Instant payouts in {country} carry a fee of 1.5 percent."
    command = RecordFinding(
        principal(who, session=session),
        f"{country} merchants pay 1.5 percent on instant payouts.",
        (NewCitation(CitationTarget.of(uri=page), RETRIEVED, Quote.of(passage)),),
        (wire(uri=page, selector={"type": "TextQuoteSelector", "exact": passage}),),
        confidence="high",
        topic=f"topic:{country} fees",
        project_id=harness.project,
    )
    return await harness.finding_service.record_finding(command)


async def report(harness: Harness, step: uuid.UUID, *uses: FindingView, version: str = "v6") -> uuid.UUID:
    """The study's report, written by Ana's agent under ``step`` and derived from ``uses``."""
    written = await harness.service.record_result(
        RecordResult(
            principal(ANA, session=ANAS_SESSION, agent=AGENT),
            "report",
            ResultDetails(
                uri="https://docs.acme.example/reports/EU%20pricing.docx",
                document_version_id=version,
                content_hash="c" * 64,
            ),
            step_id=step,
        )
    )
    for used in uses:
        await harness.trace.link(
            CreateTraceLink(principal(ANA), str(written.result.node), "wasDerivedFrom", str(used.finding.node))
        )
    return written.result.id


def ref(result_id: uuid.UUID, kind: str, title: str | None) -> dict[str, Any]:
    return {"id": encode("res", result_id), "kind": kind, "title": title}


@dataclasses.dataclass
class Study:
    de: FindingView
    nl: FindingView
    report: uuid.UUID


@pytest.fixture
async def study(harness: Harness) -> Study:
    de = await finding(harness, ANA, ANAS_SESSION, "DE")
    nl = await finding(harness, BEN, BENS_SESSION, "NL")
    return Study(de, nl, await report(harness, STEP, de, nl))


async def inputs_of(harness: Harness, member: uuid.UUID, step: uuid.UUID = STEP) -> dict[str, Any]:
    """The inputs as the member reads them in their own step approval request; every member here sees the project."""
    found = await harness.api.approver_inputs(principal(member), step, harness.project, member)
    assert found is not None, "a member of the run's project reads their inputs"
    return found


async def test_a_reader_who_cannot_see_the_project_gets_no_inputs(harness: Harness, study: Study) -> None:
    """A step approval request stays readable to its addressee and its run's owner once their access to the project
    ends, but the inputs name the project's results: the ledger answers none to a reader who cannot see it now, as it
    answers 404 for those results (R1.5)."""
    assert await harness.api.approver_inputs(principal(OUTSIDER), STEP, harness.project, BEN) is None


PROJECTLESS = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-57e900000003")


async def test_a_step_of_a_run_in_no_project_answers_its_inputs_to_any_member_of_the_organization(
    harness: Harness,
) -> None:
    """A run need not be in a project, and nothing about its results then depends on a project role: Olga, who sees
    none of the study's project, reads the inputs Ben wrote for a step of such a run in her own approval request."""
    harness.execution.sites[PROJECTLESS] = dataclasses.replace(harness.execution.sites[STEP], project_id=None)
    notes = await source(harness, "fees-notes.md", project=False)
    summary = await source(harness, "summary.md", step=PROJECTLESS)
    await derive(harness, summary, notes)
    found = await harness.api.approver_inputs(principal(OUTSIDER), PROJECTLESS, None, BEN)
    assert found is not None, "no project role decides what a run in no project shows"
    assert (found["inputs"], found["wrote_count"]) == (1, 1)


async def test_the_requester_wrote_none_of_the_inputs(harness: Harness, study: Study) -> None:
    assert await inputs_of(harness, LEA) == {"inputs": 2, "wrote_count": 0, "wrote": [], "produced": []}


async def test_the_approver_who_wrote_an_input_sees_it_named(harness: Harness, study: Study) -> None:
    assert await inputs_of(harness, BEN) == {
        "inputs": 2,
        "wrote_count": 1,
        "wrote": [ref(study.nl.finding.id, "finding", "NL fees")],
        "produced": [],
    }


async def test_the_writer_of_the_report_sees_what_they_produced(harness: Harness, study: Study) -> None:
    """Ana's agent wrote the report, so it is Ana's: approving it would answer 409 self-approval (R33.6)."""
    found = await inputs_of(harness, ANA)
    assert (found["wrote"], found["produced"]) == (
        [ref(study.de.finding.id, "finding", "DE fees")],
        [ref(study.report, "report", "EU pricing.docx")],
    )


async def test_the_runner_of_a_check_on_the_report_produced_what_it_approves(harness: Harness, study: Study) -> None:
    await harness.service.record_check(
        RecordCheck(principal(CARA), study.report, None, "passed", kind="peer_review", evidence={})
    )
    assert (await inputs_of(harness, CARA))["produced"] == [ref(study.report, "report", "EU pricing.docx")]


async def test_an_input_reached_twice_counts_once_and_an_older_version_of_the_report_is_no_input(
    harness: Harness, study: Study
) -> None:
    """A newer version of the report supersedes v6 (``wasDerivedFrom`` the older version) and uses DE fees again
    through v6 and directly: still the two findings, each once."""
    newer = await harness.service.record_result(
        RecordResult(
            principal(ANA, session=ANAS_SESSION, agent=AGENT),
            "report",
            ResultDetails(
                uri="https://docs.acme.example/reports/EU%20pricing.docx",
                document_version_id="v7",
                content_hash="d" * 64,
            ),
            step_id=STEP,
            supersedes=study.report,
        )
    )
    await harness.trace.link(
        CreateTraceLink(principal(ANA), str(newer.result.node), "wasDerivedFrom", str(study.de.finding.node))
    )
    found = await inputs_of(harness, BEN)
    assert (found["inputs"], found["wrote_count"]) == (2, 1)


async def test_inputs_and_marks_read_the_same_results(harness: Harness) -> None:
    """A report recorded only under the writing step leaves the review step with no results of its own: no inputs and
    no marks there, while the writing step shows both (Review Focus 1 of the run view plan)."""
    de = await finding(harness, ANA, ANAS_SESSION, "DE")
    await report(harness, WRITING, de)
    changed = fact_check_of(de, (0, "changed", {"observed_quote": "Instant payouts in DE carry a fee of 2 percent."}))
    await harness.service.record_check(
        RecordCheck(
            principal(BEN, session=BENS_SESSION), de.finding.id, None, "failed", kind="fact_check", evidence=changed
        )
    )
    review_marks = await harness.api.step_marks(ORG, STEP, harness.project)
    writing_marks = await harness.api.step_marks(ORG, WRITING, harness.project)
    assert ((await inputs_of(harness, LEA))["inputs"], review_marks) == (0, [])
    assert ((await inputs_of(harness, LEA, WRITING))["inputs"], len(writing_marks)) == (1, 1)


async def source(harness: Harness, name: str, *, step: uuid.UUID | None = None, project: bool = True) -> uuid.UUID:
    """A source document Ben wrote: in the study's project, under ``step`` when given, or in no project."""
    written = await harness.service.record_result(
        RecordResult(
            principal(BEN, session=BENS_SESSION),
            "document_version",
            ResultDetails(
                uri=f"https://docs.acme.example/sources/{name}", document_version_id="v1", content_hash="e" * 64
            ),
            project_id=harness.project if project and step is None else None,
            step_id=step,
        )
    )
    return written.result.id


async def derive(harness: Harness, result: uuid.UUID, *sources: uuid.UUID) -> None:
    for used in sources:
        await harness.trace.link(
            CreateTraceLink(
                principal(ANA), f"document:{encode('res', result)}", "wasDerivedFrom", f"document:{encode('res', used)}"
            )
        )


async def test_a_result_of_the_step_itself_is_never_one_of_its_inputs(harness: Harness, study: Study) -> None:
    """A chart recorded under the same step that the report uses is what the step approves, not an input of it."""
    chart = await source(harness, "fees-chart.png", step=STEP)
    await derive(harness, study.report, chart)
    found = await inputs_of(harness, BEN)
    assert (found["inputs"], found["wrote_count"]) == (2, 1)
    assert found["produced"] == [ref(chart, "document_version", "fees-chart.png")]


async def test_only_inputs_in_the_runs_project_count(harness: Harness, study: Study) -> None:
    elsewhere = await source(harness, "notes.md", project=False)
    await derive(harness, study.report, elsewhere)
    assert (await inputs_of(harness, BEN))["inputs"] == 2


async def test_the_inputs_the_member_wrote_list_the_first_20_oldest_first_and_count_all(
    harness: Harness, study: Study
) -> None:
    sources = []
    for number in range(21):
        harness.clock.advance(minutes=1)
        sources.append(await source(harness, f"interview-{number:02}.md"))
    await derive(harness, study.report, *sources)
    found = await inputs_of(harness, BEN)
    assert (found["inputs"], found["wrote_count"], len(found["wrote"])) == (23, 22, 20)
    assert [written["id"] for written in found["wrote"]] == [encode("res", study.nl.finding.id)] + [
        encode("res", made) for made in sources[:19]
    ]


# -- what an approval keeps (Approval.approver_wrote, D454) -----------------------------------------------------------


def wrote(*inputs: tuple[uuid.UUID, str, str | None, int]) -> dict[str, Any]:
    return {
        "count": len(inputs),
        "inputs": [{"result": ref(result, kind, title), "version": version} for result, kind, title, version in inputs],
    }


async def test_an_approval_of_the_step_keeps_the_inputs_its_approver_wrote(harness: Harness, study: Study) -> None:
    body = await approve(harness, BEN, BENS_SESSION)
    (entry,) = harness.entries("approval.recorded")
    listed = await harness.api.step_approvals(ORG, [STEP])
    assert body["approver_wrote"] == wrote((study.nl.finding.id, "finding", "NL fees", 1))
    assert listed[STEP][0]["approver_wrote"] == body["approver_wrote"]
    assert entry.payload["approver_wrote"] == {
        "count": 1,
        "inputs": [{"result": str(study.nl.finding.id), "version": 1}],
    }


async def test_an_approver_who_wrote_none_of_the_inputs_is_recorded_with_none(harness: Harness, study: Study) -> None:
    body = await approve(harness, LEA, None)
    (entry,) = harness.entries("approval.recorded")
    assert (body["approver_wrote"], entry.payload["approver_wrote"]) == (
        {"count": 0, "inputs": []},
        {"count": 0, "inputs": []},
    )


async def test_a_rejection_records_no_inputs(harness: Harness, study: Study) -> None:
    body = await approve(harness, LEA, None, verdict=Verdict.REJECTED, reason="The DE figure needs the new fee table.")
    (entry,) = harness.entries("approval.recorded")
    assert (body["approver_wrote"], "approver_wrote" in entry.payload) == (None, False)


async def test_an_approval_of_a_report_keeps_the_inputs_as_they_were_when_it_was_given(
    harness: Harness, study: Study
) -> None:
    """AC-427: a finding Ben writes later that the report also uses changes no approval he already gave."""
    review = await harness.service.record_check(
        RecordCheck(principal(CARA), study.report, None, "passed", kind="peer_review", evidence={})
    )
    await harness.service.decide(
        ApproveResult(principal(BEN, session=BENS_SESSION), study.report, evidence=(review.check.id,), covers_version=2)
    )
    later = await finding(harness, BEN, BENS_SESSION, "BE")
    await harness.trace.link(
        CreateTraceLink(
            principal(ANA), f"document:{encode('res', study.report)}", "wasDerivedFrom", str(later.finding.node)
        )
    )
    view = await harness.service.get(GetResult(principal(LEA), study.report))
    body = await LedgerBodies(FakeReferences(), harness.execution).result(view)
    assert [approval["approver_wrote"] for approval in body["approvals"]] == [
        wrote((study.nl.finding.id, "finding", "NL fees", 1))
    ]


@pytest.mark.parametrize(
    ("target_kind", "verdict", "kept"),
    [
        (TargetKind.STEP, Verdict.APPROVED, True),
        (TargetKind.RESULT, Verdict.APPROVED, True),
        (TargetKind.STEP, Verdict.REJECTED, False),
        (TargetKind.PLAN, Verdict.APPROVED, False),
        (TargetKind.ITEM, Verdict.APPROVED, False),
    ],
)
def test_only_an_approval_of_a_result_or_a_step_keeps_its_approvers_inputs(
    target_kind: TargetKind, verdict: Verdict, kept: bool
) -> None:
    wrote = ApproverWrote(1, ((uuid.UUID(int=5), 2),))
    reason = TextField("reason", "The DE figure needs the new fee table.", LEA)
    approval, drafts = Approval.record(
        id=uuid.UUID(int=1),
        org_id=ORG,
        target_kind=target_kind,
        target_id=uuid.UUID(int=2),
        verdict=verdict,
        approver=principal(LEA).attribution(),
        now=RETRIEVED,
        reason=reason,
        approver_wrote=wrote,
    )
    assert (approval.approver_wrote, "approver_wrote" in drafts[0].payload) == (
        (wrote, True) if kept else (None, False)
    )
