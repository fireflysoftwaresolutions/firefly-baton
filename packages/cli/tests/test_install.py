"""``baton hooks install|uninstall`` (UC-29, R13.9, AC-69, C-DX-01) and the Windows launcher check (TM-10, AB-41)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from baton_cli_testing.fake_server import FakeServer, Reply

from baton_cli.cli import run
from baton_cli.context import Context
from baton_cli.credentials import CredentialStore
from baton_cli.hook.files import replace_member_file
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
    """AC-481: A shell command that writes a file is caught at commit."""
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


# Codex's MCP server: the [mcp_servers.baton] table of config.toml (D312, hooks.md) ---------------------------------

LOGIN = "https://baton.acme.dev"
MEMBERS_CONFIG = """\
# my Codex settings
model = "gpt-5"  # keep this comment

[mcp_servers.notes]
command = "notes-mcp"
args = ["--quiet"]

[profiles.deep]
model_reasoning_effort = "high"
"""


def _logged_in(sandbox: dict[str, str]) -> None:
    remember_login(
        Path(sandbox["BATON_DATA_DIR"]),
        Login(origin=LOGIN, organization_id="org_1", organization_slug="acme", device_id="dev_1"),
    )


def _config(sandbox: dict[str, str]) -> Path:
    return Path(sandbox["CODEX_HOME"]) / "config.toml"


def _toml(path: Path) -> dict[str, Any]:
    import tomllib

    return tomllib.loads(path.read_text(encoding="utf-8"))


def _ours() -> dict[str, str]:
    """The table the CLI writes: Codex passes the helper no variable but PATH, so arguments name the host and the
    server, the table's own url, which the helper then serves whichever login is the default (D741)."""
    helper = [*launcher(), "mcp-headers", "--host", "codex", "--url", f"{LOGIN}/mcp"]
    return {"url": f"{LOGIN}/mcp", "http_headers_helper": " ".join(helper)}


def test_codex_install_writes_the_mcp_table_at_the_login_origin_and_keeps_the_rest_of_config_toml(
    sandbox: dict[str, str], repository: Path
) -> None:
    _logged_in(sandbox)
    _config(sandbox).parent.mkdir(parents=True, exist_ok=True)
    _config(sandbox).write_text(MEMBERS_CONFIG, encoding="utf-8")
    sandbox["BATON_URL"] = "https://elsewhere.example"  # never the table's address: the login origin is

    code, report = _baton(sandbox, repository, "hooks", "install", "--codex")

    text = _config(sandbox).read_text(encoding="utf-8")
    assert code == 0
    assert _toml(_config(sandbox))["mcp_servers"] == {
        "notes": {"command": "notes-mcp", "args": ["--quiet"]},
        "baton": _ours(),
    }
    assert text.startswith(MEMBERS_CONFIG)  # the member's own lines, comments included, byte for byte
    assert f"installed in {_config(sandbox)}" in report


def test_codex_install_says_which_values_of_an_old_table_it_replaced(sandbox: dict[str, str], repository: Path) -> None:
    _logged_in(sandbox)
    _config(sandbox).parent.mkdir(parents=True, exist_ok=True)
    _config(sandbox).write_text(
        'model = "gpt-5"\n\n[mcp_servers.baton]\nurl = "https://old.example/mcp"\nbearer_token_env_var = "BATON_X"\n\n'
        '[mcp_servers.baton.http_headers]\nX-Old = "1"\n\n[mcp_servers.notes]\ncommand = "notes-mcp"\n',
        encoding="utf-8",
    )

    _, report = _baton(sandbox, repository, "hooks", "install", "--codex")

    config = _toml(_config(sandbox))
    assert config["mcp_servers"] == {"baton": _ours(), "notes": {"command": "notes-mcp"}}
    assert config["model"] == "gpt-5"
    assert "replaced bearer_token_env_var, http_headers, url" in report


def test_codex_install_twice_changes_nothing(sandbox: dict[str, str], repository: Path) -> None:
    _logged_in(sandbox)
    _baton(sandbox, repository, "hooks", "install", "--codex")
    first = _config(sandbox).read_bytes()

    _, report = _baton(sandbox, repository, "hooks", "install", "--codex")

    assert _config(sandbox).read_bytes() == first
    assert f"already installed in {_config(sandbox)}" in report


def test_without_a_login_codex_install_writes_the_hooks_and_skips_the_table(
    sandbox: dict[str, str], repository: Path
) -> None:
    code, report = _baton(sandbox, repository, "hooks", "install", "--codex")

    assert code == 0
    assert (Path(sandbox["CODEX_HOME"]) / "hooks.json").is_file()
    assert not _config(sandbox).exists()
    assert "Run baton login, then baton hooks install --codex again." in report


