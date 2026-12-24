"""What an item still needs before it is done (R41.4, R44.3, R49.5): its template's required checks passed by someone
independent on its live results, then its required approvals by role, named as the single-step procedure's gate names
them; no reason replaces either."""

import uuid

from baton_server.execution.domain.procedures import (
    CheckFact,
    RequiredApproval,
    RequiredCheck,
    ResultFact,
    StepFacts,
    TemplateRequirements,
    done_needs,
)

VERSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000d1")
OLD_VERSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000d0")
LEGAL = TemplateRequirements(checks=(RequiredCheck("legal-review", None, 1),))
DOCUMENT = TemplateRequirements(
    checks=(RequiredCheck("peer_review", "document_version", 1),), approvals=(RequiredApproval(1, "contributor"),)
)


def check(kind: str, *, on: uuid.UUID = VERSION, passed: bool = True, independent: bool = True) -> CheckFact:
    return CheckFact(uuid.uuid4(), kind, on, passed, independent)


def details(template: TemplateRequirements, facts: StepFacts) -> list[str]:
    return [need.detail for need in done_needs(template, facts)]


def test_an_organizations_check_kind_its_template_requires_is_named_until_one_passes() -> None:
    """AC-248 (R44.3): without a passed legal-review, done is refused naming legal-review; with one it may be done."""
    results = (ResultFact(VERSION, "document_version", "recorded"),)

    assert details(LEGAL, StepFacts(results=results)) == ["1 passed legal-review check by someone independent"]
    assert details(LEGAL, StepFacts(results=results, checks=(check("legal-review"),))) == []


def test_a_failed_or_self_run_check_or_one_on_a_superseded_result_does_not_count() -> None:
    results = (
        ResultFact(VERSION, "document_version", "recorded"),
        ResultFact(OLD_VERSION, "document_version", "superseded"),
    )
    not_counted = (
        check("peer_review", passed=False),
        check("peer_review", independent=False),
        check("peer_review", on=OLD_VERSION),
    )

    assert details(DOCUMENT, StepFacts(results=results, checks=not_counted, approvals=(("contributor", 1),))) == [
        "1 passed peer_review check on document_version by someone independent"
    ]


def test_a_document_needs_its_peer_review_and_a_contributors_approval_and_then_nothing() -> None:
    """AC-202 (R41.4): the peer review and the approval are named, in the template's order, until both are given."""
    results = (ResultFact(VERSION, "document_version", "recorded"),)

    assert details(DOCUMENT, StepFacts(results=results)) == [
        "1 passed peer_review check on document_version by someone independent",
        "1 approval by contributor",
    ]
    given = StepFacts(results=results, checks=(check("peer_review"),), approvals=(("contributor", 1),))
    assert details(DOCUMENT, given) == []
