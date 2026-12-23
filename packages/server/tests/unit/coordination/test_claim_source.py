"""``Claim.source``: the source a claimed resource belongs to, with its kind and name, read from the project's live
bindings when the claim is read (the Security engineer's condition), so a source the project no longer binds stops
being named; named, item and dataset claims name none (D271), and an answer reads each source once."""

import uuid

from baton_protocol.ids import encode
from baton_server.coordination.application.bodies import claim_body
from baton_server.coordination.application.claims import ClaimSpec, DatasetSpec
from baton_server.coordination.application.ports import SourceInfo
from baton_server.coordination.application.views import ClaimViews
from baton_server.coordination.domain.claims import ResourceKind
from packages.server.tests.unit.coordination.builders import PROJECT, SOURCE
from packages.server.tests.unit.coordination.fakes import MemoryClaims, MemoryItems
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, World
from packages.server.tests.unit.coordination.test_document_identity import LIBRARY, URI, document, library
from packages.server.tests.web.support import FakeReferences

OTHER_PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-cccccccccccc")


class CountedSources(MemoryClaims):
    """The world's store, counting the source reads an answer makes."""

    def __init__(self, world: World) -> None:
        self.__dict__.update(world.store.__dict__)
        self.source_reads: list[uuid.UUID] = []

    async def source(self, org_id: uuid.UUID, source_id: uuid.UUID) -> SourceInfo | None:
        self.source_reads.append(source_id)
        return await super().source(org_id, source_id)


def views_of(world: World, projects: MemoryClaims) -> ClaimViews:
    return ClaimViews(FakeReferences(), world.store, MemoryItems(), world.clock, projects=projects)


async def test_path_claims_name_their_bound_source_with_one_read_per_answer() -> None:
    world = World()
    world.store.sources[SOURCE] = SourceInfo(SOURCE, "git", frozenset({PROJECT}), "github.com/acme/payments")
    claims = [(await world.claim(ANA, f"chapters/0{n}.md")).claim for n in range(1, 4)]
    counted = CountedSources(world)
    bodies = [claim_body(view) for view in await views_of(world, counted).views(ANA, claims)]
    assert [body["source"] for body in bodies] == [
        {"id": encode("src", SOURCE), "kind": "git", "name": "github.com/acme/payments"}
    ] * 3
    assert counted.source_reads == [SOURCE]


async def test_a_source_the_project_no_longer_binds_is_not_named() -> None:
    world = World()
    held = (await world.claim(ANA, "chapters/01.md")).claim
    world.store.sources[SOURCE] = SourceInfo(SOURCE, "git", frozenset({OTHER_PROJECT}), "github.com/acme/payments")
    (view,) = await views_of(world, world.store).views(ANA, [held])
    assert claim_body(view)["source"] is None
    del world.store.sources[SOURCE]  # the source itself is gone
    (view,) = await views_of(world, world.store).views(ANA, [held])
    assert claim_body(view)["source"] is None


async def test_a_document_claim_in_a_registered_library_names_the_documents_source() -> None:
    world = World()
    library(world, alias=None)
    world.store.sources[LIBRARY] = SourceInfo(LIBRARY, "documents", frozenset({PROJECT}), "acme.sharepoint.com/pricing")
    held = (await world.service.request(ANA, document(uri=URI))).claim
    (view,) = await views_of(world, world.store).views(ANA, [held])
    assert claim_body(view)["source"] == {
        "id": encode("src", LIBRARY),
        "kind": "documents",
        "name": "acme.sharepoint.com/pricing",
    }


async def test_a_claim_no_binding_places_belongs_to_the_project_its_session_works_in() -> None:
    world = World()
    question = ClaimSpec(kind=ResourceKind.NAMED, named_kind="question", named_name="eu-pricing-de")
    alone = await world.service.request(BEN, question)
    assert ANA.session_id is not None
    world.store.session_projects[ANA.session_id] = PROJECT
    held = await world.service.request(ANA, question)
    assert (held.claim.project_id, alone.claim.project_id) == (PROJECT, None)


async def test_named_and_dataset_claims_name_no_source() -> None:
    world = World()
    world.store.sources[SOURCE] = SourceInfo(SOURCE, "dataset", frozenset({PROJECT}), "postgres://warehouse/sales")
    named = await world.service.request(
        ANA, ClaimSpec(kind=ResourceKind.NAMED, named_kind="deliverable", named_name="q4-report", project_id=PROJECT)
    )
    dataset = await world.service.request(
        BEN,
        ClaimSpec(
            kind=ResourceKind.DATASET,
            dataset=DatasetSpec(namespace="postgres://warehouse", name="sales.orders"),
            project_id=PROJECT,
        ),
    )
    counted = CountedSources(world)
    views = await views_of(world, counted).views(ANA, [named.claim, dataset.claim])
    assert [claim_body(view)["source"] for view in views] == [None, None]
    assert counted.source_reads == []
