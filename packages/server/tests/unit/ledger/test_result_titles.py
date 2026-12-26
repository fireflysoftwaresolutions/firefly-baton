"""A result as people name it (``ResultRef.title``): from its details by kind, never from a finding's statement, cut
to 200 characters.

The examples are a market study's records first (findings, a report, a dataset and its analysis), then a software
team's (a commit, a pull request, a deployment)."""

import uuid

import pytest

from baton_server.ledger.domain.results import DatasetRef, ResultDetails, ResultKind
from baton_server.ledger.domain.titles import (
    TITLE_LIMIT,
    ResultLabel,
    check_parts,
    result_parts,
    result_title,
    result_words,
)


@pytest.mark.parametrize(
    ("kind", "details", "title"),
    [
        (ResultKind.DECISION, ResultDetails(question="Which fee table do we quote?"), "Which fee table do we quote?"),
        (
            ResultKind.ANALYSIS,
            ResultDetails(method_uri="https://git.acme.example/notebooks/eu-fees.ipynb"),
            "eu-fees.ipynb",
        ),
        (
            ResultKind.DATASET_VERSION,
            ResultDetails(dataset=DatasetRef("s3://acme-data", "payouts/fees")),
            "payouts/fees",
        ),
        (
            ResultKind.DOCUMENT_VERSION,
            ResultDetails(uri="https://docs.acme.example/studies/fees/framing.md"),
            "framing.md",
        ),
        (
            ResultKind.REPORT,
            ResultDetails(uri="https://docs.acme.example/reports/EU%20pricing.docx"),
            "EU pricing.docx",
        ),
        (ResultKind.DECK, ResultDetails(uri="https://docs.acme.example/decks/q4-board.pptx/"), "q4-board.pptx"),
        (ResultKind.FILE, ResultDetails(path="docs/fees/de.md"), "docs/fees/de.md"),
        (ResultKind.COMMIT, ResultDetails(sha="3cff637466e3a1b2c3d4e5f60718293a4b5c6d7e"), "3cff637466e3"),
        (ResultKind.PULL_REQUEST, ResultDetails(number=42), "#42"),
        (ResultKind.RELEASE_TAG, ResultDetails(tag="v26.12.0"), "v26.12.0"),
        (
            ResultKind.DEPLOYMENT,
            ResultDetails(environment="production", deploy_version="26.12.0"),
            "production 26.12.0",
        ),
        (ResultKind.CI_RUN, ResultDetails(system="github", run_id="12345"), "github 12345"),
        (ResultKind.TEST_REPORT, ResultDetails(format="junit"), "junit"),
    ],
)
def test_each_kind_is_named_from_its_own_details(kind: ResultKind, details: ResultDetails, title: str) -> None:
    assert result_title(kind, details, None) == title


def test_a_finding_is_named_by_its_topic_or_question_without_the_prefix() -> None:
    details = ResultDetails()
    assert result_title(ResultKind.FINDING, details, "topic:DE fees") == "DE fees"
    assert (
        result_title(ResultKind.FINDING, details, "question:Do merchants pay the fee?") == "Do merchants pay the fee?"
    )


def test_a_finding_without_a_topic_has_no_title() -> None:
    """Its statement is the author's text and never becomes a name (D434)."""
    assert result_title(ResultKind.FINDING, ResultDetails(), None) is None


def test_a_result_whose_details_name_nothing_has_no_title() -> None:
    assert result_title(ResultKind.REPORT, ResultDetails(uri="https://docs.acme.example/"), None) is None
    assert result_title(ResultKind.DEPLOYMENT, ResultDetails(), None) is None


def test_a_long_name_is_cut_to_200_characters() -> None:
    question = "Which of the forty fee tables " + "x" * 300
    title = result_title(ResultKind.DECISION, ResultDetails(question=question), None)
    assert (TITLE_LIMIT, title) == (200, question[:200])


@pytest.mark.parametrize(
    ("kind", "title", "words"),
    [
        (ResultKind.REPORT, "EU pricing.docx", "report EU pricing.docx"),
        (ResultKind.DATASET_VERSION, "payouts/fees", "dataset version payouts/fees"),
        (ResultKind.COMMIT, "3cff637466e3", "commit 3cff637466e3"),
        (ResultKind.CI_RUN, "github 812", "CI run github 812"),
        (ResultKind.FINDING, None, "a finding"),
        (ResultKind.ANALYSIS, None, "an analysis"),
    ],
)
def test_a_result_in_words_is_its_kind_then_its_title_or_its_kind_alone(
    kind: ResultKind, title: str | None, words: str
) -> None:
    """How baton's own texts name a result, an approval request's subject among them."""
    assert result_words(ResultLabel(uuid.UUID(int=1), kind, title)) == words


@pytest.mark.parametrize(
    ("kind", "title", "parts"),
    [
        (ResultKind.REPORT, "EU pricing.docx", ("report ", "EU pricing.docx")),
        (ResultKind.FINDING, "fee caps", ("finding ", "fee caps")),
        (ResultKind.CI_RUN, "github 812", ("CI run ", "github 812")),
        (ResultKind.COMMIT, "3cff637466e3", ("commit 3cff637466e3", None)),
        (ResultKind.PULL_REQUEST, "#42", ("pull request #42", None)),
        (ResultKind.TEST_REPORT, "junit", ("test report junit", None)),
        (ResultKind.FINDING, None, ("a finding", None)),
    ],
)
def test_a_results_title_someone_chose_stands_apart_from_baton_s_words(
    kind: ResultKind, title: str | None, parts: tuple[str, str | None]
) -> None:
    """For a slot that quotes what a person or an agent chose: a title they wrote stands apart; one baton derives from
    a value it validates (a commit's sha, a pull request's number, a test report's format) is baton's words."""
    assert result_parts(ResultLabel(uuid.UUID(int=1), kind, title)) == parts


def test_a_check_names_the_title_of_the_result_it_checks_apart() -> None:
    report = ResultLabel(uuid.UUID(int=1), ResultKind.REPORT, "EU pricing.docx")
    commit = ResultLabel(uuid.UUID(int=2), ResultKind.COMMIT, "3cff637466e3")

    assert check_parts("peer_review", "passed", report) == ("peer review passed on report ", "EU pricing.docx")
    assert check_parts("tests", "failed", commit) == ("tests failed on commit 3cff637466e3", None)
