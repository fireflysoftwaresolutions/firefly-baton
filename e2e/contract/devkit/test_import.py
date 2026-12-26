"""The fixture handoff repository imported through the real import API, then read back through the public API:
what baton serves is what the files hold (R32.1, R32.2, R32.4), a dry run writes nothing (R32.7), a second import
changes nothing (R32.5), lessons keep their provenance (R32.13, D47, D67), secrets arrive redacted (R32.10), and a
modified importer gets nothing in (AB-65).

Ana imports her own devkit history: her ``user@machine`` maps to herself, Ben's stays unmapped and becomes a
placeholder member (R32.3). Her copy holds her own machine's audit trail only: an audit trail is imported for the
member its machine maps to, so Ben's month is his to import.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from baton_import import ImportOutcome, audit, importer, plan_import, run_import
from e2e.contract.devkit.support import ContractClient, copy_fixture, every, import_fixture, read
from e2e.harness.api import Answer, Api
from e2e.harness.console import Console
from e2e.harness.world import Acme

ANA = "ana@m-a1b2c3d4"
BEN = "ben@m-e5f6g7h8"
ANA_SINCE = "ana@m-f9g0h1j2"  # a name devkit gave Ana's machine after her import stopped


@dataclass
class Imported:
    api: Api
    ana_id: str
    root: Path
    dry_run: ImportOutcome
    before_import: int
    import_started: dt.datetime
    import_ended: dt.datetime
    first: ImportOutcome
    second: ImportOutcome
    project: dict[str, Any]


# The fixture repository's only lesson a person confirmed is archived, so it reaches nobody (D444). The imported copy
# adds one Ana wrote herself and devkit keeps open, so the report's reach is proven on a lesson that has one.
CONFIRMED_LESSON = "L-iabc00mmmmmm"


def with_a_confirmed_open_lesson(root: Path) -> Path:
    (root / f"lessons/globex/billing/{CONFIRMED_LESSON}.md").write_text(
        f"---\nid: {CONFIRMED_LESSON}\ntitle: Refund by the order id\nscope: globex/billing\nkind: process\n"
        "severity: medium\nstatus: open\noccurrences: 1\nprevention: rule\nprevention_ref:\nretire_when:\n"
        "task_ref:\nbug_ref:\nquarantine:\nsuperseded_by:\ntags: []\nfiles: [refunds/**]\ncommands: []\n"
        "activities: []\n"
        "errors: []\nstack: []\nfirst_seen: 2026-11-10\nlast_seen: 2026-11-10\nversion: 1\nauthor:\n"
        f"created_by: {ANA}\nupdated: 2026-11-10T10:00:00Z\nupdated_by: {ANA}\n---\n"
        "# Refund by the order id\n\n## What happened\n\nA retried refund paid twice.\n\n"
        "## Prevention\n\nRefund by the order id, never by the payment.\n\n## Changelog\n\n"
        f"- v1 · 2026-11-10T10:00:00Z · {ANA} (human) · recorded\n"
    )
    return root


@pytest.fixture(autouse=True)
def no_import_left_open(acme: Acme) -> Iterator[None]:
    """The organization holds one open import at a time (``import-open``): whatever a test leaves open, by a failure
    between its open and its end or on purpose, is abandoned after it, so the next test opens its own."""
    yield
    abandon_open_imports(acme.members["ana"].api)


def abandon_open_imports(api: Api) -> None:
    """End the open imports ``api``'s member sees: their own, or everyone's for an admin."""
    for item in api.call("listImports", query={"limit": 20}).expect(200).json()["items"]:
        if item["state"] == "open":
            api.call("abandonImport", path={"importId": item["id"]}).expect(200)


def server_time(api: Api) -> dt.datetime:
    """The server's clock, which stamps what the import writes."""
    return moment(api.call("getMeta").expect(200).json()["time"])


