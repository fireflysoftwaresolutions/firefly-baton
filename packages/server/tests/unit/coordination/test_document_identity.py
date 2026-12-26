"""Documents inside a registered library (ADR 0031 decisions 2 and 5, claims.md "Documents, parts and datasets"):
a claim names a document by URI or by provider id; inside a library of the claim's project the URI resolves through
the library's aliases before the overlap test, so both names are one resource, and every document and part claim of
the library locks one scope, ``doc:<source uuid>``. Outside a library nothing changes."""

import uuid

from baton_server.coordination.application.claims import ClaimSpec, PartSpec
from baton_server.coordination.application.ports import DocumentHome
from baton_server.coordination.domain.claims import ResourceKind
from baton_server.coordination.domain.scope import Outcome
from packages.server.tests.unit.coordination.builders import PROJECT
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, World

LIBRARY = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000011b0")
URI = "https://acme.sharepoint.com/sites/pricing/EU%20fee%20report.docx"
KEY = "https://acme.sharepoint.com/sites/pricing/eu%20fee%20report.docx"
PROVIDER = "sharepoint:b!x2Fq!01ABCDEF"


def document(*, uri: str | None = None, provider: str | None = None, project: uuid.UUID | None = PROJECT) -> ClaimSpec:
    return ClaimSpec(kind=ResourceKind.DOC, doc_uri=uri, document=provider, project_id=project)


def section(heading: str, *, uri: str | None = None, provider: str | None = None) -> ClaimSpec:
    return ClaimSpec(
        kind=ResourceKind.DOC_PART,
        doc_uri=uri,
        document=provider,
        project_id=PROJECT,
        part=PartSpec(scheme="heading", path=(heading,)),
    )


def library(world: World, *, alias: str | None) -> None:
    home = DocumentHome(source_id=LIBRARY, path_case="insensitive", uri_key=KEY, provider_id=alias)
    world.store.homes[URI] = home
    world.store.homes[URI.replace("EU%20fee", "eu%20FEE")] = home
    if alias is not None:
        world.store.homes[alias] = home


async def test_a_claim_by_uri_and_a_claim_by_provider_id_are_one_document_once_the_alias_is_learned() -> None:
    world = World()
    library(world, alias=PROVIDER)
    held = await world.service.request(ANA, document(uri=URI))
    assert (held.claim.scope, held.claim.doc_uri, held.claim.source_id) == (f"doc:{LIBRARY}", PROVIDER, LIBRARY)

    attempt = await world.service.request(BEN, section("3 Fees by country", provider=PROVIDER))

    assert attempt.outcome is Outcome.DENY
    assert [claim.id for claim in attempt.conflicts] == [held.claim.id]


async def test_without_an_alias_a_uri_is_compared_by_its_key_in_the_library_whatever_its_case() -> None:
    world = World()
    library(world, alias=None)
    held = await world.service.request(ANA, document(uri=URI))
    assert (held.claim.scope, held.claim.doc_uri) == (f"doc:{LIBRARY}", KEY)

    attempt = await world.service.request(BEN, document(uri=URI.replace("EU%20fee", "eu%20FEE")))

    assert attempt.outcome is Outcome.DENY


async def test_a_document_outside_every_library_keeps_the_scope_of_its_address() -> None:
    world = World()
    granted = await world.service.request(ANA, document(uri="https://docs.example.org/brief.docx", project=None))
    assert (granted.claim.scope, granted.claim.source_id) == ("doc:https://docs.example.org", None)
