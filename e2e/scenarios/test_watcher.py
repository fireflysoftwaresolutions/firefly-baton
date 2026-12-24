"""The watcher records a save in a synced folder and warns on someone else's claim (R47.2, R47.3; ADR 0039).

Lea binds the team's synced folder, "Marketing share", to the project as a folder source. Ben's device maps it to a
folder of its own and runs ``baton watch run``, the process ``baton watch install`` registers, with
``BATON_WATCH_NOTIFY_FILE`` set: every desktop notification is also one JSON line in that file, which the scenario
reads where nobody sees a desktop. Ana holds ``pricing/eu.xlsx`` exclusive; Ben saves the spreadsheet by hand.

The scenario runs on the platform the suite runs on (macOS here, Linux on CI); the watcher's own tests run each
platform's file events (packages/cli/tests/watch).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from baton_protocol.ids import decode
from e2e.harness import processes
from e2e.harness.cli import scripts_directory
from e2e.harness.waiting import eventually
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import journal, start_session

FOLDER = "urn:baton:folder:marketing-share"
SPREADSHEET = "pricing/eu.xlsx"
NOTICE_SECONDS = 10.0  # R47.3: the person who saved is told within 10 seconds


def spreadsheet(version: str) -> bytes:
    """A few kilobytes that stand for the workbook: the watcher hashes files from 64 bytes up."""
    rows = "".join(f"EU,{country},{version}\n" for country in ("DE", "ES", "FR", "IT", "NL", "PT") * 40)
    return b"PK\x03\x04" + rows.encode()


@pytest.fixture
def marketing_share(acme: Acme) -> Iterator[dict[str, Any]]:
    """The folder source "Marketing share" of the project, bound by Lea, its maintainer, for this scenario alone."""
    with bound_for_the_scenario(acme, {"url": FOLDER, "kind": "folder", "name": "Marketing share"}) as source:
        yield source


@contextmanager
def bound_for_the_scenario(acme: Acme, body: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """A source Lea binds to Payments and unbinds afterwards, then checks that Payments has the sources it had.

    A claim that names no source takes the project's single source, so one left bound refuses the claims of the
    scenarios that run later with 422 "The project has no single source".
    """
    lea, project = acme.members["lea"], acme.project()

    def sources() -> set[str]:
        bindings = lea.api.call("listBindings", path={"projectId": project.id}).expect(200).body
        assert isinstance(bindings, list), bindings  # listBindings answers an array
        return {binding["id"] for binding in bindings}

    before = sources()
    bound = lea.api.call("bindSource", path={"projectId": project.id}, body=body).expect(201).json()
    try:
        yield dict(bound["source"])
    finally:
        lea.api.call("unbindSource", path={"projectId": project.id, "bindingId": bound["id"]}).expect(200, 204)
        assert sources() == before, "the scenario leaves Payments with the sources it had"


@pytest.fixture
def watching(acme: Acme, ben: Seat, marketing_share: dict[str, Any], tmp_path: Path) -> Iterator[dict[str, Path]]:
    """Ben's copy of the folder with the spreadsheet in it, mapped and watched by ``baton watch run``."""
    machine = ben.device.machine
    folder = tmp_path / "Marketing"
    (folder / "pricing").mkdir(parents=True)
    (folder / SPREADSHEET).write_bytes(spreadsheet("version 1"))
    added = machine.baton("watch", "add", marketing_share["id"], str(folder), "--project", acme.project().key)
    assert added.returncode == 0, added.stdout_text + added.stderr_text
    notices = tmp_path / "notifications.jsonl"
    watcher = processes.Background(
        [str(scripts_directory() / "baton"), "watch", "run"],
        cwd=machine.home,
        env=machine.environment({"BATON_WATCH_NOTIFY_FILE": str(notices)}),  # the harness passes no BATON_* itself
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


def observed(acme: Acme, source: dict[str, Any]) -> list[dict[str, Any]]:
    entries = journal(acme.members["lea"].api, project=acme.project().id, type="watch.observed")
    return [entry for entry in entries if entry["payload"]["path"] == SPREADSHEET]


def notifications(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.mark.criteria("AC-219")
def test_a_save_under_someone_elses_claim_is_recorded_and_warned_within_ten_seconds(
    acme: Acme, ana: Seat, ben: Seat, marketing_share: dict[str, Any], watching: dict[str, Path]
) -> None:
    # The start's sweep records the spreadsheet as Ben's folder holds it; Ana claims it only after, so the save is
    # the one observation that meets her claim.
    eventually(lambda: observed(acme, marketing_share) or None, timeout=30, what="the start's sweep of the folder")
    before = {entry["id"] for entry in observed(acme, marketing_share)}
    session = start_session(ana, project=acme.project())
    held = (
        ana.api.call(
            "createClaim",
            body={
                "resource": {"kind": "path", "source": marketing_share["id"], "patterns": [SPREADSHEET]},
                "mode": "exclusive",
                "session": session,
                "reason": "Ana updates the EU prices for the January list",
            },
        )
        .expect(200)
        .json()["claim"]
    )
    saved = spreadsheet("version 2, with Ben's discounts")

    (watching["folder"] / SPREADSHEET).write_bytes(saved)
    told = eventually(
        lambda: [line for line in notifications(watching["notices"]) if line["kind"] == "conflict"] or None,
        timeout=NOTICE_SECONDS,
        what=f"a desktop notification within {NOTICE_SECONDS:.0f} s ({watching['log']})",
    )

    assert len(told) == 1, told
    assert told[0]["path"] == SPREADSHEET
    assert held["id"] in json.dumps(told[0])
    assert "Ana" in told[0]["text"]
    entries = eventually(
        lambda: [entry for entry in observed(acme, marketing_share) if entry["id"] not in before] or None,
        timeout=NOTICE_SECONDS,
        what="the save in the journal",
    )
    (save,) = entries
    payload = save["payload"]
    assert (payload["event"], payload["signal"]) == ("saved", "unattributed")  # "person or unattributed process"
    # The git blob form (ADR 0022): SHA-256 of "blob <size>\0" and the content.
    assert payload["content_hash"] == hashlib.sha256(b"blob %d\0" % len(saved) + saved).hexdigest()
    assert payload["device"] == str(decode(ben.device.login.device_id, "dev"))
    assert save["attribution"]["member"]["id"] == acme.members["ben"].id
    assert save["attribution"]["trust"] == "device_watch"
    assert (watching["folder"] / SPREADSHEET).read_bytes() == saved  # baton never changes the file