@pytest.mark.parametrize(
    "origin", ["https://[2001:db8::1]", "https://bücher.example"], ids=["an IPv6 literal", "a host outside ASCII"]
)
def test_codex_install_writes_no_table_for_a_server_whose_address_a_shell_would_change(
    sandbox: dict[str, str], repository: Path, origin: str
) -> None:
    """Codex runs the helper through sh -c or cmd /C, which would change the --url the table's url must equal."""
    remember_login(
        Path(sandbox["BATON_DATA_DIR"]),
        Login(origin=origin, organization_id="org_1", organization_slug="acme", device_id="dev_1"),
    )

    code, report = _baton(sandbox, repository, "hooks", "install", "--codex")

    assert code == 0
    assert (Path(sandbox["CODEX_HOME"]) / "hooks.json").is_file()
    assert not _config(sandbox).exists()
    assert (
        f"Codex runs the header helper through a shell, which would change {origin}/mcp: sign in with the server's "
        "DNS name, then run baton hooks install --codex again."
    ) in report


def test_codex_uninstall_removes_the_table_and_nothing_else(sandbox: dict[str, str], repository: Path) -> None:
    _logged_in(sandbox)
    _config(sandbox).parent.mkdir(parents=True, exist_ok=True)
    _config(sandbox).write_text(MEMBERS_CONFIG, encoding="utf-8")
    _baton(sandbox, repository, "hooks", "install", "--codex")

    _, report = _baton(sandbox, repository, "hooks", "uninstall", "--codex")

    assert _config(sandbox).read_text(encoding="utf-8") == MEMBERS_CONFIG
    assert f"removed from {_config(sandbox)}" in report
    assert not (Path(sandbox["CODEX_HOME"]) / "hooks.json").exists() or "hook codex" not in (
        Path(sandbox["CODEX_HOME"]) / "hooks.json"
    ).read_text(encoding="utf-8")


def test_a_baton_server_defined_outside_its_own_table_is_never_rewritten(
    sandbox: dict[str, str], repository: Path
) -> None:
    """An inline table or dotted keys cannot be changed line by line; baton says what to do and changes nothing."""
    _logged_in(sandbox)
    _config(sandbox).parent.mkdir(parents=True, exist_ok=True)
    inline = '[mcp_servers]\nbaton = { url = "https://old.example/mcp" }\n'
    _config(sandbox).write_text(inline, encoding="utf-8")
    err = io.StringIO()

    code = run(["hooks", "install", "--codex"], Context(dict(sandbox), out=io.StringIO(), err=err, cwd=str(repository)))

    assert code == 2
    assert _config(sandbox).read_text(encoding="utf-8") == inline
    assert "[mcp_servers.baton]" in err.getvalue()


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


