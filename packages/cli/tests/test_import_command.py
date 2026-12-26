"""``baton import devkit``: the plan and identity mapping first, confirmation, the import through the real importer,
the report and the exit codes (UC-23, R32), against the contract-checked import operations."""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Callable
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
    assert api.calls("updateImport") == []  # the import it opened holds the map it sent: nothing to change
    assert f"{identity}  ->  {MEMBER}" in err
    assert "holds" in err.splitlines()[0]
    assert out.startswith(f"Dry run of {IMPORT} in {len(api.calls('importBatch'))} batches: nothing was written.\n")
    assert "lessons: 1 arrive confirmed, 1 wait for a person" in out


def _on_anas_machine(baton: Baton) -> str:
    """The sandboxed home as devkit leaves it on Ana's machine: its machine record and its configuration."""
    home = Path(baton.env["HOME"])
    (home / ".config" / "devkit").mkdir(parents=True)
    (home / ".config" / "devkit" / "config.json").write_text('{"github_user": "ana"}', encoding="utf-8")
    (home / ".local" / "state" / "devkit").mkdir(parents=True)
    (home / ".local" / "state" / "devkit" / "machine.json").write_text(
        '{"id": "m-a1b2c3d4", "aliases": {}}', encoding="utf-8"
    )
    return "ana@m-a1b2c3d4"


