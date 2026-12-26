"""A member named by email from the CLI (R14.6) and an import whose map names other members (R32.15): the whole
address, as a person types it, finds the member; anything less finds nobody; a map that names others needs the admin
token, and says how to get one."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from baton_cli_testing.cli import SESSION, Baton, signed_in

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

baton_import = pytest.importorskip("baton_import", reason="the devkit importer is installed beside the CLI")

FIXTURE = Path(__file__).resolve().parents[2] / "devkit-import" / "tests" / "fixtures" / "handoff"
CARA = "mbr_01jfb0q4z6x8n2m4k6h8g0f2d7"
ANA_RUIZ = "mbr_01jfb0q4z6x8n2m4k6h8g0f2d9"
OMAR = "mbr_01jfb0q4z6x8n2m4k6h8g0f2d4"
HANDOFF = "hof_01jfb0q4z6x8n2m4k6h8g0f2d4"
IMPORT = "imp_01jfb0q4z6x8n2m4k6h8g0f2d4"
ADMIN_NEEDED = "this needs an admin token, which lasts one hour: run baton login --admin, then run the command again"


def member(member_id: str, name: str) -> dict[str, Any]:
    return {"id": member_id, "kind": "person", "status": "active", "org_role": "member", "display_name": name}


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    return signed_in(sandbox, api.origin, tmp_path)


def test_ben_hands_off_to_cara_by_her_email_as_typed_and_a_shorter_address_finds_nobody(
    baton: Baton, api: ApiServer
) -> None:
    """AC-360: `baton handoff --to " Cara.Lind@ACME.example "` hands the item to Cara, found by her whole address
    (the server matches it without case, packages/server/tests/integration/test_member_lookup.py); `--to
    cara.lind@acme` finds nobody and proposes no handoff."""
    api.answer("startSession", {"session": {"id": SESSION}})
    api.answer("findMemberByEmail", {"items": [{**member(CARA, "Cara Lind"), "version": 1}], "next_cursor": None})
    api.answer("findMemberByEmail", {"items": [], "next_cursor": None})  # then nobody, should the CLI ask again
    api.answer("createHandoff", {"id": HANDOFF, "state": "proposed"})

    first = baton("handoff", "--to", " Cara.Lind@ACME.example ", "--item", "DOC-4d2kq8m1x0ab")
    proposed = list(api.calls("createHandoff"))
    second = baton("handoff", "--to", "cara.lind@acme", "--item", "DOC-4d2kq8m1x0ab")

    assert first == (0, f"Proposed handoff {HANDOFF} (proposed) with 0 claims.\n", "")
    assert [call.body["email"].strip().lower() for call in api.calls("findMemberByEmail")][:1] == [
        "cara.lind@acme.example"
    ]
    assert [call.body["receiver"] for call in proposed] == [{"kind": "member", "member": CARA}]
    assert second[0] != 0
    assert "cara.lind@acme" in second[2]
    assert len(api.calls("createHandoff")) == 1, "the shorter address proposed no handoff"
    assert api.violations == []


def test_omars_import_that_maps_ana_needs_the_admin_token_and_with_it_attributes_her_records_to_her(
    baton: Baton, api: ApiServer, sandbox: dict[str, str]
) -> None:
    """AC-360: Omar's `baton import devkit --map ana@…=ana.ruiz@acme.example` without an admin token says how to get
    one and imports nothing; after `baton login --admin` the same command imports with the admin token and Ana's
    records go to Ana Ruiz. That the importer maintains each project it imports is the server's
    (packages/server/tests/unit/portfolio/test_portfolio_imports.py)."""
    handoff = Path(sandbox["HOME"]) / "Development" / ".handoff"
    shutil.copytree(FIXTURE, handoff)
    shutil.rmtree(handoff / "audit" / "ben@m-e5f6g7h8")  # only Ana's trail, which the map names
    ana = next(identity for identity in baton_import.plan_import(handoff).identities if identity.startswith("ana@"))
    api.answer("getMe", {"member": {"id": OMAR, "display_name": "Omar"}})
    api.answer("findMemberByEmail", {"items": [{**member(ANA_RUIZ, "Ana Ruiz"), "version": 1}], "next_cursor": None})
    api.answer("createImport", {"id": IMPORT})
    api.answer("getImport", {"id": IMPORT, "state": "open"})
    api.answer("importBatch", {})
    api.answer(
        "completeImport",
        {"id": IMPORT, "state": "completed", "report": {"counts": {"item": {"created": 4, "unchanged": 1}}}},
    )
    command = ("import", "devkit", str(handoff), "--yes", "--map", f"{ana}=ana.ruiz@acme.example")

    refused = baton(*command)
    written_before_the_token = (list(api.calls("createImport")), list(api.calls("importBatch")))
    imported = baton.with_admin_token()(*command)

    assert refused[0] == 2
    assert refused[2] == f"baton: {ADMIN_NEEDED}\n"
    assert written_before_the_token == ([], [])
    assert imported[0] == 0, imported[2]
    (created,) = api.calls("createImport")
    assert created.body["identity_map"] == {ana: {"member": ANA_RUIZ}}
    assert created.headers["authorization"] == "Bearer btn_adm_secret"
    assert api.calls("importBatch")
    assert {call.headers["authorization"] for call in api.calls("importBatch")} == {"Bearer btn_adm_secret"}
    assert len(api.calls("completeImport")) == 1
