"""A folder that syncs a library is compared in the library's document key space (ADR 0031 decision 5, D75,
R43.5): its path claims lock the library's scope, and a path claim on a synced file and a document or part claim on
the document it syncs collide, whichever name the document claim uses."""

import dataclasses
import uuid

import pytest

from baton_server.coordination.application.claims import ClaimSpec, PartSpec
from baton_server.coordination.application.ports import DocumentHome
from baton_server.coordination.domain.claims import Mode, ResourceKind
from baton_server.coordination.domain.scope import Outcome, PathAnswer
from packages.server.tests.unit.coordination.builders import PROJECT, SOURCE
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, World
from packages.server.tests.unit.coordination.test_queue_lengths import api_of

LIBRARY = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000011b0")
BASE = "https://acme.sharepoint.com/sites/pricing/Shared%20Documents"
BASE_KEY = "https://acme.sharepoint.com/sites/pricing/shared%20documents"
REPORT = f"{BASE}/Reports/EU%20fee%20report.docx"
REPORT_KEY = f"{BASE_KEY}/reports/eu%20fee%20report.docx"
PROVIDER = "sharepoint:b!x2Fq!01ABCDEF"


def synced(world: World, *, registered: bool = True, alias: str | None = None) -> None:
    """The project's folder source syncs the pricing library; the library is a documents source of the project."""
    world.store.source_kind = "folder"
    world.store.base_uri = BASE
    if registered:
        world.store.homes[BASE] = DocumentHome(LIBRARY, "insensitive", BASE_KEY, None)
        home = DocumentHome(LIBRARY, "insensitive", REPORT_KEY, alias)
        world.store.homes[REPORT] = home
        if alias is not None:
            world.store.homes[alias] = home


def files(*patterns: str) -> ClaimSpec:
    return ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=patterns, mode=Mode.EXCLUSIVE)


def section(heading: str, *, uri: str | None = REPORT, provider: str | None = None) -> ClaimSpec:
    return ClaimSpec(
        kind=ResourceKind.DOC_PART,
        doc_uri=uri if provider is None else None,
        document=provider,
        project_id=PROJECT,
        part=PartSpec(scheme="heading", path=(heading,)),
    )


def document(uri: str) -> ClaimSpec:
    return ClaimSpec(kind=ResourceKind.DOC, doc_uri=uri, project_id=PROJECT)


async def test_a_path_claim_in_a_synced_folder_locks_the_librarys_scope_under_its_key() -> None:
    world = World()
    synced(world)
    held = await world.service.request(ANA, files("Reports/EU fee report.docx"))
    assert (held.outcome, held.claim.scope, held.claim.synced_library) == (
        Outcome.GRANT,
        f"doc:{LIBRARY}",
        BASE_KEY,
    )


@pytest.mark.parametrize("first", ["file", "section"])
async def test_a_file_claim_and_a_part_claim_on_the_document_it_syncs_collide(first: str) -> None:
    world = World()
    synced(world)
    claims = {"file": (ANA, files("Reports/EU fee report.docx")), "section": (BEN, section("3 Fees by country"))}
    later = "section" if first == "file" else "file"
    held = await world.service.request(*claims[first])
    attempt = await world.service.request(*claims[later])
    assert attempt.outcome is Outcome.DENY
    assert [claim.id for claim in attempt.conflicts] == [held.claim.id]


async def test_a_folder_claim_covers_every_document_under_it_and_nothing_beside_it() -> None:
    world = World()
    synced(world)
    await world.service.request(ANA, files("Reports/**"))
    under = await world.service.request(BEN, document(REPORT))
    beside = await world.service.request(BEN, document(f"{BASE}/Budget/plan.xlsx"))
    assert (under.outcome, beside.outcome) == (Outcome.DENY, Outcome.GRANT)


@pytest.mark.parametrize("first", ["file", "section"])
async def test_a_document_named_by_its_provider_id_collides_with_the_file_that_syncs_it(first: str) -> None:
    world = World()
    synced(world, alias=PROVIDER)
    claims = {
        "file": (ANA, files("reports/eu FEE report.docx")),
        "section": (BEN, section("3 Fees by country", provider=PROVIDER)),
    }
    later = "section" if first == "file" else "file"
    held = await world.service.request(*claims[first])
    attempt = await world.service.request(*claims[later])
    assert attempt.outcome is Outcome.DENY
    assert [claim.id for claim in attempt.conflicts] == [held.claim.id]


async def test_a_folder_syncing_a_library_that_is_no_source_shares_the_scope_of_its_address() -> None:
    world = World()
    synced(world, registered=False)
    held = await world.service.request(ANA, files("Reports/EU fee report.docx"))
    assert (held.claim.scope, held.claim.synced_library) == ("doc:https://acme.sharepoint.com", BASE)
    attempt = await world.service.request(BEN, document(REPORT))
    assert attempt.outcome is Outcome.DENY


async def test_a_folder_that_syncs_nothing_keeps_its_own_path_scope() -> None:
    world = World()
    world.store.source_kind = "folder"
    held = await world.service.request(ANA, files("Reports/EU fee report.docx"))
    assert (held.claim.scope, held.claim.synced_library) == (f"path:{SOURCE}", None)


async def test_the_api_check_finds_a_part_claim_on_the_document_a_synced_file_maps_to() -> None:
    world = World()
    synced(world)
    # a project whose policy needs claims on documents and their parts, so its checks test them (R8.5)
    world.store.policy = dataclasses.replace(
        world.store.policy, kinds_needing_claims=(*world.store.policy.kinds_needing_claims, "doc", "doc_part")
    )
    held = await world.service.request(BEN, section("3 Fees by country"))

    result = await api_of(world).check(
        ANA,
        source_id=SOURCE,
        branch=None,
        paths=["Reports/EU fee report.docx"],
        mode=Mode.EXCLUSIVE,
        resources=[document(REPORT)],
    )

    answers = {(answer.path, answer.answer) for answer in result.paths}
    assert ("Reports/EU fee report.docx", PathAnswer.OK) in answers  # the path check alone misses it
    assert [claim.id for answer in result.paths if answer.resource is not None for claim in answer.claims] == [
        held.claim.id
    ]
