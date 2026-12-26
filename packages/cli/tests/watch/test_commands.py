"""``baton watch add|remove|install|uninstall|run|status`` (hooks.md, "baton watch"; R42.2, R47.1, AC-247), against the
contract-checked server."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from baton_cli_testing.cli import ORG, PROJECT, Baton, git_folder, signed_in
from baton_cli_testing.contract import ApiServer

from baton_cli.hook.buffer import BufferedEvent
from baton_cli.hook.files import FileLock
from baton_cli.watch import agent, folders
from baton_cli.watch.index import Index, index_path
from baton_cli.watch.runner import ALREADY_RUNNING
from baton_cli.watch.wire import WatchBuffer

SOURCE = "src_01jfb0q4z6x8n2m4k6h8g0f2d4"
PASTE = (
    "curl --proto '=https' --tlsv1.2 -fsSL "
    "https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.sh | sh"
)


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    work = tmp_path / "work"
    work.mkdir()
    return signed_in(sandbox, api.origin, work)


def _bindings(api: ApiServer, *sources: dict[str, Any]) -> None:
    api.answer("resolveProject", {"project": {"id": PROJECT, "key": "acme/market-study"}, "coordinated": True})
    bindings = [{"id": f"bnd_01jfb0q4z6x8n2m4k6h8g0f2d{n}", "project": PROJECT, "source": source, "path_prefix": ""}
                for n, source in enumerate(sources)]  # fmt: skip
    api.answer("listBindings", bindings, raw=not bindings)  # an empty list is sent as it is


def _marketing_share() -> dict[str, Any]:
    return {
        "id": SOURCE,
        "kind": "folder",
        "normalized_url": "urn:baton:folder:marketing share",
        "display_url": "urn:baton:folder:Marketing share",
        "provider": "onedrive",
        "path_case": "insensitive",
        "base_uri": "https://acme.sharepoint.com/sites/mkt/Shared%20Documents/",
    }


def _onedrive(tmp_path: Path) -> Path:
    folder = tmp_path / "OneDrive - Acme" / "Marketing"
    folder.mkdir(parents=True)
    return folder


def test_add_maps_a_folder_source_by_name_and_keeps_the_folders_place_on_this_device(
    baton: Baton, api: ApiServer, tmp_path: Path
) -> None:
    _bindings(api, _marketing_share())
    local = _onedrive(tmp_path)

    code, out, err = baton("watch", "add", "Marketing share", str(local), "--project", "acme/market-study")

    mapped = folders.load(baton.data)[SOURCE]
    assert (code, mapped.root, mapped.project, mapped.case_insensitive) == (0, os.path.realpath(local), PROJECT, True)
    assert "Watching Marketing share" in out, err
    sent = json.dumps([(call.path, call.body) for calls in api.by_operation.values() for call in calls])
    assert "OneDrive" not in sent  # the local folder never leaves the device


def test_add_refuses_a_git_working_tree_and_says_to_install_the_hooks_there(
    baton: Baton, api: ApiServer, tmp_path: Path
) -> None:
    repository = git_folder(tmp_path / "pricing-model")

    code, _, err = baton("watch", "add", "Marketing share", str(repository / "."), "--project", "acme/market-study")

    assert code == 2
    assert "git working tree" in err
    assert "baton hooks install" in err
    assert api.by_operation == {}


def test_add_refuses_a_source_that_is_not_a_folder(baton: Baton, api: ApiServer, tmp_path: Path) -> None:
    corpus = {"id": SOURCE, "kind": "corpus", "normalized_url": "urn:baton:corpus:eu-sources",
              "display_url": "urn:baton:corpus:eu-sources"}  # fmt: skip
    _bindings(api, corpus)

    code, _, err = baton("watch", "add", "eu-sources", str(_onedrive(tmp_path)), "--project", "acme/market-study")

    assert (code, "a corpus source" in err, folders.load(baton.data)) == (2, True, {})


def test_add_names_how_to_bind_a_folder_source_when_the_project_has_none(
    baton: Baton, api: ApiServer, tmp_path: Path
) -> None:
    _bindings(api)

    code, _, err = baton("watch", "add", "Marketing share", str(_onedrive(tmp_path)), "--project", "acme/market-study")

    assert code == 4
    assert "baton source bind urn:baton:folder:<name> --kind folder" in err


def test_remove_forgets_the_folder_and_its_index(baton: Baton, api: ApiServer, tmp_path: Path) -> None:
    _bindings(api, _marketing_share())
    baton("watch", "add", SOURCE, str(_onedrive(tmp_path)), "--project", "acme/market-study")
    Index.open(baton.data, SOURCE).close()

    code, out, _ = baton("watch", "remove", "Marketing share")

    assert (code, folders.load(baton.data), index_path(baton.data, SOURCE).exists()) == (0, {}, False)
    assert "Stopped watching Marketing share" in out


def test_status_lists_each_folder_and_the_records_waiting_for_baton(
    baton: Baton, api: ApiServer, tmp_path: Path
) -> None:
    _bindings(api, _marketing_share())
    baton("watch", "add", SOURCE, str(_onedrive(tmp_path)), "--project", "acme/market-study")
    buffer = WatchBuffer(baton.data, ORG)
    for seq in (1, 2):
        observation = {
            "client_seq": seq,
            "source": SOURCE,
            "event": "saved",
            "path": f"r{seq}.docx",
            "signal": "unattributed",
        }
        buffer.append(BufferedEvent("watch", None, observation, 1.0e12), now=1.0e12)

    code, out, _ = baton("watch", "status", "--json")

    report = json.loads(out)
    assert code == 0
    assert [(row["source"], row["buffered"], row["mode"]) for row in report["folders"]] == [(SOURCE, 2, None)]
    assert report["running"] is False


def test_run_without_the_watch_extra_says_how_to_install_it(baton: Baton, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "watchfiles", None)  # as an installation without the extra

    code, _, err = baton("watch", "run")

    assert code == 2
    assert f"which every install of the release includes: install baton again with {PASTE}" in err


def test_the_agent_without_the_watch_extra_ends_as_done_so_the_system_does_not_restart_it(
    baton: Baton, monkeypatch: pytest.MonkeyPatch
) -> None:
    """launchd's KeepAlive and systemd's Restart=on-failure start a failed agent again every 30 seconds."""
    monkeypatch.setitem(sys.modules, "watchfiles", None)

    code, _, err = baton("watch", "run", "--agent")

    assert code == 0
    assert f"which every install of the release includes: install baton again with {PASTE}" in err


def test_the_agent_ends_as_done_when_a_watcher_already_runs(baton: Baton) -> None:
    pytest.importorskip("watchfiles", reason="the watch extra is not installed")

    with FileLock(baton.data / "watch" / ".run.lock"):  # baton watch run in a terminal, say
        code, _, err = baton("watch", "run", "--agent")

    assert code == 0
    assert ALREADY_RUNNING in err


def test_install_registers_this_systems_agent_and_uninstall_removes_it(
    baton: Baton, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[list[str]] = []
    monkeypatch.setattr(agent, "run_system", lambda command: (ran.append(command), (0, ""))[1])

    installed = baton("watch", "install")
    definition = agent.installed(sys.platform, baton.env)
    removed = baton("watch", "uninstall")

    assert (installed[0], removed[0]) == (0, 0)
    assert definition is not None
    assert str(definition) in installed[1]
    assert agent.installed(sys.platform, baton.env) is None
    assert ran  # the system's own tool loaded and then unloaded it
    assert all(Path(part).name != "launchctl" or part == "launchctl" for command in ran for part in command)


def test_the_hook_never_loads_the_watcher(sandbox: dict[str, str]) -> None:
    """The start path stays light (rule 6 of layout.md): neither baton_cli.watch nor watchfiles on a hook call."""
    payload = json.dumps({"session_id": "s1", "hook_event_name": "Stop", "cwd": str(Path(sandbox["HOME"]))})
    environment = {**os.environ, **sandbox, "CLAUDECODE": "1"}

    run = subprocess.run(
        [sys.executable, "-X", "importtime", "-m", "baton_cli", "hook", "claude-code", "stop"],
        input=payload.encode(),
        env=environment,
        capture_output=True,
        timeout=20,
        check=True,
    )

    loaded = {line.split("|")[-1].strip() for line in run.stderr.decode().splitlines() if "|" in line}
    assert "baton_cli.hook.entry" in loaded
    assert sorted(name for name in loaded if name.startswith(("baton_cli.watch", "watchfiles"))) == []


def _mapped_share(baton: Baton, tmp_path: Path) -> Path:
    share = _onedrive(tmp_path)
    (share / "pricing").mkdir()
    folders.save(baton.data, folders.WatchedFolder(SOURCE, os.path.realpath(share), PROJECT, "Marketing share",
                                                   baton.origin, ORG, True))  # fmt: skip
    return share


def test_who_in_a_watched_folder_asks_about_the_folder_sources_path(
    baton: Baton, api: ApiServer, tmp_path: Path
) -> None:
    """R14.7: folders outside git resolve once baton watch maps them."""
    baton.cwd = _mapped_share(baton, tmp_path) / "pricing"
    api.answer("checkPaths", {"decision": "allow", "results": [{"path": "pricing/eu.xlsx", "status": "ok"}]})

    code, out, _ = baton("who", "eu.xlsx")

    (call,) = api.calls("checkPaths")
    assert (code, call.body["project"], call.body["source"], call.body["paths"]) == (
        0,
        PROJECT,
        SOURCE,
        ["pricing/eu.xlsx"],
    )
    assert "branch" not in call.body
    assert "pricing/eu.xlsx: ok" in out


def test_one_folder_mapped_at_two_local_paths_asks_about_one_source_and_names_anas_claim(
    baton: Baton, api: ApiServer, tmp_path: Path
) -> None:
    """AC-204 (R42.2): Ana maps "Marketing share" at ``Ana María/OneDrive - Acme/Marketing`` and Ben at
    ``ben/Library/CloudStorage/OneDrive-Acme/Marketing``; asked who holds ``pricing/eu.xlsx`` from either place, baton
    asks about the same source's ``pricing/eu.xlsx`` and the answer names Ana's claim."""
    places = {
        "Ana": tmp_path / "Ana María" / "OneDrive - Acme" / "Marketing",
        "Ben": tmp_path / "ben" / "Library" / "CloudStorage" / "OneDrive-Acme" / "Marketing",
    }
    conflict = {"claim": "clm_01jfb0q4z6x8n2m4k6h8g0f2d5", "mode": "exclusive", "patterns": ["pricing/eu.xlsx"]}
    held = {"path": "pricing/eu.xlsx", "status": "conflict", "conflicts": [conflict]}
    text = "pricing/eu.xlsx is held by Ana (exclusive)"
    answer = {"results": [held], "lost": [], "decision": "warn", "enforcement": "advise", "text": text}
    api.answer("checkPaths", answer)
    printed = {}
    for person, place in places.items():  # each person's device maps the source at its own local path
        (place / "pricing").mkdir(parents=True)
        folders.save(baton.data, folders.WatchedFolder(SOURCE, os.path.realpath(place), PROJECT, "Marketing share",
                                                       baton.origin, ORG, True))  # fmt: skip
        baton.cwd = place
        printed[person] = baton("who", str(place / "pricing" / "eu.xlsx"))[1]

    asked = [(call.body["source"], call.body["paths"]) for call in api.calls("checkPaths")]
    assert asked == [(SOURCE, ["pricing/eu.xlsx"])] * 2
    assert all(text in out for out in printed.values()), printed


def test_task_add_in_a_watched_folder_adds_to_the_folders_project(baton: Baton, api: ApiServer, tmp_path: Path) -> None:
    """R14.7: outside git, the folder baton watch mapped names the default project, as a bound repository does."""
    baton.cwd = _mapped_share(baton, tmp_path) / "pricing"
    api.answer("createItem", {"id": "T-iiaaaaaaaaaa", "type": "research", "title": "EU price survey"})

    code, out, err = baton("task", "add", "EU price survey", "--type", "research")

    assert (code, err) == (0, "")
    (call,) = api.calls("createItem")
    assert (call.body["project"], call.body["type"], call.body["title"]) == (PROJECT, "research", "EU price survey")
    assert api.calls("resolveProject") == []
    assert out.startswith("Added T-iiaaaaaaaaaa")


def test_trace_of_a_file_in_a_watched_folder_starts_at_the_folder_sources_path(
    baton: Baton, api: ApiServer, tmp_path: Path
) -> None:
    baton.cwd = _mapped_share(baton, tmp_path) / "pricing"
    api.answer("walkTrace", {"nodes": [], "edges": [], "next_cursor": None})

    code, out, err = baton("trace", "eu.xlsx")

    assert (code, err) == (0, "")
    (call,) = api.calls("walkTrace")
    assert call.path.split("?", 1)[1] == "node=path%3Apricing%2Feu.xlsx"
    assert out == "No trace links from path:pricing/eu.xlsx.\n"


def test_claim_in_a_watched_folder_claims_the_folder_sources_patterns_for_this_session(
    baton: Baton, api: ApiServer, tmp_path: Path
) -> None:
    baton.cwd = _mapped_share(baton, tmp_path)
    baton.in_agent_session()
    claim = {"id": "clm_01jfb0q4z6x8n2m4k6h8g0f2d4", "resource_key": f"path:{SOURCE}@**:drafts/**", "fencing_token": 7,
             "mode": "exclusive", "state": "granted"}  # fmt: skip
    api.answer("createClaim", {"outcome": "granted", "claim": claim})

    code, _, err = baton("claim", "drafts/**", "--reason", "writing the German section")

    (call,) = api.calls("createClaim")
    assert code == 0, err
    assert call.body["resource"] == {"kind": "path", "project": PROJECT, "source": SOURCE, "patterns": ["drafts/**"]}
    stored = json.loads((baton.data / "claims.json").read_text(encoding="utf-8"))
    assert stored["clm_01jfb0q4z6x8n2m4k6h8g0f2d4"]["session"] == baton.env["BATON_SESSION"]
