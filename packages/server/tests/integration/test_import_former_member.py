"""An open import stops at the first batch after a member its identity map names is deactivated, through the whole
server on PostgreSQL 17. The batch answers 422 validation at the identity's map entry, applies nothing, and says how
many records the import's earlier batches applied, which stay; the import stays open, so it can be remapped, the
member reactivated, or the import abandoned. A map entry may name its member by handle: the import keeps the id of
the person the handle names when it opens, so a later deactivation or erasure meets that entry as one named by id. A
handle two active people share names neither: createImport and a batch answer 422 at the entry, naming both.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from baton_protocol.ids import decode, encode
from baton_server.identity.application.device_login import ADMIN_SCOPES
from baton_server.identity.domain.tokens import TokenKind
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_as_of_after_erasure import erase
from packages.server.tests.integration.test_import_attribution import ImportClient, ImportProblem
from packages.server.tests.integration.test_import_chain_heads import call, imported, month, wire
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.unit.devkit.fakes import MACHINE, chain_lines

pytestmark = pytest.mark.asyncio(loop_scope="module")

BEN = "ben@m-e5f6g7h8"


@pytest_asyncio.fixture(loop_scope="module")
async def admin(
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> ImportClient:
    token = await issue(organization, kind=TokenKind.ADMIN, scopes=ADMIN_SCOPES)
    return ImportClient(application.url, token)


@pytest.mark.parametrize("by", ["id", "handle"])
@pytest.mark.parametrize("dry_run", [False, True], ids=["import", "dry run"])
async def test_a_batch_after_a_mapped_member_is_deactivated_stops_at_the_map_entry_and_applies_nothing(
    baton: Any,
    admin: ImportClient,
    organization: Organization,  # noqa: F811 - the running server's fixture
    tmp_path: Path,
    dry_run: bool,
    by: str,
) -> None:
    """The entry names Ines by her member id or by her handle; either way the import holds her id, and the batch after
    her deactivation stops at that entry."""
    ines = await add_member(baton, organization, "Ines Moreau")
    records = wire(month(tmp_path, chain_lines(5)))
    body = {
        "source_system": "devkit",
        "source_ref": "fp:former",
        "dry_run": dry_run,
        "identity_map": {MACHINE: {"member": encode("mbr", ines.member_id) if by == "id" else "ines-moreau"}},
    }
    import_id = (await call(admin, "POST", "/v1/imports", body, key="open:former"))["id"]
    first = await call(admin, "POST", f"/v1/imports/{import_id}/batches", {"records": records[:3]}, key="batch:1")
    assert first["counts"]["audit_record"]["created"] == 3
    before = await imported(baton, organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE members SET status = 'deactivated', deactivated_at = now() WHERE org_id = $1 AND id = $2",
            organization.id,
            ines.member_id,
        )

    with pytest.raises(ImportProblem) as refused:
        await call(admin, "POST", f"/v1/imports/{import_id}/batches", {"records": records[3:]}, key="batch:2")

    problem = refused.value.problem
    assert (refused.value.status, problem["type"].rsplit("/", 1)[-1]) == (422, "validation")
    assert problem["errors"] == [{"pointer": f"/identity_map/{MACHINE}", "message": "former member"}]
    assert "3 records" in problem["detail"]
    assert await imported(baton, organization) == before  # the refused batch journaled nothing
    still = await call(admin, "GET", f"/v1/imports/{import_id}")
    assert (still["state"], still["report"]["counts"]["audit_record"]["created"]) == ("open", 3)
    assert still["identity_map"] == {MACHINE: {"member": encode("mbr", ines.member_id)}}


async def test_an_erasure_renames_an_entry_mapped_by_handle_and_the_next_batch_applies(
    application: Running,  # noqa: F811 - the running server's fixture
    baton: Any,
    admin: ImportClient,
    organization: Organization,  # noqa: F811 - the running server's fixture
    tmp_path: Path,
) -> None:
    """Ben's entry names him by handle. His erasure finds the entry by the id the import holds and renames it, as it
    renames an entry mapped by id: his identity is nowhere in the map, and the import's next batch applies the rest of
    the importer's own trail."""
    ben = await add_member(baton, organization, "Ben Okafor")
    records = wire(month(tmp_path, chain_lines(5)))
    importer = encode("mbr", organization.member_id)
    body = {
        "source_system": "devkit",
        "source_ref": "fp:erased",
        "dry_run": False,
        "identity_map": {MACHINE: {"member": importer}, BEN: {"member": "ben-okafor"}},
    }
    import_id = (await call(admin, "POST", "/v1/imports", body, key="open:erased"))["id"]
    await call(admin, "POST", f"/v1/imports/{import_id}/batches", {"records": records[:3]}, key="batch:1")
    await erase(baton, application, organization, ben.member_id)

    second = await call(admin, "POST", f"/v1/imports/{import_id}/batches", {"records": records[3:]}, key="batch:2")

    assert second["counts"]["audit_record"]["created"] == 5
    kept = (await call(admin, "GET", f"/v1/imports/{import_id}"))["identity_map"]
    assert BEN not in kept
    assert sorted(target["member"] for target in kept.values()) == sorted([importer, encode("mbr", ben.member_id)])