def test_a_rebase_onto_a_main_that_changed_300_files_sends_none_of_them_to_baton(
    sandbox: dict[str, str], repository: Path, server: FakeServer
) -> None:
    """AC-59: with baton's git hooks installed, Ana's branch is rebased onto main, which changed 300 files; the rebase
    sends baton nothing, so no claim is made and no edit is recorded for those files, while her next commit after it
    is checked and recorded with its own file only."""
    remember_login(
        Path(sandbox["BATON_DATA_DIR"]),
        Login(origin=server.origin, organization_id="org_1", organization_slug="acme", device_id="dev_1"),
    )
    CredentialStore(sandbox).set(device_item(server.origin), "btn_dev_secret", expires_in=None)
    environment = {**os.environ, **sandbox}

    def git(*arguments: str) -> str:
        done = subprocess.run(["git", *arguments], cwd=repository, env=environment, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        return done.stdout.strip()

    git("config", "remote.origin.url", "https://github.com/acme/demo")
    (repository / "README.md").write_text("demo\n", encoding="utf-8")
    git("add", "README.md")
    git("commit", "-q", "-m", "initial")
    git("checkout", "-q", "-b", "feat/refunds")
    (repository / "refunds.py").write_text("refunds\n", encoding="utf-8")
    git("add", "refunds.py")
    git("commit", "-q", "-m", "refunds")
    git("checkout", "-q", "main")
    (repository / "lib").mkdir()
    for index in range(300):
        (repository / "lib" / f"{index:03}.py").write_text(f"{index}\n", encoding="utf-8")
    git("add", "lib")
    git("commit", "-q", "-m", "main moves on")
    git("checkout", "-q", "feat/refunds")
    server.routes[("POST", "/v1/git-events")] = Reply(200, {"decision": "allow", "text": "", "coordinated": True})
    _baton(sandbox, repository, "hooks", "install", "--git", "--repo")

    git("rebase", "-q", "main")
    during = list(server.requests)
    (repository / "refunds.py").write_text("refunds, again\n", encoding="utf-8")
    git("commit", "-q", "-am", "refunds again")

    assert git("rev-parse", "HEAD~2") == git("rev-parse", "main")
    assert during == []
    after = [
        (request.path, request.body["event"], [e["path"] for e in request.body["paths"]]) for request in server.requests
    ]
    assert after == [
        ("/v1/git-events", "commit.intent", ["refunds.py"]),
        ("/v1/git-events", "commit.done", ["refunds.py"]),
    ]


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


def _keg(prefix: Path, version: str) -> Path:
    """A Homebrew keg of the CLI: ``<prefix>/Cellar/firefly-baton-cli/<version>/libexec/bin/{python,baton}``."""
    bin_folder = prefix / "Cellar" / "firefly-baton-cli" / version / "libexec" / "bin"
    bin_folder.mkdir(parents=True)
    for name in ("python", "baton"):
        (bin_folder / name).write_text("#!/bin/sh\n", encoding="utf-8")
    return bin_folder


@pytest.mark.skipif(sys.platform == "win32", reason="Homebrew kegs and their opt links exist on macOS and Linux")
def test_from_a_homebrew_keg_the_hooks_run_the_opt_link_that_brew_upgrade_moves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``brew upgrade`` removes the old keg: a hook that names it would stop running at the next release."""
    keg = _keg(tmp_path, "26.12.0")
    (tmp_path / "opt").mkdir()
    (tmp_path / "opt" / "firefly-baton-cli").symlink_to(Path("..") / "Cellar" / "firefly-baton-cli" / "26.12.0")
    monkeypatch.setattr(sys, "executable", str(keg / "python"))

    assert launcher() == [str(tmp_path.resolve() / "opt" / "firefly-baton-cli" / "libexec" / "bin" / "baton")]


@pytest.mark.skipif(sys.platform == "win32", reason="Homebrew kegs and their opt links exist on macOS and Linux")
def test_a_keg_whose_opt_link_names_another_version_keeps_its_own_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The opt link names the newest keg: an older one still running must not point the hooks at another install."""
    old = _keg(tmp_path, "26.12.0")
    _keg(tmp_path, "26.12.1")
    (tmp_path / "opt").mkdir()
    (tmp_path / "opt" / "firefly-baton-cli").symlink_to(Path("..") / "Cellar" / "firefly-baton-cli" / "26.12.1")
    monkeypatch.setattr(sys, "executable", str(old / "python"))

    assert launcher() == [str((old / "baton").resolve())]


def _scripts(root: Path, version: str) -> Path:
    """The install script's environment of one release, ``<root>/cli/<version>``, with its Python and launcher."""
    folder = root / "cli" / version / ("Scripts" if os.name == "nt" else "bin")
    folder.mkdir(parents=True)
    for name in ("python", "baton"):
        (folder / (f"{name}.exe" if os.name == "nt" else name)).write_text("#!/bin/sh\n", encoding="utf-8")
    return folder


def _point_current(root: Path, version: str) -> None:
    """``<root>/cli/current`` at a version, as the install script points it: a junction on Windows, a link elsewhere."""
    link, target = root / "cli" / "current", root / "cli" / version
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(version)


def test_from_the_install_script_the_hooks_run_the_current_link_that_an_upgrade_moves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The install script keeps two versions and points ``current`` at the newest: a hook that named a version folder
    would stop running two upgrades later, and would run the old version until then."""
    scripts = _scripts(tmp_path, "26.12.0")
    _point_current(tmp_path, "26.12.0")
    monkeypatch.setattr(sys, "executable", str(scripts / ("python.exe" if os.name == "nt" else "python")))

    expected = tmp_path.resolve() / "cli" / "current" / scripts.name / ("baton.exe" if os.name == "nt" else "baton")
    assert launcher() == [str(expected)]


def test_an_install_whose_current_link_names_another_version_keeps_its_own_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``current`` names the newest version: the previous one, still running, must not point the hooks at it."""
    old = _scripts(tmp_path, "26.12.0")
    _scripts(tmp_path, "26.12.1")
    _point_current(tmp_path, "26.12.1")
    monkeypatch.setattr(sys, "executable", str(old / ("python.exe" if os.name == "nt" else "python")))

    assert launcher() == [str((old / ("baton.exe" if os.name == "nt" else "baton")).resolve())]


def test_the_codex_table_reads_back_any_launcher_path_exactly(tmp_path: Path) -> None:
    """TOML takes no raw DEL and no surrogate escapes, which a JSON encoder would write."""
    from baton_cli import codex

    config = tmp_path / "config.toml"
    table = {"url": f"{LOGIN}/mcp", "http_headers_helper": "/Users/ana\x7f/\U0001f600 baton/bin/baton mcp-headers"}

    codex.write_table(config, table)

    assert _toml(config)["mcp_servers"]["baton"] == table


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_a_codex_config_the_cli_creates_is_readable_by_its_owner_only(
    sandbox: dict[str, str], repository: Path
) -> None:
    """A member's Codex config can hold their own secrets later; an existing file keeps the mode it has."""
    _logged_in(sandbox)

    _baton(sandbox, repository, "hooks", "install", "--codex")

    assert oct(_config(sandbox).stat().st_mode & 0o777) == "0o600"


# The member's own files: a link stays a link, and no temporary name can be planted --------------------------------


def _host_file(sandbox: dict[str, str], host: str) -> Path:
    return _config(sandbox) if host == "codex" else Path(sandbox["CLAUDE_CONFIG_DIR"]) / "settings.json"


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need a privilege on Windows")
@pytest.mark.parametrize("host", ["codex", "claude-code"])
def test_a_host_file_linked_from_a_dotfiles_folder_stays_a_link_and_its_target_gets_the_change(
    sandbox: dict[str, str], repository: Path, tmp_path: Path, host: str
) -> None:
    _logged_in(sandbox)
    real = tmp_path / "dotfiles" / f"{host}-settings"
    real.parent.mkdir()
    real.write_text(MEMBERS_CONFIG if host == "codex" else '{"model": "opus"}\n', encoding="utf-8")
    os.chmod(real, 0o640)
    link = _host_file(sandbox, host)
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(real)

    code, _ = _baton(sandbox, repository, "hooks", "install", f"--{host}")

    assert (code, link.is_symlink()) == (0, True)
    assert os.readlink(link) == str(real)
    if host == "codex":
        assert _toml(real)["mcp_servers"]["baton"] == _ours()
        assert real.read_text(encoding="utf-8").startswith(MEMBERS_CONFIG)
    else:
        assert (_settings(real)["model"], "SessionStart" in _settings(real)["hooks"]) == ("opus", True)
    assert oct(real.stat().st_mode & 0o777) == "0o640"


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need a privilege on Windows")
@pytest.mark.parametrize("host", ["codex", "claude-code"])
def test_a_link_planted_at_the_temporary_name_beside_the_host_file_is_never_written_through(
    sandbox: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, host: str
) -> None:
    """The temporary name is known here (process, thread and clock fixed), so the link sits exactly where the new
    content would be written: the exclusive, no-follow create refuses it and nothing reaches the link's target."""
    target = _host_file(sandbox, host)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("{}\n", encoding="utf-8")
    victim = tmp_path / "victim.txt"
    victim.write_text("the victim's own content\n", encoding="utf-8")
    monkeypatch.setattr(os, "getpid", lambda: 4242)
    monkeypatch.setattr(time, "monotonic_ns", lambda: 1_000_000_000)
    temporary = target.parent / f".{target.name}.4242.{threading.get_ident()}.1000000000"
    temporary.symlink_to(victim)

    with pytest.raises(FileExistsError):
        replace_member_file(target, '{"hooks": {}}\n')

    assert victim.read_text(encoding="utf-8") == "the victim's own content\n"
    assert target.read_text(encoding="utf-8") == "{}\n"
    assert temporary.is_symlink()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_rewriting_the_claude_settings_keeps_the_files_mode(sandbox: dict[str, str], repository: Path) -> None:
    """A member who keeps their settings owner-only, as they can hold an API key, keeps them so."""
    target = _host_file(sandbox, "claude-code")
    target.parent.mkdir(parents=True)
    target.write_text('{"env": {"ANTHROPIC_API_KEY": "placeholder"}}\n', encoding="utf-8")
    os.chmod(target, 0o600)

    _baton(sandbox, repository, "hooks", "install", "--claude-code")

    assert (oct(target.stat().st_mode & 0o777), "hooks" in _settings(target)) == ("0o600", True)
