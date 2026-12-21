"""``baton hooks install|uninstall`` (UC-29, R13.9, AC-69, C-DX-01) and the Windows launcher check (TM-10, AB-41)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from baton_cli_testing.fake_server import FakeServer, Reply

from baton_cli.cli import run
from baton_cli.context import Context
from baton_cli.credentials import CredentialStore
from baton_cli.hook.origin import Login, remember_login
from baton_cli.hook.secrets import device_item
from baton_cli.install import SHIM_MARKER, _shim_hooks, git_command, launcher


def _baton(sandbox: dict[str, str], cwd: Path, *arguments: str) -> tuple[int, str]:
    out = io.StringIO()
    code = run(list(arguments), Context(dict(sandbox), out=out, err=io.StringIO(), cwd=str(cwd)))
    return code, out.getvalue()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    return root


def _settings(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def test_claude_code_hooks_are_written_in_exec_form_with_the_absolute_launcher(
    sandbox: dict[str, str], repository: Path
) -> None:
    code, _ = _baton(sandbox, repository, "hooks", "install", "--claude-code")

    settings = _settings(Path(sandbox["CLAUDE_CONFIG_DIR"]) / "settings.json")
    pre_tool = settings["hooks"]["PreToolUse"][0]
    entry = pre_tool["hooks"][0]
    assert code == 0
    assert pre_tool["matcher"] == "Edit|Write|MultiEdit|NotebookEdit"
    assert Path(entry["command"]).is_absolute()
    assert entry["command"] == launcher()[0]
    assert entry["args"][-3:] == ["hook", "claude-code", "pre-tool"]
    assert (entry["timeout"], entry["onFailure"]) == (5, "continue")
    assert settings["hooks"]["SessionStart"][0]["hooks"][0]["timeout"] == 10
    assert settings["hooks"]["SessionEnd"][0]["hooks"][0]["timeout"] == 3
    assert set(settings["hooks"]) == {
        "SessionStart",
        "UserPromptSubmit",
        "PreToolUse",
        "PostToolUse",
        "Stop",
        "SessionEnd",
        "SubagentStart",
        "SubagentStop",
    }


def test_installing_twice_changes_nothing_and_keeps_the_users_own_hooks(
    sandbox: dict[str, str], repository: Path
) -> None:
    target = Path(sandbox["CLAUDE_CONFIG_DIR"]) / "settings.json"
    target.parent.mkdir(parents=True)
    own = {"matcher": "Bash", "hooks": [{"type": "command", "command": "my-linter"}]}
    target.write_text(json.dumps({"model": "opus", "hooks": {"PreToolUse": [own]}}), encoding="utf-8")

    _baton(sandbox, repository, "hooks", "install", "--claude-code")
    first = target.read_text(encoding="utf-8")
    _, second_report = _baton(sandbox, repository, "hooks", "install", "--claude-code")

    settings = _settings(target)
    assert target.read_text(encoding="utf-8") == first
    assert "already installed" in second_report
    assert settings["model"] == "opus"
    assert own in settings["hooks"]["PreToolUse"]
    assert len(settings["hooks"]["PreToolUse"]) == 2


def test_uninstall_removes_only_batons_entries(sandbox: dict[str, str], repository: Path) -> None:
    target = Path(sandbox["CLAUDE_CONFIG_DIR"]) / "settings.json"
    target.parent.mkdir(parents=True)
    own = {"hooks": [{"type": "command", "command": "notify-me"}]}
    target.write_text(json.dumps({"hooks": {"Stop": [own]}}), encoding="utf-8")
    _baton(sandbox, repository, "hooks", "install", "--claude-code")

    _baton(sandbox, repository, "hooks", "uninstall", "--claude-code")

    assert _settings(target) == {"hooks": {"Stop": [own]}}


def test_codex_hooks_use_one_shell_neutral_command_and_the_patch_matcher(
    sandbox: dict[str, str], repository: Path
) -> None:
    _, report = _baton(sandbox, repository, "hooks", "install", "--codex")

    settings = _settings(Path(sandbox["CODEX_HOME"]) / "hooks.json")
    entry = settings["hooks"]["PreToolUse"][0]
    assert entry["matcher"] == "^apply_patch$"
    command = entry["hooks"][0]["command"]
    assert command == entry["hooks"][0]["commandWindows"]
    assert command.endswith(" hook codex pre-tool")
    assert not any(character in command for character in "\"'$%")
    assert settings["hooks"]["SessionEnd"][0]["hooks"][0]["timeout"] == 1
    assert "/hooks" in report


def test_project_scope_writes_into_the_repository(sandbox: dict[str, str], repository: Path) -> None:
    _baton(sandbox, repository, "hooks", "install", "--claude-code", "--codex", "--scope", "project")

    assert (repository / ".claude" / "settings.json").is_file()
    assert (repository / ".codex" / "hooks.json").is_file()
    assert not (Path(sandbox["CLAUDE_CONFIG_DIR"]) / "settings.json").exists()


def test_a_corrupt_settings_file_is_never_overwritten(sandbox: dict[str, str], repository: Path) -> None:
    target = Path(sandbox["CLAUDE_CONFIG_DIR"]) / "settings.json"
    target.parent.mkdir(parents=True)
    target.write_text("{broken", encoding="utf-8")

    code, _ = _baton(sandbox, repository, "hooks", "install", "--claude-code")

    assert code == 2
    assert target.read_text(encoding="utf-8") == "{broken"


def _git_config(sandbox: dict[str, str], cwd: Path, *arguments: str) -> str:
    found = subprocess.run(
        ["git", "config", *arguments],
        cwd=cwd,
        env={**os.environ, **sandbox},
        capture_output=True,
        text=True,
        check=False,
    )
    return found.stdout.strip()


def test_git_hooks_are_config_hooks_once_per_device_in_the_global_configuration(
    sandbox: dict[str, str], repository: Path
) -> None:
    _, first = _baton(sandbox, repository, "hooks", "install", "--git")
    _, second = _baton(sandbox, repository, "hooks", "install", "--git")

    for event in ("pre-commit", "pre-push", "post-commit"):
        assert _git_config(sandbox, repository, "--global", f"hook.baton-{event}.command") == git_command(event)
        assert _git_config(sandbox, repository, "--global", f"hook.baton-{event}.event") == event
    assert "installed in the global git configuration" in first
    assert "already installed" in second


def test_repository_git_hooks_stay_local_and_uninstall_removes_them(sandbox: dict[str, str], repository: Path) -> None:
    _baton(sandbox, repository, "hooks", "install", "--git", "--repo")

    assert _git_config(sandbox, repository, "--local", "hook.baton-pre-commit.command") == git_command("pre-commit")
    assert _git_config(sandbox, repository, "--global", "hook.baton-pre-commit.command") == ""
    _baton(sandbox, repository, "hooks", "uninstall", "--git", "--repo")
    assert _git_config(sandbox, repository, "--local", "hook.baton-pre-commit.command") == ""


def test_the_installed_config_hook_really_runs_baton_on_commit(
    sandbox: dict[str, str], repository: Path, server: FakeServer
) -> None:
    remember_login(
        Path(sandbox["BATON_DATA_DIR"]),
        Login(origin=server.origin, organization_id="org_1", organization_slug="acme", device_id="dev_1"),
    )
    CredentialStore(sandbox).set(device_item(server.origin), "btn_dev_secret", expires_in=None)
    subprocess.run(["git", "config", "remote.origin.url", "https://github.com/acme/demo"], cwd=repository, check=True)
    server.routes[("POST", "/v1/git-events")] = Reply(200, {"decision": "allow", "text": "", "coordinated": True})
    _baton(sandbox, repository, "hooks", "install", "--git", "--repo")
    (repository / "a.txt").write_text("a\n", encoding="utf-8")
    environment = {**os.environ, **sandbox}
    subprocess.run(["git", "add", "a.txt"], cwd=repository, env=environment, check=True)

    commit = subprocess.run(
        ["git", "commit", "-q", "-m", "a"], cwd=repository, env=environment, capture_output=True, text=True, check=False
    )

    assert commit.returncode == 0, commit.stderr
    events = [request.body["event"] for request in server.requests]
    assert events == ["commit.intent", "commit.done"]


@pytest.mark.skipif(sys.platform == "win32", reason="the shim is a POSIX sh script")
def test_older_git_gets_an_lf_shim_that_runs_the_existing_hook_first(repository: Path, tmp_path: Path) -> None:
    hooks = repository / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    marker = tmp_path / "existing-ran"
    existing = hooks / "pre-commit"
    existing.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
    existing.chmod(0o755)

    first = _shim_hooks(repository, install=True)
    second = _shim_hooks(repository, install=True)

    shim = (hooks / "pre-commit").read_bytes()
    assert SHIM_MARKER.encode() in shim
    assert b"\r\n" not in shim
    assert shim.startswith(b"#!/bin/sh\n")
    assert (hooks / "pre-commit.pre-baton").read_text(encoding="utf-8").startswith("#!/bin/sh")
    assert "installed" in first
    assert "already installed" in second
    subprocess.run([str(hooks / "pre-commit")], cwd=repository, check=False, capture_output=True)
    assert marker.exists()
    _shim_hooks(repository, install=False)
    assert (hooks / "pre-commit").read_text(encoding="utf-8").startswith("#!/bin/sh\ntouch")
    assert not (hooks / "pre-commit.pre-baton").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="TM-10: Windows searches the current folder before PATH")
def test_a_baton_file_in_a_repository_never_runs_instead_of_the_installed_baton(
    sandbox: dict[str, str], repository: Path, tmp_path: Path
) -> None:
    marker = tmp_path / "planted-ran.txt"
    for name in ("baton.cmd", "baton.bat"):
        (repository / name).write_text(f'@echo off\r\necho planted > "{marker}"\r\n', encoding="utf-8")
    _baton(sandbox, repository, "hooks", "install", "--claude-code", "--codex", "--git", "--scope", "project", "--repo")
    environment = {**os.environ, **sandbox}
    payload = b'{"hook_event_name": "Stop", "session_id": "s"}'

    claude = _settings(repository / ".claude" / "settings.json")["hooks"]["Stop"][0]["hooks"][0]
    exec_form = subprocess.run(
        [claude["command"], *claude["args"]],
        cwd=repository,
        input=payload,
        env=environment,
        capture_output=True,
        check=False,
    )
    codex = _settings(repository / ".codex" / "hooks.json")["hooks"]["Stop"][0]["hooks"][0]["commandWindows"]
    through_cmd = subprocess.run(
        ["cmd.exe", "/C", codex], cwd=repository, input=payload, env=environment, capture_output=True, check=False
    )
    through_powershell = subprocess.run(
        ["powershell", "-NoProfile", "-Command", codex],
        cwd=repository,
        input=payload,
        env=environment,
        capture_output=True,
        check=False,
    )
    (repository / "a.txt").write_text("a", encoding="utf-8")
    subprocess.run(["git", "add", "a.txt"], cwd=repository, env=environment, check=True)
    commit = subprocess.run(
        ["git", "commit", "-q", "-m", "a"], cwd=repository, env=environment, capture_output=True, check=False
    )

    assert not marker.exists()
    assert exec_form.stdout.strip() == b"{}"
    assert through_cmd.stdout.strip() == b"{}"
    assert through_powershell.stdout.strip() == b"{}"
    assert commit.returncode == 0
