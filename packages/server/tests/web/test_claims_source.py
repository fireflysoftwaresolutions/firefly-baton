"""``Claim.source`` over HTTP: every claim answer names the claimed resource's source while the claim's project binds
it, and stops naming it once the binding is gone; the answers validate against contracts/openapi.yaml."""

from collections.abc import AsyncIterator

import pytest

from baton_protocol.ids import encode
from baton_server.coordination.application.claims import ClaimService
from baton_server.coordination.application.ports import ClaimReader, Items, Projects, SourceInfo
from baton_server.coordination.application.views import ClaimViews
from baton_server.journal.application.api import Journal
from baton_server.shared.web.as_of import StateReads
from packages.server.tests.unit.coordination.builders import PROJECT, SOURCE
from packages.server.tests.unit.coordination.fakes import MemoryItems, MemoryPositions
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, World
from packages.server.tests.web.support import FakeReferences, answer, bearer, web_client
from packages.server.tests.web.test_coordination_claims import BEANS, CALLERS, Web, path_claim

NAME = "github.com/acme/field-survey"


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    world = World()
    world.store.sources[SOURCE] = SourceInfo(SOURCE, "git", frozenset({PROJECT}), NAME)
    references = FakeReferences()
    for who, name in ((ANA, "Ana"), (BEN, "Ben")):
        assert who.member_id is not None
        references.person(who.member_id, name)
    items = MemoryItems()
    overrides = {
        ClaimService: world.service,
        ClaimViews: ClaimViews(references, world.store, items, world.clock, projects=world.store),
        ClaimReader: world.store,
        Projects: world.store,
        Items: items,
        StateReads: StateReads(Journal(world.journal_store, world.clock, positions=MemoryPositions())),
    }
    async with web_client(*BEANS, callers=CALLERS, overrides=overrides) as client:
        yield Web(client, world)


async def test_a_claim_answers_its_source_while_the_project_binds_it(web: Web) -> None:
    created = answer(
        web.client.post("/v1/claims", json=path_claim("chapters/**"), headers=bearer("ben")), "createClaim"
    )
    source = {"id": encode("src", SOURCE), "kind": "git", "name": NAME}
    assert created["claim"]["source"] == source
    claim = created["claim"]["id"]
    assert answer(web.client.get(f"/v1/claims/{claim}", headers=bearer("ana")), "getClaim")["source"] == source
    web.world.store.sources[SOURCE] = SourceInfo(SOURCE, "git", frozenset(), NAME)  # the project unbinds it
    assert answer(web.client.get(f"/v1/claims/{claim}", headers=bearer("ana")), "getClaim")["source"] is None
    listed = answer(web.client.get("/v1/claims", headers=bearer("ana")), "listClaims")
    assert [(found["id"], found["source"]) for found in listed["items"]] == [(claim, None)]
