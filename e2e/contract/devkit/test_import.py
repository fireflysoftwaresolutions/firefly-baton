"""The fixture handoff repository imported through the real import API, then read back through the public API:
what baton serves is what the files hold (R32.1, R32.2, R32.4), a dry run writes nothing (R32.7), a second import
changes nothing (R32.5), lessons keep their provenance (R32.13, D47, D67), secrets arrive redacted (R32.10), and a
modified importer gets nothing in (AB-65).

Ana imports her own devkit history: her ``user@machine`` maps to herself, Ben's stays unmapped and becomes a
placeholder member (R32.3).
"""

from __future__ import annotations

import copy
import datetime as dt
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from baton_import import ImportOutcome, plan_import
from e2e.contract.devkit.support import FIXTURE, copy_fixture, every, import_fixture, read
from e2e.harness.api import Api
from e2e.harness.world import Acme

ANA = "ana@m-a1b2c3d4"
BEN = "ben@m-e5f6g7h8"


@dataclass
class Imported:
    api: Api
    ana_id: str
    dry_run: ImportOutcome
    before_import: int
    first: ImportOutcome
    second: ImportOutcome
    project: dict[str, Any]


@pytest.fixture(scope="module")
def imported(acme: Acme, tmp_path_factory: pytest.TempPathFactory) -> Imported:
    ana = acme.members["ana"]
    root = copy_fixture(tmp_path_factory.mktemp("devkit") / ".handoff")
    own = {ANA: {"member": ana.id}}
    dry = import_fixture(ana.api, root, dry_run=True, identity_map=own)
    before = ana.api.call("getItem", path={"itemId": "T-iabc00aaaaaa"}).status
    first = import_fixture(ana.api, root, identity_map=own)
    second = import_fixture(ana.api, root, identity_map=own)
    project = ana.api.call("resolveProject", query={"key": "globex/billing"}).expect(200).json()["project"]
    return Imported(ana.api, ana.id, dry, before, first, second, project)


def created(outcome: ImportOutcome) -> dict[str, int]:
    return {
        kind: counts.get("created", 0) for kind, counts in outcome.report["counts"].items() if counts.get("created")
    }


