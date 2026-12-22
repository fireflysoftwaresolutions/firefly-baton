"""``baton import devkit``: the plan and identity mapping first, confirmation, the import through the real importer,
the report and the exit codes (UC-23, R32), against the contract-checked import operations."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from baton_cli_testing.cli import MEMBER, Baton, signed_in

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

baton_import = pytest.importorskip("baton_import", reason="the devkit importer is installed beside the CLI")

FIXTURE = Path(__file__).resolve().parents[2] / "devkit-import" / "tests" / "fixtures" / "handoff"
IMPORT = "imp_01jfb0q4z6x8n2m4k6h8g0f2d4"


@pytest.fixture
def handoff(sandbox: dict[str, str]) -> Path:
    """The importer's hand-built repository at ``~/Development/.handoff`` of the sandboxed home."""
    target = Path(sandbox["HOME"]) / "Development" / ".handoff"
    shutil.copytree(FIXTURE, target)
    return target


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    return signed_in(sandbox, api.origin, tmp_path)


def _identity(handoff: Path) -> str:
    return sorted(baton_import.plan_import(handoff).identities)[0]


def _server(api: ApiServer, **report: object) -> None:
    api.answer("getMe", {"member": {"id": MEMBER, "display_name": "Ana Ruiz"}})
    api.answer("createImport", {"id": IMPORT})
    api.answer("getImport", {"id": IMPORT, "state": "open"})
    api.answer("importBatch", {})
    api.answer(
        "completeImport",
        {
            "id": IMPORT,
            "state": "completed",
            "report": {
                "counts": {
                    "item": {"created": 4, "unchanged": 1},
                    "lesson": {"created": 2, "confirmed": 1, "unconfirmed": 1},
                },
                **report,
            },
        },
    )


def test_a_dry_run_shows_the_plan_and_mapping_then_reports_without_writing(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    shutil.rmtree(handoff / "audit" / "ben@m-e5f6g7h8")
    _server(api)
    identity = _identity(handoff)

    code, out, err = baton("import", "devkit", "~/Development/.handoff", "--dry-run", "--map", f"{identity}=me:ana-mbp")

    created = api.calls("createImport")[0].body
    assert code == 0
    assert created["dry_run"] is True
    assert created["identity_map"] == {identity: {"member": MEMBER, "device_name": "ana-mbp"}}
    assert f"{identity}  ->  {MEMBER}" in err
    assert "holds" in err.splitlines()[0]
    assert out.startswith(f"Dry run of {IMPORT} in {len(api.calls('importBatch'))} batches: nothing was written.\n")
    assert "lessons: 1 arrive confirmed, 1 wait for a person" in out


def test_an_import_off_a_terminal_without_yes_writes_nothing(baton: Baton, api: ApiServer, handoff: Path) -> None:
    code, _, err = baton("import", "devkit", str(handoff))

    assert code == 2
    assert "add --yes" in err
    assert api.calls("createImport") == []


def test_an_import_whose_audit_chain_broke_completes_and_exits_3_with_the_break_named(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    _server(api, chain_breaks=[{"file": "audit/ben@m-e5f6g7h8/2026-11.jsonl", "first_bad_line": 2}])

    code, out, err = baton("import", "devkit", str(handoff), "--yes")

    assert code == 3
    assert api.calls("createImport")[0].body["dry_run"] is False
    assert "audit chain breaks 1" in err
    assert "audit chain broken in audit/ben@m-e5f6g7h8/2026-11.jsonl at line 2" in out


def test_an_import_the_server_fails_says_so_and_the_same_command_resumes_it(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    shutil.rmtree(handoff / "audit" / "ben@m-e5f6g7h8")  # the fixture's broken chain would make the import exit 3
    api.server_error("importBatch")
    _server(api)  # the answers after the failure: the second run gets them

    failed, failed_out, failed_err = baton("import", "devkit", str(handoff), "--yes")
    resumed, resumed_out, _ = baton("import", "devkit", str(handoff), "--yes")

    assert failed == 5
    assert failed_out == ""
    assert failed_err.splitlines()[-2:] == [
        "baton: the server failed on this request (500, request req-e1b386def67fcd17); the request changed nothing. "
        "Run the command again; if it fails again, give your baton administrator the request id.",
        "baton: the import stopped after 0 batches; what baton took stays, and the same command resumes it.",
    ]
    first, second = api.calls("createImport")
    assert resumed == 0
    assert second.headers["idempotency-key"] == first.headers["idempotency-key"]
    assert len(api.calls("completeImport")) == 1
    assert resumed_out.startswith(f"Imported {IMPORT} in {len(api.calls('importBatch')) - 1} batches.\n")


def test_a_map_for_an_identity_the_repository_does_not_hold_names_the_ones_it_does(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    code, _, err = baton("import", "devkit", str(handoff), "--dry-run", "--map", "nobody@nowhere=me")

    assert code == 2
    assert _identity(handoff) in err
    assert api.calls("createImport") == []


def test_without_the_importer_installed_the_command_says_how_to_install_it(
    baton: Baton, handoff: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "baton_import", None)

    code, _, err = baton("import", "devkit", str(handoff), "--dry-run")

    assert code == 2
    assert err == (
        "baton: baton import devkit needs the devkit importer, an optional part of the CLI: install it with "
        "uv tool install 'firefly-baton-cli[devkit]' (or pip install 'firefly-baton-cli[devkit]')\n"
    )


def test_a_path_that_is_not_a_folder_is_refused(baton: Baton, tmp_path: Path) -> None:
    code, _, err = baton("import", "devkit", str(tmp_path / "missing"))

    assert code == 2
    assert "is not a folder" in err