async def test_a_handle_that_names_no_active_person_opens_no_import(
    admin: ImportClient,
    organization: Organization,  # noqa: F811 - the running server's fixture
) -> None:
    body = {
        "source_system": "devkit",
        "source_ref": "fp:nobody",
        "dry_run": False,
        "identity_map": {MACHINE: {"member": "nobody-here"}},
    }

    with pytest.raises(ImportProblem) as refused:
        await call(admin, "POST", "/v1/imports", body, key="open:nobody")

    assert (refused.value.status, refused.value.problem["type"].rsplit("/", 1)[-1]) == (404, "not-found")
    assert (await call(admin, "GET", "/v1/imports"))["items"] == []


def shared_handle(*people: tuple[Any, str]) -> str:
    """The message of a map entry whose handle names each of ``people`` (a member and their display name), by id."""
    named = sorted((person.member_id, name) for person, name in people)
    return f"handle names {len(named)} people: " + ", ".join(f"{encode('mbr', i)} ({name})" for i, name in named)


async def test_a_handle_two_active_people_share_opens_no_import_and_names_both(
    baton: Any,
    admin: ImportClient,
    organization: Organization,  # noqa: F811 - the running server's fixture
) -> None:
    """Sam Lee and sam lee are both sam-lee: the entry could mean either of them, so the import opens for neither."""
    sam = await add_member(baton, organization, "Sam Lee")
    other = await add_member(baton, organization, "sam lee")
    body = {
        "source_system": "devkit",
        "source_ref": "fp:shared",
        "dry_run": False,
        "identity_map": {MACHINE: {"member": "sam-lee"}},
    }

    with pytest.raises(ImportProblem) as refused:
        await call(admin, "POST", "/v1/imports", body, key="open:shared")

    problem = refused.value.problem
    assert (refused.value.status, problem["type"].rsplit("/", 1)[-1]) == (422, "validation")
    assert problem["errors"] == [
        {"pointer": f"/identity_map/{MACHINE}", "message": shared_handle((sam, "Sam Lee"), (other, "sam lee"))}
    ]
    assert (await call(admin, "GET", "/v1/imports"))["items"] == []


async def test_a_batch_of_an_import_that_kept_a_handle_two_people_now_share_applies_nothing(
    baton: Any,
    admin: ImportClient,
    organization: Organization,  # noqa: F811 - the running server's fixture
    tmp_path: Path,
) -> None:
    """An import opened before imports kept the id a handle names holds the handle itself. Once a second person
    shares it, the next batch stops at that entry, naming both, and applies nothing."""
    sam = await add_member(baton, organization, "Sam Lee")
    records = wire(month(tmp_path, chain_lines(5)))
    body = {
        "source_system": "devkit",
        "source_ref": "fp:kept-handle",
        "dry_run": False,
        "identity_map": {MACHINE: {"member": "sam-lee"}},
    }
    import_id = (await call(admin, "POST", "/v1/imports", body, key="open:kept-handle"))["id"]
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE imports SET identity_map = $3::jsonb WHERE org_id = $1 AND id = $2",
            organization.id,
            decode(import_id, "imp"),
            json.dumps({MACHINE: {"member": "sam-lee"}}),
        )
    other = await add_member(baton, organization, "sam lee")
    before = await imported(baton, organization)

    with pytest.raises(ImportProblem) as refused:
        await call(admin, "POST", f"/v1/imports/{import_id}/batches", {"records": records}, key="batch:kept-handle")

    problem = refused.value.problem
    assert (refused.value.status, problem["type"].rsplit("/", 1)[-1]) == (422, "validation")
    assert problem["errors"] == [
        {"pointer": f"/identity_map/{MACHINE}", "message": shared_handle((sam, "Sam Lee"), (other, "sam lee"))}
    ]
    assert await imported(baton, organization) == before
    still = await call(admin, "GET", f"/v1/imports/{import_id}")
    assert (still["state"], still["report"]["counts"]) == ("open", {})