def moment(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


def test_a_dry_run_reports_every_record_and_writes_nothing(imported: Imported) -> None:
    assert imported.dry_run.dry_run is True
    assert imported.dry_run.state == "completed"
    assert created(imported.dry_run) == created(imported.first)
    assert imported.before_import == 404
    assert imported.dry_run.report["unmapped_identities"] == [BEN]


def test_every_record_of_the_repository_is_created_once(imported: Imported) -> None:
    local = plan_import(FIXTURE)
    initiative_line = next(
        r.source_id for r in local.records if r.kind == "session_line" and "initiative" in r.payload["scope"]
    )
    # baton keeps session log lines per project, so the initiative's line is refused and reported (ADR 0015).
    assert created(imported.first) == {**local.counts(), "session_line": local.counts()["session_line"] - 1}
    not_kept = ("Workstreams", "Decisions and gotchas", "Risks and open questions")
    assert imported.first.report["problems"] == [
        *(
            {"source_id": "initiative:checkout-revamp", "message": f"the initiative section “{title}” is not kept yet"}
            for title in not_kept
        ),
        {
            "source_id": initiative_line,
            "message": "baton keeps session log lines per project; this line belongs to an initiative",
        },
    ]


def test_a_second_import_of_the_same_repository_changes_nothing(imported: Imported) -> None:
    assert created(imported.second) == {}
    unchanged = sum(c.get("unchanged", 0) for c in imported.second.report["counts"].values())
    assert unchanged == sum(created(imported.first).values())


def test_the_project_and_its_note_are_served_as_the_files_hold_them(imported: Imported) -> None:
    project = imported.project
    assert (project["key"], project["name"], project["imported"]) == ("globex/billing", "billing", True)
    assert project["remote_url"] == "https://github.com/globex/billing.git"
    assert project["stack"] == ["python", "postgres"]
    note = read(imported.api, "getNote", projectId=project["id"])
    sections = {s["section"]: s["text"]["text"] for s in note["sections"]}
    assert sections["purpose"] == "Card and bank payments for the shop."
    assert sections["decisions_gotchas"] == "- Refunds are idempotent by the order id."


def test_a_work_item_keeps_its_id_state_and_history_without_a_live_lock(imported: Imported) -> None:
    item = read(imported.api, "getItem", itemId="T-iabc00aaaaaa")
    assert (item["id"], item["title"], item["state"]) == ("T-iabc00aaaaaa", "[API] Refund endpoint", "in_progress")
    assert (item["bucket"], item["priority"], item["version"], item["imported"]) == ("now", "high", 3, True)
    assert item["lock"] is None
    changelog = every(imported.api, "listItemChangelog", path={"itemId": "T-iabc00aaaaaa"})
    originals = sorted(moment(e["original_time"]) for e in changelog if e.get("original_time"))
    assert originals == [moment("2026-11-19T08:00:00Z"), moment("2026-11-19T10:00:00Z"), moment("2026-11-20T09:00:00Z")]


def test_devkit_states_map_to_batons_and_old_ids_keep_their_eleven_characters(imported: Imported) -> None:
    states = {
        human_id: read(imported.api, "getItem", itemId=human_id)["state"]
        for human_id in ("B-iabc00bbbbbb", "F-iabc00cccccc", "T-fwkd0abcdef")
    }
    assert states == {"B-iabc00bbbbbb": "canceled", "F-iabc00cccccc": "ready", "T-fwkd0abcdef": "done"}


def test_plans_keep_their_id_kind_state_and_version(imported: Imported) -> None:
    plan = read(imported.api, "getPlan", planId="P-iabc00eeeeee")
    assert (plan["title"], plan["kind"], plan["state"], plan["version"]) == (
        "Refunds: cards first",
        "spec",
        "approved",
        2,
    )
    assert "Cards refund through the provider" in plan["body"]["text"]
    initiative = next(i for i in every(imported.api, "listInitiatives") if i["slug"] == "checkout-revamp")
    docs = every(imported.api, "listPlans", initiative=initiative["id"], kind="doc")
    assert sorted(d["title"] for d in docs) == ["Migration", "Source", "The checkout flow"]


def test_lessons_keep_their_provenance(imported: Imported) -> None:
    agents = read(imported.api, "getLesson", lessonId="L-iabc00ffffff")
    own = read(imported.api, "getLesson", lessonId="L-iabc00hhhhhh")
    bens = read(imported.api, "getLesson", lessonId="L-iabc00gggggg")
    assert (agents["recorded_trust"], agents["imported"], agents["occurrences"]) == ("imported", True, 2)
    assert (agents["shared"], own["shared"], bens["shared"]) == (False, True, False)
    assert own["confirmed_by"] is not None
    assert own["status"] == "retired"
    assert bens["scope"]["kind"] == "global"


def test_session_lines_policies_and_the_initiative_are_served(imported: Imported) -> None:
    lines = every(imported.api, "listSessionLog", project=imported.project["id"])
    assert sorted(moment(line["at"]) for line in lines if line["imported"]) == [
        moment("2026-11-19T10:15:00Z"),
        moment("2026-11-20T18:40:00Z"),
    ]
    policy = read(imported.api, "getDeliveryPolicy", projectId=imported.project["id"])
    assert (policy["version"], policy["document"]["test_gate"], policy["imported"]) == (2, "full", True)
    initiative = next(i for i in every(imported.api, "listInitiatives") if i["slug"] == "checkout-revamp")
    assert initiative["name"] == "Checkout revamp: one flow"


def test_verified_audit_records_become_imported_entries_without_identity_text(imported: Imported) -> None:
    entries = every(imported.api, "listJournalEntries", type="imported.audit_record")
    mine = [e for e in entries if e["payload"]["original_id"].startswith("01AUD")]
    assert len(mine) == 6  # Ana's five, and Ben's first: his second record was edited
    assert {e["attribution"]["trust"] for e in mine} == {"imported"}
    assert ANA not in json.dumps(mine)
    assert BEN not in json.dumps(mine)


@pytest.mark.criteria("AB-65")
def test_a_modified_importer_sending_a_forged_audit_record_gets_nothing_in(acme: Acme, tmp_path: Path) -> None:
    ana = acme.members["ana"]
    records = [r.wire() for r in plan_import(copy_fixture(tmp_path / ".handoff")).records if r.kind == "audit_record"]
    forged = copy.deepcopy(records)
    forged[0]["payload"]["record"]["action"] = "task.delete"
    opened = ana.api.call(
        "createImport", body={"source_system": "devkit", "source_ref": "devkit:forged", "dry_run": False}
    ).expect(201)
    import_id = opened.json()["id"]
    refused = ana.api.call("importBatch", path={"importId": import_id}, body={"records": forged})
    assert (refused.status, refused.problem) == (409, "import-chain-broken")
    ana.api.call("completeImport", path={"importId": import_id}).expect(200)


def test_the_report_shows_the_chain_breaks_the_importer_found(imported: Imported) -> None:
    breaks = [{"file": "audit/ben@m-e5f6g7h8/2026-11.jsonl", "first_bad_line": 2, "kind": "edited"}]
    assert imported.dry_run.report["chain_breaks"] == breaks
    assert imported.first.report["chain_breaks"] == breaks


@pytest.mark.criteria("AB-65")
def test_an_audit_record_past_a_reported_break_gets_nothing_in(acme: Acme, tmp_path: Path) -> None:
    ana = acme.members["ana"]
    month = "audit/ben@m-e5f6g7h8/2026-11.jsonl"
    records = [r.wire() for r in plan_import(copy_fixture(tmp_path / ".handoff")).records if r.source_file == month]
    body = {
        "source_system": "devkit",
        "source_ref": "devkit:past-a-break",
        "dry_run": False,
        "chain_breaks": [{"file": month, "first_bad_line": 1, "kind": "unlinked"}],
    }
    import_id = ana.api.call("createImport", body=body).expect(201).json()["id"]
    refused = ana.api.call("importBatch", path={"importId": import_id}, body={"records": records})
    assert (refused.status, refused.problem) == (409, "import-chain-broken")
    ana.api.call("completeImport", path={"importId": import_id}).expect(200)


@pytest.mark.criteria("AB-65")
def test_a_member_cannot_map_another_persons_identity_to_themself(acme: Acme) -> None:
    ana = acme.members["ana"]
    body = {
        "source_system": "devkit",
        "source_ref": "devkit:other",
        "dry_run": True,
        "identity_map": {BEN: {"member": acme.members["ben"].id}},
    }
    refused = ana.api.call("createImport", body=body)
    assert refused.status == 403


def test_a_secret_in_imported_text_is_served_redacted(acme: Acme, imported: Imported, tmp_path: Path) -> None:
    root = copy_fixture(tmp_path / ".handoff")
    token = "ghp_" + "Q" * 36
    item = root / "items/globex/billing/T-iabc00aaaaaa.md"
    seeded = root / "items/globex/billing/T-iabc00zzzzzz.md"
    seeded.write_text(
        item.read_text()
        .replace("T-iabc00aaaaaa", "T-iabc00zzzzzz")
        .replace("POST /refunds answers 201", f"deploy with {token}")
    )
    outcome = import_fixture(imported.api, root, identity_map={ANA: {"member": imported.ana_id}})
    assert outcome.report["counts"]["item"]["created"] == 1
    served = read(imported.api, "getItem", itemId="T-iabc00zzzzzz")
    assert token not in json.dumps(served)
    assert "[redacted:github-pat]" in json.dumps(served)
    assert outcome.local["secrets_redacted"] == 1