def test_this_machines_devkit_identity_maps_to_you_without_a_map_and_each_other_trail_is_named(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    identity = _on_anas_machine(baton)
    _server(api)

    _, _, err = baton("import", "devkit", "~/Development/.handoff", "--dry-run")

    assert api.calls("createImport")[0].body["identity_map"] == {identity: {"member": MEMBER}}
    assert f"{identity}  ->  {MEMBER}" in err
    assert f"{identity}  ->  a placeholder member" not in err
    assert "the audit trail of ben@m-e5f6g7h8 is not sent (1 record)" in err


def test_a_break_only_in_an_audit_trail_left_out_does_not_make_the_import_exit_3(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    _on_anas_machine(baton)  # the shared repository's only break is in Ben's trail, which Ana's import leaves out
    _server(api)

    code, out, _ = baton("import", "devkit", "~/Development/.handoff", "--dry-run")

    assert code == 0
    assert "audit chain broken" not in out


def _lessons(confirmed: int, people: int, projects: list[str], organization: bool, author_only: int, placeholder: int):
    reach = {"people": people, "projects": projects, "organization": organization}
    return {"confirmed": confirmed, "reach": reach, "waiting": {"author_only": author_only, "placeholder": placeholder}}


def test_the_report_says_whom_the_imported_lessons_reach_in_ac_197s_words(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    """AC-197 (R32.13, D98): who gets the confirmed lessons, and why the others wait."""
    _server(api, lessons=_lessons(120, 6, ["Payments", "Ledger"], False, 30, 5))

    _, out, _ = baton("import", "devkit", str(handoff), "--dry-run")

    assert (
        "120 lessons arrive confirmed: the agents of everyone in Payments and Ledger (6 people) get them when their "
        "work matches.\n"
    ) in out
    assert (
        "35 wait for confirmation: 30 reach only their author's agents until then, and 5 belong to a placeholder and "
        "reach no one yet.\n"
    ) in out
    assert "lessons: " not in out


def test_one_lesson_for_the_organization_and_one_of_a_placeholder_read_in_the_singular(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    _server(api, lessons=_lessons(1, 1, ["Payments"], True, 0, 1))

    _, out, _ = baton("import", "devkit", str(handoff), "--dry-run")

    assert (
        "1 lesson arrives confirmed: the agents of everyone in the organization (1 person) get it when their work "
        "matches.\n"
    ) in out
    assert "1 waits for confirmation: 1 belongs to a placeholder and reaches no one yet.\n" in out


def test_ten_lessons_of_a_team_project_say_they_reach_the_three_people_who_may_see_ledger(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    """AC-263 (the dry run's sentence): the server counts Ledger's team, its contributor and the importer as 3
    people (packages/server/tests/integration/test_lesson_reach_who_may_see.py); the dry run says it in one line."""
    _server(api, lessons=_lessons(10, 3, ["Ledger"], False, 0, 0))

    _, out, _ = baton("import", "devkit", str(handoff), "--dry-run")

    assert (
        "10 lessons arrive confirmed: the agents of everyone in Ledger (3 people) get them when their work matches.\n"
    ) in out
    assert "wait for confirmation" not in out


def test_three_projects_are_named_in_a_list_and_no_waiting_lessons_say_nothing(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    _server(api, lessons=_lessons(4, 9, ["Payments", "Ledger", "Billing"], False, 0, 0))

    _, out, _ = baton("import", "devkit", str(handoff), "--dry-run")

    assert "the agents of everyone in Payments, Ledger and Billing (9 people) get them" in out
    assert "wait for confirmation" not in out


def test_a_plan_imported_as_a_draft_is_reported_as_imported(baton: Baton, api: ApiServer, handoff: Path) -> None:
    """D393: the importer reports a plan it imported as a draft among its problems; that one was imported."""
    problems = [
        {"source_id": "P-ii8hy6i0cnzb", "message": "imported as a draft: devkit names nobody who approved version 2"},
        {"source_id": "T-ihu5cyodam75", "message": "the item type spike-x is not registered"},
    ]
    _server(api, problems=problems)

    _, out, _ = baton("import", "devkit", str(handoff), "--dry-run")

    assert "P-ii8hy6i0cnzb: imported as a draft: devkit names nobody who approved version 2\n" in out
    assert "not imported: P-ii8hy6i0cnzb" not in out
    assert "not imported: T-ihu5cyodam75: the item type spike-x is not registered" in out


def _completed_with(api: ApiServer, counts: dict[str, dict[str, int]]) -> None:
    api.answer("getMe", {"member": {"id": MEMBER, "display_name": "Ana Ruiz"}})
    api.answer("createImport", {"id": IMPORT})
    api.answer("getImport", {"id": IMPORT, "state": "open"})
    api.answer("importBatch", {})
    api.answer("completeImport", {"id": IMPORT, "state": "completed", "report": {"counts": counts}})


def test_a_second_import_of_the_same_repository_reports_0_new_0_changed(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    """AC-116: A second import changes nothing: the report of a run whose every record is unchanged says "0 new,
    0 changed"."""
    _completed_with(api, {"item": {"unchanged": 4}, "plan": {"unchanged": 5}, "lesson": {"unchanged": 3}})

    code, out, _ = baton("import", "devkit", str(handoff), "--yes")

    assert code == 0
    assert "0 new, 0 changed, 12 unchanged\n" in out


def test_an_import_after_changes_reports_how_many_records_are_new_and_changed_over_every_kind(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    """R32.5: a run after changes imports only the changes, and its report adds them up over every kind."""
    _completed_with(
        api, {"item": {"created": 1, "updated": 2, "unchanged": 6}, "plan": {"updated": 1}, "lesson": {"skipped": 2}}
    )

    _, out, _ = baton("import", "devkit", str(handoff), "--yes")

    assert "1 new, 3 changed, 6 unchanged\n" in out


def test_an_import_off_a_terminal_without_yes_writes_nothing(baton: Baton, api: ApiServer, handoff: Path) -> None:
    code, _, err = baton("import", "devkit", str(handoff))

    assert code == 2
    assert "add --yes" in err
    assert api.calls("createImport") == []


def test_an_import_whose_audit_chain_broke_completes_and_exits_3_with_the_break_named(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    """AC-361 (in part: kind edited, records cut at the line): A broken audit chain is named and exits 3."""
    _server(api, chain_breaks=[{"file": "audit/ben@m-e5f6g7h8/2026-11.jsonl", "first_bad_line": 2}])

    code, out, err = baton("import", "devkit", str(handoff), "--yes")

    assert code == 3
    assert api.calls("createImport")[0].body["dry_run"] is False
    assert "audit chain breaks 1" in err
    assert "audit chain broken in audit/ben@m-e5f6g7h8/2026-11.jsonl at line 2" in out


def test_an_import_the_server_fails_says_so_and_the_same_command_resumes_it(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    shutil.rmtree(handoff / "audit" / "ben@m-e5f6g7h8")  # Ana's own copy: no other machine's trail
    api.server_error("importBatch")
    _server(api)  # the answers after the failure: the second run gets them

    failed, failed_out, failed_err = baton("import", "devkit", str(handoff), "--yes")
    resumed, resumed_out, _ = baton("import", "devkit", str(handoff), "--yes")

    assert failed == 5
    assert failed_out == ""
    assert failed_err.splitlines()[-2:] == [
        "baton: the server failed on this request (500, request req-e1b386def67fcd17), and it may have made the "
        "change before it failed. Check before you run the command again; if it fails again, give your baton "
        "administrator the request id.",
        f"baton: the import {IMPORT} stopped after 0 batches; what baton took stays, and the same command resumes it.",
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
    """AC-370 (in part: the install script, not the extra): without the importer the command says how to install it."""
    monkeypatch.setitem(sys.modules, "baton_import", None)

    code, _, err = baton("import", "devkit", str(handoff), "--dry-run")

    assert code == 2
    assert err == (
        "baton: baton import devkit needs the devkit importer, which every install of the release includes: "
        "install baton again with curl --proto '=https' --tlsv1.2 -fsSL "
        "https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.sh | sh "
        "(Windows PowerShell: irm "
        "https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.ps1 | iex)\n"
    )


def test_a_path_that_is_not_a_folder_is_refused(baton: Baton, tmp_path: Path) -> None:
    code, _, err = baton("import", "devkit", str(tmp_path / "missing"))

    assert code == 2
    assert "is not a folder" in err


BEN = "mbr_01jfb0q4z6x8n2m4k6h8g0f2d5"


def _ben(api: ApiServer) -> None:
    member = {
        "id": BEN,
        "kind": "person",
        "status": "active",
        "org_role": "member",
        "display_name": "Ben",
        "version": 1,
    }
    api.answer("findMemberByEmail", {"items": [member], "next_cursor": None})


def test_a_map_to_another_member_finds_them_by_email_on_the_device_and_imports_with_the_admin_token(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    """AC-360 (in part: email lookup by handoff, refusal without admin token): An import that maps others needs the
    admin token."""
    shutil.rmtree(handoff / "audit" / "ben@m-e5f6g7h8")  # Ana's own copy: no other machine's trail
    _server(api)
    _ben(api)
    identity = _identity(handoff)

    code, _, err = baton.with_admin_token()(
        "import", "devkit", str(handoff), "--dry-run", "--map", f"{identity}=Ben@Acme.example"
    )

    assert code == 0, err
    (found,) = api.calls("findMemberByEmail")
    assert found.body == {"email": "Ben@Acme.example"}
    assert found.headers["authorization"] == "Bearer btn_dev_secret"  # the person's own device finds members
    (created,) = api.calls("createImport")
    assert created.body["identity_map"] == {identity: {"member": BEN}}
    assert created.headers["authorization"] == "Bearer btn_adm_secret"  # the map names another member (C-MG-02)
    assert {call.headers["authorization"] for call in api.calls("importBatch")} == {"Bearer btn_adm_secret"}


def test_a_map_to_another_member_without_an_admin_token_says_how_to_get_one_and_imports_nothing(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    _server(api)
    _ben(api)

    code, _, err = baton(
        "import", "devkit", str(handoff), "--dry-run", "--map", f"{_identity(handoff)}=ben@acme.example"
    )

    assert code == 2
    assert "run baton login --admin" in err
    assert api.calls("createImport") == []


def test_a_map_to_an_email_no_member_has_says_so(baton: Baton, api: ApiServer, handoff: Path) -> None:
    api.answer("findMemberByEmail", {"items": [], "next_cursor": None})

    code, _, err = baton(
        "import", "devkit", str(handoff), "--dry-run", "--map", f"{_identity(handoff)}=zoe@acme.example"
    )

    assert code == 4
    assert err == "baton: no member with the email zoe@acme.example\n"
    assert api.calls("createImport") == []


# Open imports, unverified audit records, and abandoning an import (the importer's resume, R1 to R6) ---------------


def test_a_run_never_resumes_an_import_another_member_opened_and_says_who_holds_it(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    """With the member passed, the importer resumes only the caller's own open import (R3): an admin sees Ben's id, and
    without the member a run would carry on inside Ben's import."""
    api.answer("getMe", {"member": {"id": MEMBER, "display_name": "Ana Ruiz"}})
    api.problem(
        "createImport",
        409,
        "import-open",
        detail="Ben's import is open in this organization.",
        open_import={
            "id": IMPORT,
            "source_ref": baton_import.plan_import(handoff).source_ref,
            "dry_run": False,
            "started_by": {"id": BEN, "display_name": "Ben"},
        },
    )

    code, _, err = baton("import", "devkit", str(handoff), "--yes")

    assert code == 3
    assert (api.calls("getImport"), api.calls("importBatch")) == ([], [])
    assert "Ben's import is open in this organization." in err
    assert f"baton import abandon {IMPORT}" in err


def test_refuse_unverified_asks_the_server_to_refuse_audit_records_it_cannot_verify(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    shutil.rmtree(handoff / "audit" / "ben@m-e5f6g7h8")
    _server(api, unverified_audit_records=0)

    code, _, err = baton("import", "devkit", str(handoff), "--yes", "--refuse-unverified")

    assert code == 0, err
    (created,) = api.calls("createImport")
    assert created.body["refuse_unverified"] is True


REFUSED = "An audit record cannot be verified by baton, and this import refuses unverified records."


def test_a_refused_audit_record_names_the_open_import_and_how_to_end_it(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    """The refusing import stays open, and the same command would resume it into the same refusal: the person needs
    its id to end it, in the text and in ``--json``."""
    shutil.rmtree(handoff / "audit" / "ben@m-e5f6g7h8")
    api.answer("getMe", {"member": {"id": MEMBER, "display_name": "Ana Ruiz"}})
    api.answer("createImport", {"id": IMPORT})
    api.answer("getImport", {"id": IMPORT, "state": "open"})
    api.problem("importBatch", 409, "import-chain-broken", title="Conflict", detail=REFUSED, position=5)

    code, out, err = baton("import", "devkit", str(handoff), "--yes", "--refuse-unverified")
    json_code, json_out, _ = baton("import", "devkit", str(handoff), "--yes", "--refuse-unverified", "--json")

    assert (code, out) == (3, "")
    assert err.splitlines()[-2:] == [
        f"baton: Conflict: {REFUSED.removesuffix('.')} (import {IMPORT}).",
        f"baton: the import {IMPORT} stopped after 0 batches and stays open, and the same command would meet the "
        f"same record. Run baton import abandon {IMPORT} to end it, then run this command again without "
        "--refuse-unverified.",
    ]
    assert json_code == 3
    answer = json.loads(json_out)
    assert (answer["import_id"], answer["type"].rsplit("/", 1)[1], answer["position"]) == (
        IMPORT,
        "import-chain-broken",
        5,
    )
    assert api.calls("completeImport") == []


def test_a_dry_run_that_meets_a_refused_record_says_the_next_run_ends_it(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    """A stopped dry run needs no abandon: the importer ends it at the next run, so the line says how to count them."""
    shutil.rmtree(handoff / "audit" / "ben@m-e5f6g7h8")
    api.answer("getMe", {"member": {"id": MEMBER, "display_name": "Ana Ruiz"}})
    api.answer("createImport", {"id": IMPORT, "dry_run": True})
    api.answer("getImport", {"id": IMPORT, "state": "open", "dry_run": True})
    api.problem("importBatch", 409, "import-chain-broken", title="Conflict", detail=REFUSED)

    code, _, err = baton("import", "devkit", str(handoff), "--dry-run", "--refuse-unverified")

    assert code == 3
    assert err.splitlines()[-1] == (
        f"baton: the dry run {IMPORT} stopped after 0 batches, and the next run ends it for you. Run the dry run "
        "without --refuse-unverified to count the audit records baton cannot verify."
    )


def test_the_report_counts_the_audit_records_baton_could_not_verify(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    shutil.rmtree(handoff / "audit" / "ben@m-e5f6g7h8")
    _server(api, unverified_audit_records=2)

    code, out, _ = baton("import", "devkit", str(handoff), "--yes")

    assert code == 0
    assert (
        "audit records baton could not verify: 2, imported marked as not verified (--refuse-unverified refuses them)"
        in out
    )
    assert "refuse_unverified" not in api.calls("createImport")[0].body


def test_the_report_names_the_note_and_the_kind_of_each_secret_and_where_it_was_redacted(
    baton: Baton, api: ApiServer, handoff: Path
) -> None:
    """AC-503: the note and the kind of each secret, never its value; one baton found had left the machine, so the
    person replaces it; and redactions past the report's 2000 names are counted."""
    note = {"source_file": "projects/globex/billing.md", "source_id": "note:globex/billing"}
    item = {"source_file": "items/globex/billing/T-iabc00aaaaaa.md", "source_id": "item:T-iabc00aaaaaa"}
    _server(
        api,
        secrets_redacted=4,
        secrets=[
            {**note, "kind": "github-pat", "found_by": "importer", "count": 1},
            {**item, "kind": "aws-access-token", "found_by": "server", "count": 2},
        ],
    )

    code, out, _ = baton("import", "devkit", str(handoff), "--yes")

    lines = out.splitlines()
    start = lines.index("secrets redacted: 4")
    assert code == 0
    assert lines[start + 1 : start + 4] == [
        "  github-pat in projects/globex/billing.md (note:globex/billing): redacted on this machine, never sent",
        "  aws-access-token in items/globex/billing/T-iabc00aaaaaa.md (item:T-iabc00aaaaaa), 2 times: baton found it "
        "and stored it redacted, but it left this machine: replace it",
        "  1 more the report does not name",
    ]


def test_abandon_ends_an_open_import_and_keeps_what_it_applied(baton: Baton, api: ApiServer) -> None:
    api.answer("abandonImport", {"id": IMPORT, "state": "abandoned"})

    code, out, _ = baton("import", "abandon", IMPORT)

    assert code == 0
    (call,) = api.calls("abandonImport")
    assert (call.path, call.headers["authorization"]) == (f"/v1/imports/{IMPORT}:abandon", "Bearer btn_dev_secret")
    assert out == f"Abandoned {IMPORT}: what its batches applied stays, and a new import can open.\n"


def test_abandon_of_an_import_that_already_ended_changes_nothing(baton: Baton, api: ApiServer) -> None:
    api.problem("abandonImport", 409, "transition-not-allowed", detail="The import is completed.")

    code, _, err = baton("import", "abandon", IMPORT)

    assert code == 3
    assert err.endswith(f"baton: {IMPORT} already ended (completed, failed or abandoned); nothing changed.\n")


def test_abandon_of_another_members_import_says_an_admin_does_it_with_the_admin_token(
    baton: Baton, api: ApiServer
) -> None:
    api.problem("abandonImport", 404, "not-found", detail="No such import.")

    code, _, err = baton("import", "abandon", IMPORT)

    assert code == 4
    assert f"baton login --admin, then baton import abandon {IMPORT} --admin" in err


def test_an_admin_abandons_another_members_import_with_the_admin_token(baton: Baton, api: ApiServer) -> None:
    api.answer("abandonImport", {"id": IMPORT, "state": "abandoned"})

    code, _, _ = baton.with_admin_token()("import", "abandon", IMPORT, "--admin")

    assert code == 0
    assert api.calls("abandonImport")[0].headers["authorization"] == "Bearer btn_adm_secret"


def test_ctrl_c_during_an_import_stops_with_one_line_and_exit_130(
    baton: Baton, api: ApiServer, handoff: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The person stops the run: no traceback, the batches sent stay, and the same command resumes the import."""
    api.answer("getMe", {"member": {"id": MEMBER, "display_name": "Ana Ruiz"}})

    def interrupted(*_: object, progress: Callable[[str], None], **__: object) -> None:
        progress("batch 1 of 3: 40 records sent")
        raise KeyboardInterrupt

    monkeypatch.setattr(baton_import, "run_import", interrupted)

    code, _, err = baton("import", "devkit", str(handoff), "--yes")

    assert code == 130
    assert "Traceback" not in err
    assert err.splitlines()[-1] == (
        "baton: the import stopped after 1 batch; what baton took stays, and the same command resumes it."
    )


def test_ctrl_c_in_any_other_command_stops_it_with_exit_130(baton: Baton, monkeypatch: pytest.MonkeyPatch) -> None:
    from baton_cli import commands

    def interrupted(_: object) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(commands, "whoami", interrupted)

    code, _, err = baton("whoami")

    assert (code, err) == (130, "baton: stopped.\n")
