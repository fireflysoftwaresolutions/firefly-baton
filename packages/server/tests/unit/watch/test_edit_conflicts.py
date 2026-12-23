"""The watch's conflict read over coordination's own claim rules in memory (R47.3, R43.5): a watched save is an
exclusive edit of the whole file, so another member's exclusive or shared claim on the file, or on the document a
synced folder maps it to, is in the way; the member's own claims, intent claims and exempt paths are not."""

from typing import Any, cast

from pyfly.container import Provider

from baton_server.coordination.application.api import CoordinationApi
from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.domain.claims import Mode, ResourceKind
from baton_server.integration.watch.gateways import CoordinationEditConflicts
from baton_server.integration.watch.observations import document_uri
from packages.server.tests.unit.coordination.builders import PROJECT, SOURCE
from packages.server.tests.unit.coordination.test_claim_service import ANA, BEN, World, principal
from packages.server.tests.unit.coordination.test_queue_lengths import api_of
from packages.server.tests.unit.coordination.test_synced_folders import BASE, section, synced

BENS_DEVICE = principal("ben", session=False)
"""Ben's device token: his member, no session (the companion runs outside any session)."""


class Api:
    def __init__(self, api: CoordinationApi) -> None:
        self._api = api

    def get(self) -> CoordinationApi:
        return self._api


def conflicts(world: World) -> CoordinationEditConflicts:
    return CoordinationEditConflicts(cast("Provider[CoordinationApi]", Api(api_of(world))))


def files(*patterns: str, mode: Mode = Mode.EXCLUSIVE) -> ClaimSpec:
    return ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=patterns, mode=mode)


async def check(world: World, *paths: str, documents: dict[str, str] | None = None) -> list[Any]:
    return await conflicts(world).check(
        BENS_DEVICE, source_id=SOURCE, project_id=PROJECT, paths=list(paths), documents=documents or {}
    )


async def test_another_members_exclusive_claim_on_the_file_is_in_the_way_with_its_conflict_body() -> None:
    world = World()
    world.store.source_kind = "folder"
    held = await world.service.request(ANA, files("pricing/**"))
    (answer,) = await check(world, "pricing/eu.xlsx")
    (holder,) = answer.held_by
    assert (answer.exempt, holder.claim_id, holder.member_id, holder.session_id) == (
        False,
        held.claim.id,
        ANA.member_id,
        ANA.session_id,
    )
    assert (holder.body["mode"], holder.body["patterns"], holder.body["lease_class"]) == (
        "exclusive",
        ["pricing/**"],
        "session",
    )


async def test_a_shared_claim_is_in_the_way_and_an_intent_claim_is_not() -> None:
    world = World()
    world.store.source_kind = "folder"
    shared = await world.service.request(ANA, files("pricing/eu.xlsx", mode=Mode.SHARED))
    await world.service.request(principal("cai"), files("pricing/eu.xlsx", mode=Mode.INTENT))
    (answer,) = await check(world, "pricing/eu.xlsx")
    assert [holder.claim_id for holder in answer.held_by] == [shared.claim.id]


async def test_the_members_own_session_claims_are_not_in_the_way_of_their_device() -> None:
    world = World()
    world.store.source_kind = "folder"
    await world.service.request(BEN, files("drafts/**"))
    (answer,) = await check(world, "drafts/a.md")
    assert answer.held_by == ()


async def test_an_exempt_path_is_said_so_and_meets_no_claim() -> None:
    world = World()
    world.store.source_kind = "folder"
    await world.service.request(ANA, files("exports/**"))
    exempt, plain = await check(world, "exports/build/report.pdf", "exports/q4.pdf")
    assert (exempt.exempt, exempt.held_by) == (True, ())
    assert (plain.exempt, len(plain.held_by)) == (False, 1)


async def test_a_part_claim_on_the_document_a_synced_file_maps_to_is_in_the_way() -> None:
    world = World()
    synced(world)
    held = await world.service.request(ANA, section("3 Fees by country"))
    path = "Reports/EU fee report.docx"
    (without,) = await check(world, path)
    (answer,) = await check(world, path, documents={path: document_uri(BASE, path)})
    assert without.held_by == ()
    assert [holder.claim_id for holder in answer.held_by] == [held.claim.id]


async def test_a_synced_files_own_path_claim_and_its_document_claim_count_once() -> None:
    world = World()
    synced(world)
    path = "Reports/EU fee report.docx"
    held = await world.service.request(ANA, files(path))
    (answer,) = await check(world, path, documents={path: document_uri(BASE, path)})
    assert [holder.claim_id for holder in answer.held_by] == [held.claim.id]