@pytest.fixture(scope="module")
def imported(acme: Acme, tmp_path_factory: pytest.TempPathFactory) -> Imported:
    ana = acme.members["ana"]
    root = with_a_confirmed_open_lesson(copy_fixture(tmp_path_factory.mktemp("devkit") / ".handoff", machines=(ANA,)))
    own = {ANA: {"member": ana.id}}
    dry = import_fixture(ana.api, root, dry_run=True, identity_map=own)
    before = ana.api.call("getItem", path={"itemId": "T-iabc00aaaaaa"}).status
    started = server_time(ana.api)
    first = import_fixture(ana.api, root, identity_map=own)
    ended = server_time(ana.api)
    second = import_fixture(ana.api, root, identity_map=own)
    project = ana.api.call("resolveProject", query={"key": "globex/billing"}).expect(200).json()["project"]
    return Imported(ana.api, ana.id, root, dry, before, started, ended, first, second, project)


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


@pytest.mark.criteria("AC-370")
def test_every_record_of_the_repository_is_created_once(imported: Imported) -> None:
    local = plan_import(imported.root)
    initiative_line = next(
        r.source_id for r in local.records if r.kind == "session_line" and "initiative" in r.payload["scope"]
    )
    # baton keeps session log lines per project, so the initiative's line is refused and reported (ADR 0015); every
    # section of the initiative is kept, so it reports none of them.
    assert created(imported.first) == {**local.counts(), "session_line": local.counts()["session_line"] - 1}
    assert imported.first.report["problems"] == [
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


def test_a_note_heading_baton_has_no_kind_for_is_served_as_a_section_of_kind_other(
    imported: Imported, tmp_path: Path
) -> None:
    root = copy_fixture(tmp_path / ".handoff", machines=(ANA,))
    note = root / "projects/globex/billing.md"
    note.write_text(note.read_text().replace("## Session log", "## Next steps\n\n- Bank refunds.\n\n## Session log"))
    outcome = import_fixture(imported.api, root, identity_map={ANA: {"member": imported.ana_id}})
    assert outcome.report["counts"]["note"].get("updated") == 1
    assert [p for p in outcome.report["problems"] if p["source_id"].startswith("note:")] == []
    served = read(imported.api, "getNote", projectId=imported.project["id"])
    sections = {s["section"]: (s.get("title"), s["text"]["text"]) for s in served["sections"]}
    assert sections["other-next-steps"] == ("Next steps", "- Bank refunds.")
    assert sections["purpose"] == (None, "Card and bank payments for the shop.")


@pytest.mark.criteria("AC-115")
def test_a_work_item_keeps_its_id_state_and_history_without_a_live_lock(imported: Imported) -> None:
    item = read(imported.api, "getItem", itemId="T-iabc00aaaaaa")
    assert (item["id"], item["title"], item["state"]) == ("T-iabc00aaaaaa", "[API] Refund endpoint", "in_progress")
    assert (item["bucket"], item["priority"], item["version"], item["imported"]) == ("now", "high", 3, True)
    assert item["lock"] is None
    changelog = every(imported.api, "listItemChangelog", path={"itemId": "T-iabc00aaaaaa"})
    originals = sorted(moment(e["original_time"]) for e in changelog if e.get("original_time"))
    assert originals == [moment("2026-11-19T08:00:00Z"), moment("2026-11-19T10:00:00Z"), moment("2026-11-20T09:00:00Z")]
    history = [e for e in changelog if e.get("original_time")]
    assert len(history) == item["version"], "one changelog line per version, as devkit kept them"
    assert {e["attribution"]["trust"] for e in history} == {"imported"}, "each line is marked imported"


@pytest.mark.criteria("AC-117")
def test_an_unmapped_identitys_changelog_lines_name_its_placeholder_and_never_the_identity(imported: Imported) -> None:
    """AC-117 (R32.3, ADR 0025; the merge into a member later is test_identity_access.py's): Ben's identity maps to
    no member, so the lines he wrote are attributed to "unmapped person 1", and his identity string is nowhere."""
    changelog = every(imported.api, "listItemChangelog", path={"itemId": "T-iabc00aaaaaa"})
    bens = [e for e in changelog if e.get("original_time") and moment(e["original_time"]).hour in (8, 10)]
    assert len(bens) == 2  # v1 and v2 of the fixture, both by ben@m-e5f6g7h8
    assert [e["original_actor"] for e in bens] == ["unmapped person 1"] * 2  # the import is Ana's, the lines Ben's
    [author] = {e["reason"]["author"]["id"] for e in bens if e["reason"]}  # v2's reason, written by Ben
    assert read(imported.api, "getMember", memberId=author)["kind"] == "placeholder"
    assert "ben@m-e5f6g7h8" not in json.dumps(changelog)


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
    assert plan["approved_by"]["id"] == imported.ana_id  # the member of the changelog entry that approved it (D393)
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


@pytest.mark.criteria("AC-370")
def test_a_lesson_prevented_by_ci_with_no_reference_keeps_its_prevention_kind(imported: Imported) -> None:
    """AC-370 (in part: the CLI names the release's install script, not the devkit extra): devkit's lesson whose
    prevention is the kind ci with no reference and no text arrives with that kind, no reference and no text (D223,
    D228), and the lint lesson keeps its kind with its reference."""
    ci = read(imported.api, "getLesson", lessonId="L-iabc00hhhhhh")
    lint = read(imported.api, "getLesson", lessonId="L-iabc00gggggg")
    assert (ci["prevention_kind"], ci["prevention_ref"], ci["prevention"]) == ("ci", None, None)
    assert (lint["prevention_kind"], lint["prevention_ref"]) == ("lint", "a lint rule")


@pytest.mark.criteria("AC-197")
def test_the_reports_say_whom_the_lessons_reach_and_split_the_waiting_ones(imported: Imported) -> None:
    # Ana wrote two lessons of globex/billing herself: one devkit archived, which reaches nobody (D444), and one open,
    # which reaches the project's readers; an agent wrote her third; Ben's identity stays a placeholder. The imported
    # project has organization visibility, so everyone but the auditor and the placeholder may see it.
    people = every(imported.api, "listMembers", status="active")
    seeing = [m for m in people if m["kind"] == "person" and m["org_role"] != "auditor"]
    assert len(seeing) < len(people)  # the auditor and Ben's placeholder are left out
    expected = {
        "confirmed": 2,
        "archived": 1,
        "reach": {"people": len(seeing), "projects": [imported.project["name"]], "organization": False},
        "waiting": {"author_only": 1, "placeholder": 1},
    }
    assert imported.first.report["lessons"] == expected
    assert imported.dry_run.report["lessons"] == expected


@pytest.mark.criteria("AC-197")
def test_anas_lessons_arrive_confirmed_by_her_and_reach_ben_while_the_waiting_ones_reach_no_other_member(
    acme: Acme, imported: Imported
) -> None:
    lesson = read(imported.api, "getLesson", lessonId=CONFIRMED_LESSON)
    assert lesson["confirmed_by"] == imported.ana_id, lesson["confirmed_by"]
    confirmed = moment(lesson["confirmed_at"])
    assert confirmed > moment("2026-11-10T10:00:00Z"), "confirmed at the import, not when devkit recorded it"
    assert imported.import_started <= confirmed <= imported.import_ended, (imported.import_started, confirmed)

    ben = acme.members["ben"].api
    project = imported.project["id"]

    def recalled(**anchors: list[str]) -> list[str]:
        body = {"project": project, "limit": 10, **anchors}
        return [one["lesson"] for one in ben.call("recallLessons", body=body).expect(200).json()["lessons"]]

    assert CONFIRMED_LESSON in recalled(paths=["refunds/orders.py"]), "Ana's confirmed lesson reaches Ben"
    assert recalled(paths=["docs/readme.md"]) == [], "only when an anchor matches"
    assert "L-iabc00ffffff" not in recalled(paths=["migrations/0042_refunds.sql"], commands=["uv run pytest"])
    assert "L-iabc00gggggg" not in recalled(commands=["grep"]), "a placeholder's lesson reaches no one"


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


@pytest.mark.criteria("AC-370")
def test_every_section_of_the_initiative_is_kept_once_as_its_readme_holds_it(imported: Imported) -> None:
    listed = next(i for i in every(imported.api, "listInitiatives") if i["slug"] == "checkout-revamp")
    initiative = read(imported.api, "getInitiative", initiativeId=listed["id"])
    assert initiative["goal"]["text"] == "One checkout flow for cards and bank transfers."
    sections = {s["section"]: (s.get("title"), s["text"]["text"], s["version"]) for s in initiative["sections"]}
    # Written by the first import, left as they are by the second: each section is at its first version.
    assert sections == {
        "decisions_gotchas": (None, "- The ledger is the source of truth.", 1),
        "other-workstreams": ("Workstreams", "### globex/billing\nRefunds.", 1),
        "other-risks-and-open-questions": ("Risks and open questions", "- Bank refunds may need a new provider.", 1),
    }


def test_verified_audit_records_become_imported_entries_without_identity_text(imported: Imported) -> None:
    entries = every(imported.api, "listJournalEntries", type="imported.audit_record")
    mine = [e for e in entries if e["payload"]["original_id"].startswith("01AUD")]
    assert len(mine) == 5  # Ana's five
    assert {e["attribution"]["trust"] for e in mine} == {"imported"}
    assert ANA not in json.dumps(mine)
    assert BEN not in json.dumps(mine)


@pytest.mark.criteria("AB-65")
def test_a_modified_importer_sending_a_forged_audit_record_gets_nothing_in(acme: Acme, tmp_path: Path) -> None:
    ana = acme.members["ana"]
    records = [
        r.wire()
        for r in plan_import(copy_fixture(tmp_path / ".handoff", machines=(ANA,))).records
        if r.kind == "audit_record"
    ]
    forged = copy.deepcopy(records)
    forged[0]["payload"]["record"]["action"] = "task.delete"
    body = {
        "source_system": "devkit",
        "source_ref": "devkit:forged",
        "dry_run": False,
        "identity_map": {ANA: {"member": ana.id}},
    }
    opened = ana.api.call("createImport", body=body).expect(201)
    import_id = opened.json()["id"]
    refused = ana.api.call("importBatch", path={"importId": import_id}, body={"records": forged})
    assert (refused.status, refused.problem) == (409, "import-chain-broken")
    assert "does not match its hash" in refused.json()["detail"]
    ana.api.call("completeImport", path={"importId": import_id}).expect(200)


def test_the_report_shows_the_chain_breaks_the_importer_found(acme: Acme, imported: Imported, tmp_path: Path) -> None:
    assert imported.dry_run.report["chain_breaks"] == imported.first.report["chain_breaks"] == []
    ben = acme.members["ben"]
    root = copy_fixture(tmp_path / ".handoff", machines=(BEN,))
    outcome = import_fixture(ben.api, root, dry_run=True, identity_map={BEN: {"member": ben.id}})
    breaks = [{"file": "audit/ben@m-e5f6g7h8/2026-11.jsonl", "first_bad_line": 2, "kind": "edited"}]
    assert outcome.report["chain_breaks"] == breaks
    assert outcome.report["counts"]["audit_record"]["created"] == 1  # Ben's first record: his second was edited


@pytest.mark.criteria("AB-65")
def test_a_members_import_of_a_machine_it_does_not_map_gets_nothing_in(acme: Acme, tmp_path: Path) -> None:
    ana = acme.members["ana"]
    month = "audit/ben@m-e5f6g7h8/2026-11.jsonl"
    records = [r.wire() for r in plan_import(copy_fixture(tmp_path / ".handoff")).records if r.source_file == month]
    body = {
        "source_system": "devkit",
        "source_ref": "devkit:bens-machine",
        "dry_run": False,
        "identity_map": {ANA: {"member": ana.id}},
    }
    import_id = ana.api.call("createImport", body=body).expect(201).json()["id"]
    refused = ana.api.call("importBatch", path={"importId": import_id}, body={"records": records})
    assert (refused.status, refused.problem) == (409, "import-chain-broken")
    assert "the machine it comes from is not in the identity map" in refused.json()["detail"]
    ana.api.call("completeImport", path={"importId": import_id}).expect(200)


def test_a_member_imports_a_shared_repository_with_their_own_audit_trail_and_the_others_reported(
    acme: Acme, tmp_path: Path
) -> None:
    ana = acme.members["ana"]
    said: list[str] = []
    root = copy_fixture(tmp_path / ".handoff")  # Ana's and Ben's audit trails, as the team's shared repository
    outcome = run_import(
        ContractClient(ana.api), root, dry_run=False, member=ana.id, machines=[ANA], progress=said.append
    )
    assert outcome.state == "completed"
    assert sum(outcome.report["counts"]["audit_record"].values()) == 5  # Ana's five
    assert outcome.local["audit_trails_not_sent"] == [{"machine": BEN, "records": 1}]
    assert f"the audit trail of {BEN} is not sent (1 record)" in "\n".join(said)
    assert outcome.report["unmapped_identities"] == [BEN]  # Ana's machine maps to her without a map of her own
    assert outcome.report["chain_breaks"] == []  # the break in Ben's trail is his import's


def test_a_shared_repository_import_takes_the_machine_devkit_named_for_the_local_one(
    acme: Acme, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D650: with no machines given, the importer takes the machine id and every hostname of devkit's machine record
    (``machine.json``) for the machine it runs on, never the hostname of the moment, which devkit never published
    under: Ana's laptop is called ``ana-mbp-2`` today, and her audit trail is still sent."""
    home = tmp_path / "home"
    state = home / ".local" / "state" / "devkit"
    state.mkdir(parents=True)
    (state / "machine.json").write_text(
        json.dumps({"id": "m-a1b2c3d4", "aliases": {"ana-mbp": "2026-10-02", "localhost": "2026-10-02"}}),
        encoding="utf-8",
    )
    config = home / ".config" / "devkit" / "config.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"github_user": "ana"}), encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("DEVKIT_CONFIG", raising=False)
    monkeypatch.setattr("socket.gethostname", lambda: "ana-mbp-2")
    assert importer.local_machines() == [ANA, "ana@ana-mbp"]
    ana = acme.members["ana"]
    root = copy_fixture(tmp_path / ".handoff")  # the team's shared repository: Ana's and Ben's audit trails

    outcome = run_import(ContractClient(ana.api), root, dry_run=False, member=ana.id)

    assert outcome.state == "completed"
    assert sum(outcome.report["counts"]["audit_record"].values()) == 5  # Ana's five, from the machine devkit named
    assert outcome.local["audit_trails_not_sent"] == [{"machine": BEN, "records": 1}]


@pytest.mark.criteria("AC-460")
def test_an_admin_import_for_a_named_member_sends_that_members_audit_trail(acme: Acme, tmp_path: Path) -> None:
    omar = Console(acme.server_url, acme.admin.person).sign_in()  # mapping another member needs a recent sign-in
    ben = acme.members["ben"]
    root = copy_fixture(tmp_path / ".handoff")
    try:
        outcome = run_import(
            ContractClient(omar.api),
            root,
            dry_run=True,
            identity_map={BEN: {"member": ben.id}},
            member=acme.admin.id,
            machines=["omar@m-o0m0a0r0"],
        )
    finally:
        abandon_open_imports(omar.api)  # the cleanup after each test ends Ana's imports, not Omar's
    assert outcome.state == "completed"
    assert sum(outcome.report["counts"]["audit_record"].values()) == 1  # Ben's one record before his break
    assert outcome.report["chain_breaks"] == [
        {"file": "audit/ben@m-e5f6g7h8/2026-11.jsonl", "first_bad_line": 2, "kind": "edited"}
    ]
    assert outcome.local["audit_trails_not_sent"] == [{"machine": ANA, "records": 5}]


@pytest.mark.criteria("AB-65")
def test_an_audit_record_past_a_reported_break_gets_nothing_in(acme: Acme, tmp_path: Path) -> None:
    ana = acme.members["ana"]
    month = "audit/ana@m-a1b2c3d4/2026-11.jsonl"
    records = [
        r.wire()
        for r in plan_import(copy_fixture(tmp_path / ".handoff", machines=(ANA,))).records
        if r.source_file == month
    ]
    body = {
        "source_system": "devkit",
        "source_ref": "devkit:past-a-break",
        "dry_run": False,
        "identity_map": {ANA: {"member": ana.id}},
        "chain_breaks": [{"file": month, "first_bad_line": 1, "kind": "unlinked"}],
    }
    import_id = ana.api.call("createImport", body=body).expect(201).json()["id"]
    refused = ana.api.call("importBatch", path={"importId": import_id}, body={"records": records})
    assert (refused.status, refused.problem) == (409, "import-chain-broken")
    assert refused.json()["file"] == month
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
    root = copy_fixture(tmp_path / ".handoff", machines=(ANA,))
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


@pytest.mark.criteria("AC-503")
def test_a_token_in_a_note_is_named_by_the_report_and_held_by_no_stored_text_export_or_journal_entry(
    acme: Acme, imported: Imported, tmp_path: Path
) -> None:
    """AC-503 (R32.10): Given a devkit note whose text holds a GitHub token, `ghp_` and 36 characters, when it is
    imported, the report names the note and the kind of secret, and no stored text, export or journal entry holds the
    token."""
    root = copy_fixture(tmp_path / ".handoff", machines=(ANA,))
    token = "ghp_" + "N" * 36
    note = root / "projects/globex/billing.md"
    decision = "- Refunds are idempotent by the order id."
    note.write_text(note.read_text().replace(decision, f"{decision} Deploy with {token}."))

    outcome = import_fixture(imported.api, root, identity_map={ANA: {"member": imported.ana_id}})

    assert outcome.report["counts"]["note"].get("updated") == 1
    assert outcome.report["secrets"] == [
        {
            "source_file": "projects/globex/billing.md",
            "source_id": "note:globex/billing",
            "kind": "github-pat",
            "found_by": "importer",
            "count": 1,
        }
    ]
    served = read(imported.api, "getNote", projectId=imported.project["id"])
    sections = {s["section"]: s["text"]["text"] for s in served["sections"]}
    assert sections["decisions_gotchas"] == f"{decision} Deploy with [redacted:github-pat]."
    auditor = acme.members["ida"].api
    exports = [
        auditor.call("exportJournal", query={"chain": c["id"]}).expect(200).body for c in every(auditor, "listChains")
    ]
    assert exports
    assert token not in json.dumps([served, outcome.report, exports])


def test_an_approved_plan_devkit_names_no_approver_for_imports_as_a_draft_and_the_report_says_so(
    imported: Imported, tmp_path: Path
) -> None:
    root = copy_fixture(tmp_path / ".handoff", machines=(ANA,))
    (root / "plans/globex/billing/2026-11-22-approved.md").write_text(
        "---\nid: P-iabc00kkkkkk\ntitle: Approved without author\nkind: plan\nscope: globex/billing\n"
        "status: approved\nversion: 2\nbody_sha: 0000000000000000\ncreated: 2026-11-21T08:00:00Z\nsupersedes:\n---\n"
        "# Approved without author\n\nBody.\n"
    )
    outcome = import_fixture(imported.api, root, identity_map={ANA: {"member": imported.ana_id}})
    assert outcome.state == "completed"
    assert outcome.report["counts"]["plan"]["created"] == 1
    plan = read(imported.api, "getPlan", planId="P-iabc00kkkkkk")
    assert (plan["state"], plan["approved_by"]) == ("draft", None)
    assert {
        "source_id": "plan:P-iabc00kkkkkk",
        "message": "imported as a draft: devkit names nobody who approved version 2",
    } in outcome.report["problems"]


def _edit_line(path: Path, number: int) -> None:
    lines = path.read_text().splitlines(keepends=True)
    lines[number - 1] = lines[number - 1].replace('"action":"', '"action":"edited.', 1)
    path.write_text("".join(lines))


def test_a_dry_run_and_the_import_agree_on_a_break_in_a_day_file(imported: Imported, tmp_path: Path) -> None:
    root = copy_fixture(tmp_path / ".handoff", machines=(ANA,))
    _edit_line(root / "audit/ana@m-a1b2c3d4/2026-11/2026-11-20.jsonl", 2)
    own = {ANA: {"member": imported.ana_id}}
    dry = import_fixture(imported.api, root, dry_run=True, identity_map=own)
    real = import_fixture(imported.api, root, identity_map=own)
    breaks = [{"file": "audit/ana@m-a1b2c3d4/2026-11/2026-11-20.jsonl", "first_bad_line": 2, "kind": "edited"}]
    assert dry.report["chain_breaks"] == real.report["chain_breaks"] == breaks
    assert dry.report["counts"] == real.report["counts"]
    # Ana's month file and the day's first line come before the break; the day's second line and 22 November do not.
    assert sum(real.report["counts"]["audit_record"].values()) == 3


def test_a_dry_run_and_the_import_agree_on_a_held_day_that_cannot_be_read(imported: Imported, tmp_path: Path) -> None:
    root = copy_fixture(tmp_path / ".handoff", machines=(ANA,))
    (root / "audit/ana@m-a1b2c3d4/2026-11/2026-11-21.held.json").write_text("{not json")
    own = {ANA: {"member": imported.ana_id}}
    dry = import_fixture(imported.api, root, dry_run=True, identity_map=own)
    real = import_fixture(imported.api, root, identity_map=own)
    held = {"file": "audit/ana@m-a1b2c3d4/2026-11/2026-11-21.held.json", "first_bad_line": 0, "kind": "unreadable"}
    assert held in dry.report["chain_breaks"]
    assert dry.report["chain_breaks"] == real.report["chain_breaks"]
    assert dry.report["counts"] == real.report["counts"]
    assert sum(real.report["counts"]["audit_record"].values()) == 4


class Dropping(ContractClient):
    """The connection drops after ``batches`` batches were answered, as a Ctrl-C between two batches does."""

    def __init__(self, api: Api, batches: int) -> None:
        super().__init__(api)
        self.left = batches

    def request(self, method: str, path: str, *, json: object = None, idempotency_key: str | None = None) -> Answer:
        if path.endswith("/batches"):
            if not self.left:
                raise ConnectionError("the run was stopped")
            self.left -= 1
        return super().request(method, path, json=json, idempotency_key=idempotency_key)


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=Ana", "-c", "user.email=ana@example.org", *args],
        check=True,
        capture_output=True,
        timeout=60,
    )


def test_a_stopped_import_resumes_after_devkit_committed_to_the_repository(
    imported: Imported, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = copy_fixture(tmp_path / ".handoff")  # the shared repository: Ben's audit trail is left out on every run
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "handoff")
    small = importer.batches
    monkeypatch.setattr(importer, "batches", lambda records: small(records, size=10))
    # The run is on Ana's machine, as on her own computer: her trail maps to her without a map of her own.
    mine: dict[str, Any] = {"member": imported.ana_id, "machines": [ANA]}
    with pytest.raises(ConnectionError):
        run_import(Dropping(imported.api, 1), root, dry_run=False, **mine)
    _git(root, "commit", "-q", "--allow-empty", "-m", "devkit: session line")
    said: list[str] = []
    client = ContractClient(imported.api)
    resumed = run_import(client, root, dry_run=False, progress=said.append, **mine)
    assert (resumed.state, resumed.batches) == ("completed", 4)
    assert f"resuming {resumed.import_id}" in " ".join(said)
    assert [a.status for a in client.answers if a.operation == "importBatch"] == [200] * 4
    again = run_import(ContractClient(imported.api), root, dry_run=False, **mine)
    assert again.import_id != resumed.import_id
    changed = {k: c for k, c in again.report["counts"].items() if c.get("created") or c.get("updated")}
    assert changed == {}


def _december_of(root: Path, machine: str, count: int) -> None:
    """``count`` devkit audit records of ``machine``'s December, each linked to the one before it."""
    lines, prev = [], ""
    for n in range(1, count + 1):
        user, host = machine.split("@")
        record: dict[str, Any] = {
            "v": 2,
            "id": f"01AUDDEC{n:018d}",
            "action": "task.update",
            "time": f"2026-12-0{n}T10:00:00Z",
            "actor": {"user": user, "host": host},
            "prev": prev,
        }
        record["hash"] = audit.digest(record)
        lines.append(json.dumps(record, separators=(",", ":")) + "\n")
        prev = record["hash"]
    path = root / "audit" / machine / "2026-12.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("".join(lines), encoding="utf-8")


def test_a_stopped_import_resumes_with_the_name_devkit_gave_the_machine_since_and_imports_its_trail(
    imported: Imported, tmp_path: Path
) -> None:
    root = copy_fixture(tmp_path / ".handoff", machines=(ANA,))
    with pytest.raises(ConnectionError):
        run_import(Dropping(imported.api, 0), root, dry_run=False, member=imported.ana_id, machines=[ANA])
    _december_of(root, ANA_SINCE, 2)
    client = ContractClient(imported.api)
    resumed = run_import(client, root, dry_run=False, member=imported.ana_id, machines=[ANA, ANA_SINCE])
    assert resumed.state == "completed"
    assert [a.status for a in client.answers if a.operation == "updateImport"] == [200]
    assert resumed.local["audit_trails_not_sent"] == []
    assert resumed.report["counts"]["audit_record"]["created"] == 2
    held = read(imported.api, "getImport", importId=resumed.import_id)
    mine = {"member": imported.ana_id}
    assert (held["identity_map"], held["version"]) == ({ANA: mine, ANA_SINCE: mine}, 2)
