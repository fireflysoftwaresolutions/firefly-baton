"""How a claim names its resource to people (D380, ADR 0052 decision 2): the words the revocation notice, a claim's
answer and its holder's notices put in their slots, as people read them rather than as the claim's key."""

import dataclasses

import pytest

from baton_server.coordination.domain.claims import Claim, ResourceKind
from packages.server.tests.unit.coordination.builders import path_claim, session

ANA = session("ana")
REPORT = "https://acme.sharepoint.com/sites/finance/Shared%20Documents/q4/report.md"


def claim_on(kind: ResourceKind, **resource: object) -> Claim:
    return dataclasses.replace(path_claim(ANA, "unused/**"), kind=kind, patterns=(), source_id=None, **resource)


@pytest.mark.parametrize(
    ("claim", "text"),
    [
        (path_claim(ANA, "drafts/**", "notes/**"), "drafts/**"),
        (
            claim_on(
                ResourceKind.DOC_PART,
                doc_uri=REPORT,
                part_scheme="heading",
                part_value="path=Findings",
                part_label="Findings",
            ),
            "report.md §Findings",
        ),
        (
            claim_on(ResourceKind.DOC_PART, doc_uri=REPORT, part_scheme="heading", part_value="path=Results/EU%2FUK"),
            "report.md §Results/EU/UK",
        ),
        (claim_on(ResourceKind.DOC_PART, doc_uri=REPORT, part_scheme="page", part_value="3-5"), "report.md §3-5"),
        (claim_on(ResourceKind.DOC, doc_uri=REPORT), "report.md"),
        (claim_on(ResourceKind.DOC, doc_uri="https://acme.sharepoint.com/sites/finance/q4/"), "q4/"),
        (claim_on(ResourceKind.DOC, doc_uri="reports/q4/report.md"), "reports/q4/report.md"),
        (
            claim_on(
                ResourceKind.DATASET,
                dataset_namespace="s3://acme-data",
                dataset_name="sales/2026-q4",
                partition=(("day", "2026-12-01"), ("region", "eu")),
            ),
            "sales/2026-q4 (day=2026-12-01, region=eu)",
        ),
        (
            claim_on(ResourceKind.DATASET, dataset_namespace="postgres://db:5432", dataset_name="sales.public.orders"),
            "sales.public.orders",
        ),
        (claim_on(ResourceKind.NAMED, named_key="topic:pricing"), "topic:pricing"),
    ],
    ids=[
        "path",
        "section-label",
        "section-path",
        "pages",
        "document-url",
        "folder-url",
        "document-path",
        "dataset-partition",
        "dataset",
        "named",
    ],
)
def test_a_claim_names_its_resource_the_way_people_read_it(claim: Claim, text: str) -> None:
    assert claim.resource_text() == text
