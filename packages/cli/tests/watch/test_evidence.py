"""A watched edit names an agent session only with evidence (R47.2, D76; AC-220's shape on one device).

The evidence is what this device's own sessions left: the files a session's hook saw its agent edit, and the claims
``baton claim`` keeps with the session that holds each. Everything else is "person or unattributed process".
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from baton_cli.hook.cache import SessionCache
from baton_cli.hook.entry import run
from baton_cli.hook.files import write_json
from baton_cli.watch import folders
from baton_cli.watch.evidence import Evidence
from baton_cli.watch.folders import WatchedFolder
from baton_cli.watch.index import Index
from baton_cli.watch.observe import Observer

SOURCE = "src_01jfb0q4z6x8n2m4k6h8g0f2d4"
CODEX_SESSION = "ses_01jfb0q4z6x8n2m4k6h8g0fcdx"
CLAUDE_SESSION = "ses_01jfb0q4z6x8n2m4k6h8g0fcld"
ORIGIN = "https://baton.acme.example"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hosts"
DRAFT = b"# EU heat pump subsidies\n\nA first draft of the section on Germany, with the 2026 figures.\n"


class Clock:
    def __init__(self, value: float) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


@pytest.fixture
def folder(sandbox: dict[str, str], tmp_path: Path) -> WatchedFolder:
    root = tmp_path / "Marketing share"
    for part in ("drafts", "notes"):
        (root / part).mkdir(parents=True)
    mapped = WatchedFolder(SOURCE, os.path.realpath(root), "prj_01jfb0q4z6x8n2m4k6h8g0f2d4", "Marketing share",
                           ORIGIN, "org_1", False)  # fmt: skip
    folders.save(Path(sandbox["BATON_DATA_DIR"]), mapped)
    return mapped


def _live_session(data: Path, host_session: str, session: str) -> SessionCache:
    cache = SessionCache.open(data, "claude-code", host_session)
    cache.update(lambda fields: fields.update(session=session, origin=ORIGIN, ended=False))
    return cache


def _saved(data: Path, folder: WatchedFolder, clock: Clock, relative: str) -> dict[str, Any]:
    target = Path(folder.root, *relative.split("/"))
    target.write_bytes(DRAFT)
    observer = Observer(folder, Index.open(data, folder.source), evidence=Evidence(data, ORIGIN), data=data,
                        clock=clock)  # fmt: skip
    (observed,) = observer.hinted([str(target)])
    return observed.observation


def test_a_session_that_holds_a_covering_claim_is_named_and_only_for_the_paths_it_covers(
    sandbox: dict[str, str], folder: WatchedFolder
) -> None:
    data = Path(sandbox["BATON_DATA_DIR"])
    _live_session(data, "codex-thread-1", CODEX_SESSION)
    write_json(data / "claims.json", {"clm_01jfb0q4z6x8n2m4k6h8g0f2d4": {
        "fencing_token": 12, "resource_key": f"path:{SOURCE}@*:drafts/**", "session": CODEX_SESSION}})  # fmt: skip
    clock = Clock(1_800_000_000.0)

    draft = _saved(data, folder, clock, "drafts/a.md")
    note = _saved(data, folder, clock, "notes/b.md")

    assert (draft["signal"], draft.get("session")) == ("agent_claim", CODEX_SESSION)
    assert (note["signal"], note.get("session")) == ("unattributed", None)


def test_a_claim_of_a_session_that_ended_is_no_evidence(sandbox: dict[str, str], folder: WatchedFolder) -> None:
    data = Path(sandbox["BATON_DATA_DIR"])
    cache = _live_session(data, "codex-thread-1", CODEX_SESSION)
    cache.update(lambda fields: fields.update(ended=True))
    write_json(data / "claims.json", {"clm_01jfb0q4z6x8n2m4k6h8g0f2d4": {
        "fencing_token": 12, "resource_key": f"path:{SOURCE}@*:drafts/**", "session": CODEX_SESSION}})  # fmt: skip

    draft = _saved(data, folder, Clock(1_800_000_000.0), "drafts/a.md")

    assert (draft["signal"], draft.get("session")) == ("unattributed", None)


def test_the_hook_keeps_the_watched_file_its_agent_wrote_and_the_save_names_that_session(
    sandbox: dict[str, str], folder: WatchedFolder
) -> None:
    """Claude Code writes drafts/de.md outside any repository: the hook has no repository to send it for, but keeps
    the file in its session cache, and the watcher's save within 10 seconds names the session (agent_report)."""
    data = Path(sandbox["BATON_DATA_DIR"])
    payload: dict[str, Any] = json.loads((FIXTURES / "claude-code-2.1.353" / "PostToolUse.Write.json").read_bytes())
    payload["cwd"] = folder.root
    payload["tool_input"]["file_path"] = str(Path(folder.root) / "drafts" / "de.md")
    _live_session(data, payload["session_id"], CLAUDE_SESSION)
    at = 1_800_000_000.0

    run(["claude-code", "post-tool"], json.dumps(payload).encode(), {**sandbox, "CLAUDECODE": "1"}, now=lambda: at,
        spawn=lambda command: None)  # fmt: skip
    in_time = _saved(data, folder, Clock(at + 4), "drafts/de.md")
    too_late = _saved(data, folder, Clock(at + 30), "drafts/de.md")

    assert (in_time["signal"], in_time.get("session")) == ("agent_report", CLAUDE_SESSION)
    assert too_late["signal"] == "unattributed"


def test_the_hook_keeps_nothing_on_a_device_that_watches_no_folder(sandbox: dict[str, str], tmp_path: Path) -> None:
    data = Path(sandbox["BATON_DATA_DIR"])
    payload: dict[str, Any] = json.loads((FIXTURES / "claude-code-2.1.353" / "PostToolUse.Write.json").read_bytes())
    payload["cwd"] = str(tmp_path)
    payload["tool_input"]["file_path"] = str(tmp_path / "de.md")
    cache = _live_session(data, payload["session_id"], CLAUDE_SESSION)

    run(["claude-code", "post-tool"], json.dumps(payload).encode(), {**sandbox, "CLAUDECODE": "1"},
        now=lambda: 1_800_000_000.0, spawn=lambda command: None)  # fmt: skip

    assert "reported" not in SessionCache.open(data, "claude-code", payload["session_id"]).data
    assert cache.path.exists()
