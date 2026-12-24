"""A synced folder and the library it syncs are one resource (R42.2, R43.5, D75): a save in the folder meets a claim
on the library's document.

Lea binds "Marketing share", a folder source that syncs the marketing SharePoint library. Ben maps it to a folder of
his own and runs ``baton watch run`` (as test_watcher.py does); Ana's claude.ai chat holds the study document by its
library URI. Ben saves the document by hand.
"""

# ruff: noqa: F811 (the scenario takes the fixtures it imports from test_document_handoff)
from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from e2e.harness import processes
from e2e.harness.cli import scripts_directory
from e2e.harness.waiting import eventually
from e2e.harness.world import Acme, DocumentSeat, Seat, document_seat
from e2e.scenarios.steps import journal
from e2e.scenarios.test_document_handoff import claude_connectors, ok, open_session, revoke_connector  # noqa: F401
from e2e.scenarios.test_watcher import NOTICE_SECONDS, notifications, spreadsheet

FOLDER = "urn:baton:folder:marketing-sync"
LIBRARY = "https://acme.sharepoint.com/sites/mkt/Shared%20Documents/"
STUDY = "eu-study.docx"


@pytest.fixture
def synced_share(acme: Acme) -> dict[str, Any]:
    """The folder source that syncs the marketing library, bound to Payments by Lea (once per run)."""
    lea, project = acme.members["lea"], acme.project()
    bindings = lea.api.call("listBindings", path={"projectId": project.id}).expect(200).body
    assert isinstance(bindings, list), bindings
    for binding in bindings:
        if FOLDER in (binding["source"].get("normalized_url"), binding["source"].get("display_url")):
            return dict(binding["source"])
    body = {"url": FOLDER, "kind": "folder", "name": "Marketing share", "base_uri": LIBRARY}
    return dict(lea.api.call("bindSource", path={"projectId": project.id}, body=body).expect(201).json()["source"])


@pytest.fixture
def bens_watcher(acme: Acme, ben: Seat, synced_share: dict[str, Any], tmp_path: Path) -> Iterator[dict[str, Path]]:
    """Ben's OneDrive copy of the library with the study in it, mapped and watched by ``baton watch run``."""
    machine = ben.device.machine
    folder = tmp_path / "OneDrive - Acme" / "Marketing"
    folder.mkdir(parents=True)
    (folder / STUDY).write_bytes(spreadsheet("draft 1"))
    added = machine.baton("watch", "add", synced_share["id"], str(folder), "--project", acme.project().key)
    assert added.returncode == 0, added.stdout_text + added.stderr_text
    notices = tmp_path / "notifications.jsonl"
    watcher = processes.Background(
        [str(scripts_directory() / "baton"), "watch", "run"],
        cwd=machine.home,
        env=machine.environment({"BATON_WATCH_NOTIFY_FILE": str(notices)}),
        log=tmp_path / "watch.log",
    )
    status = machine.data_dir / "watch" / "status.json"
    try:
        eventually(
            lambda: True if status.exists() and "watching_since" in json.loads(status.read_text()) else None,
            timeout=30,
            what=f"the watcher to start watching ({watcher.log})",
        )
        yield {"folder": folder, "notices": notices, "log": watcher.log}
    finally:
        watcher.stop()


@pytest.fixture
def ana_chat(acme: Acme, claude_connectors: None) -> Iterator[DocumentSeat]:
    taken = document_seat(acme, "ana", "claude.ai personal", project="acme/payments")
    yield taken
    revoke_connector(taken)


@pytest.mark.criteria("AC-203")
async def test_bens_save_in_his_synced_folder_meets_anas_claim_on_the_library_document(
    acme: Acme, ben: Seat, ana_chat: DocumentSeat, synced_share: dict[str, Any], bens_watcher: dict[str, Path]
) -> None:
    lea, ana = acme.members["lea"], acme.members["ana"]
    async with ana_chat.connector() as claude:
        session = await open_session(claude, ana_chat, "Claude")
        document = {"kind": "doc", "uri": LIBRARY + STUDY}
        held = ok(
            await claude.call(
                "baton_claim", {"session": session, "resource": document, "mode": "exclusive", "reason": "EU study"}
            )
        )["claim"]
        assert held["state"] == "granted"

        (bens_watcher["folder"] / STUDY).write_bytes(spreadsheet("draft 2, Ben's edits"))
        told = eventually(
            lambda: [line for line in notifications(bens_watcher["notices"]) if line["kind"] == "conflict"] or None,
            timeout=NOTICE_SECONDS,
            what=f"Ben's desktop warning within {NOTICE_SECONDS:.0f} s ({bens_watcher['log']})",
        )
    assert len(told) == 1, told
    assert (told[0]["path"], held["id"] in json.dumps(told[0])) == (STUDY, True)
    assert "Ana" in told[0]["text"]

    observed = eventually(
        lambda: (
            [e for e in journal(lea.api, type="claim.conflict_observed") if e["subject"]["id"] == held["id"]] or None
        ),
        timeout=NOTICE_SECONDS,
        what="the conflict in the journal",
    )
    assert [(e["payload"]["path"], e["payload"]["observer_member"]) for e in observed] == [
        (STUDY, str(_uuid(acme.members["ben"].id)))
    ]
    inbox = ana.api.call("listInbox", query={"limit": 200}).expect(200).json()["items"]
    assert [item for item in inbox if STUDY in item["summary"] or held["id"] in json.dumps(item)], inbox


def _uuid(member_id: str) -> Any:
    from baton_protocol.ids import decode

    return decode(member_id, "mbr")
