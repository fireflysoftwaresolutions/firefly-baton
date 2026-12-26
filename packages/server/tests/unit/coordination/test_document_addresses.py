"""Documents and their parts collide by their addresses (R3.4, R2.5, R43.6): a document's URI is compared after
normalization, a folder covers the documents under it, and two sections overlap only when one heading path holds the
other. The claim service decides each from the address alone; it has no port that reads a document's content."""

from baton_server.coordination.application.claims import ClaimSpec, PartSpec
from baton_server.coordination.domain.claims import ClaimState, ResourceKind
from baton_server.coordination.domain.scope import Outcome
from packages.server.tests.unit.coordination.builders import PROJECT
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, CAI, World, principal

REPORT = "https://docs.acme.example/market-study/report.docx"
RAJ = principal("raj")


def document(uri: str) -> ClaimSpec:
    return ClaimSpec(kind=ResourceKind.DOC, doc_uri=uri, project_id=PROJECT)


def section(*heading: str) -> ClaimSpec:
    part = PartSpec(scheme="heading", path=heading)
    return ClaimSpec(kind=ResourceKind.DOC_PART, doc_uri=REPORT, project_id=PROJECT, part=part)


async def test_a_document_named_with_another_case_port_and_fragment_is_the_held_document() -> None:
    """AC-471: Document URIs are compared after normalization."""
    world = World()
    held = await world.service.request(ANA, document(REPORT))
    attempt = await world.service.request(
        BEN, document("HTTPS://Docs.Acme.example:443/market-study/report.docx#prices")
    )
    assert attempt.outcome is Outcome.DENY
    assert [claim.id for claim in attempt.conflicts] == [held.claim.id]
    assert (world.store.rows[attempt.claim.id].doc_uri, attempt.conflicts[0].doc_uri) == (REPORT, REPORT)


async def test_a_folder_of_documents_conflicts_with_a_document_held_under_it() -> None:
    """AC-471: Document URIs are compared after normalization."""
    world = World()
    held = await world.service.request(ANA, document(REPORT))
    folder = await world.service.request(BEN, document("https://docs.acme.example/market-study/"))
    assert folder.outcome is Outcome.DENY
    assert [claim.id for claim in folder.conflicts] == [held.claim.id]
    archive = await world.service.request(RAJ, document("https://docs.acme.example/archive/"))
    beside = await world.service.request(CAI, document("https://docs.acme.example/archive-2023/notes.docx"))
    assert (archive.outcome, beside.outcome) == (Outcome.GRANT, Outcome.GRANT), "a name that only starts like it"


async def test_sections_overlap_by_their_heading_paths_only() -> None:
    """AC-508: Parts overlap by their addresses, never by contents."""
    world = World()
    europe = await world.service.request(ANA, section("Market sizing", "Europe"))
    germany = await world.service.request(BEN, section("Market sizing", "Germany"))
    sizing = await world.service.request(CAI, section("Market sizing"))
    assert germany.outcome is Outcome.GRANT
    assert world.store.rows[germany.claim.id].state is ClaimState.GRANTED
    assert sizing.outcome is Outcome.DENY
    assert {claim.id for claim in sizing.conflicts} == {europe.claim.id, germany.claim.id}
