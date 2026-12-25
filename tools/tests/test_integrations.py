"""The agent host integrations: the check finds every drift from contracts/packaging.md, and the build fixes it.

Each test works on a copy of what the check reads (integrations/, contracts/packaging.md, contracts/mcp-tools.json and
the CLI's pyproject.toml), changes one thing the way a careless edit would, and asserts the problem the check reports.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from tools.build_integrations import RELEASE_PACKAGES, BuildError, build, cli_version, release_version
from tools.build_integrations import main as build_main
from tools.check_integrations import ROOT, main, problems
from tools.release_bundle import stamp_setup

OWNED = (
    "skill",
    "claude-code-plugin",
    "claude-code-marketplace",
    "claude-code-cloud",
    "codex-plugin",
    "codex-marketplace",
    "codex-cloud",
    "github-action",
)
CLAUDE_HOOKS = "integrations/claude-code-plugin/hooks/hooks.json"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    copy = tmp_path / "repo"
    for name in OWNED:
        shutil.copytree(ROOT / "integrations" / name, copy / "integrations" / name)
    # tools/build_integrations.py copies LICENSE into every integration a release zips, the ChatGPT app included.
    shutil.copytree(ROOT / "integrations/chatgpt-app", copy / "integrations/chatgpt-app")
    for relative in ("LICENSE", "contracts/packaging.md", "contracts/mcp-tools.json", "packages/cli/pyproject.toml"):
        (copy / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, copy / relative)
    # It also copies LICENSE and NOTICE beside each package the release ships.
    shutil.copy2(ROOT / "NOTICE", copy / "NOTICE")
    for package in RELEASE_PACKAGES:
        (copy / package).mkdir(parents=True, exist_ok=True)
        for name in ("LICENSE", "NOTICE"):
            shutil.copy2(ROOT / package / name, copy / package / name)
    return copy


def _edit_json(root: Path, relative: str, change: Callable[[Any], None]) -> None:
    path = root / relative
    document = json.loads(path.read_text(encoding="utf-8"))
    change(document)
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def _edit_text(root: Path, relative: str, old: str, new: str) -> None:
    path = root / relative
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"{relative} must hold {old!r} exactly once"
    path.write_text(text.replace(old, new), encoding="utf-8")


def _cli_version(root: Path, version: str) -> None:
    path = root / "packages/cli/pyproject.toml"
    text = re.sub(r'(?m)^version = ".*"$', f'version = "{version}"', path.read_text(encoding="utf-8"), count=1)
    path.write_text(text, encoding="utf-8")


def _one(found: list[str], *words: str) -> str:
    matching = [problem for problem in found if all(word in problem for word in words)]
    assert len(matching) == 1, f"expected one problem with {words}, found {found}"
    return matching[0]


def test_the_shipped_integrations_pass_the_check() -> None:
    assert problems(ROOT) == []


def test_the_claude_code_hooks_must_equal_the_contract_json(root: Path) -> None:
    _edit_json(root, CLAUDE_HOOKS, lambda d: d["hooks"]["PreToolUse"][0].update(matcher="Edit|Write|Bash"))
    assert "contracts/packaging.md" in _one(problems(root), CLAUDE_HOOKS, "PreToolUse")


def test_a_hook_the_contract_gains_is_missing_from_the_plugin(root: Path) -> None:
    _edit_text(
        root,
        "contracts/packaging.md",
        '"timeout": 3, "onFailure": "continue"}]}],',
        '"timeout": 4, "onFailure": "continue"}]}],',
    )
    assert "SessionEnd" in _one(problems(root), CLAUDE_HOOKS)


def test_baton_hooks_install_writes_the_contracts_claude_code_hooks(root: Path) -> None:
    _edit_text(
        root,
        "contracts/packaging.md",
        '"timeout": 3, "onFailure": "continue"}]}],',
        '"timeout": 4, "onFailure": "continue"}]}],',
    )
    assert "SessionEnd" in _one(problems(root), "baton_cli/install.py")


@pytest.mark.parametrize("name", ["hooks.json", "hooks/hooks.json", "mcp.json", ".mcp.json"])
def test_the_codex_plugin_ships_no_hooks_and_no_mcp_server(root: Path, name: str) -> None:
    path = root / "integrations/codex-plugin" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"hooks": {}}\n' if "hooks" in name else '{"mcpServers": {}}\n', encoding="utf-8")
    assert "baton hooks install --codex" in _one(problems(root), f"integrations/codex-plugin/{name}")


def test_the_cloud_settings_carry_the_same_hooks_as_the_plugin(root: Path) -> None:
    _edit_json(root, "integrations/claude-code-cloud/.claude/settings.json", lambda d: d["hooks"].pop("Stop"))
    assert "Stop" in _one(problems(root), "integrations/claude-code-cloud/.claude/settings.json")


def test_the_cloud_mcp_configuration_is_the_plugins(root: Path) -> None:
    _edit_json(
        root,
        "integrations/claude-code-cloud/.mcp.json",
        lambda d: d["mcpServers"]["baton"].update(headers={"Authorization": "Bearer ${BATON_TOKEN}"}),
    )
    _one(problems(root), "integrations/claude-code-cloud/.mcp.json", "integrations/claude-code-plugin/.mcp.json")


def _rename(document: Any) -> None:
    document["name"] = "Baton Plugin"


def _escape(document: Any) -> None:
    document["plugins"][0]["source"]["path"] = "integrations/../../claude-code-plugin"


def _claude_helper(document: Any) -> None:
    server = document["mcpServers"]["baton"]
    server["headers_helper"] = server.pop("headersHelper")


def _skills_path(document: Any) -> None:
    document["skills"] = "skills/"


def _codex_hooks(document: Any) -> None:
    document["hooks"] = "./hooks.json"


def _policy(document: Any) -> None:
    del document["plugins"][0]["policy"]


@pytest.mark.parametrize(
    ("relative", "change", "words"),
    [
        ("integrations/claude-code-plugin/.claude-plugin/plugin.json", _rename, ("name",)),
        ("integrations/claude-code-marketplace/.claude-plugin/marketplace.json", _escape, ("path",)),
        ("integrations/claude-code-plugin/.mcp.json", _claude_helper, ("headers_helper",)),
        ("integrations/codex-plugin/.codex-plugin/plugin.json", _skills_path, ("skills",)),
        ("integrations/codex-plugin/.codex-plugin/plugin.json", _codex_hooks, ("hooks",)),
        ("integrations/codex-marketplace/.agents/plugins/marketplace.json", _policy, ("policy",)),
    ],
    ids=[
        "claude plugin.json",
        "claude marketplace.json",
        "claude .mcp.json",
        "codex plugin.json",
        "codex plugin.json declaring hooks",
        "codex marketplace.json",
    ],
)
def test_each_manifest_is_validated_against_its_schema(
    root: Path, relative: str, change: Callable[[Any], None], words: tuple[str, ...]
) -> None:
    _edit_json(root, relative, change)
    assert "schema" in _one(problems(root), relative, *words)


def test_the_action_uses_only_actions_pinned_by_commit(root: Path) -> None:
    path = root / "integrations/github-action/action.yml"
    action = yaml.safe_load(path.read_text(encoding="utf-8"))
    uses = next(step for step in action["runs"]["steps"] if "uses" in step)
    uses["uses"] = uses["uses"].split("@", 1)[0] + "@v7"
    path.write_text(yaml.safe_dump(action, sort_keys=False), encoding="utf-8")
    assert "commit SHA" in _one(problems(root), "action.yml")


def test_the_action_never_puts_an_input_inside_a_run_script(root: Path) -> None:
    path = root / "integrations/github-action/action.yml"
    action = yaml.safe_load(path.read_text(encoding="utf-8"))
    run = next(step for step in action["runs"]["steps"] if "run" in step)
    run["run"] = 'echo "${{ inputs.baton-url }}"\n' + run["run"]
    path.write_text(yaml.safe_dump(action, sort_keys=False), encoding="utf-8")
    assert "${{" in _one(problems(root), "action.yml", "run")


def test_the_action_never_writes_an_environment_file(root: Path) -> None:
    path = root / "integrations/github-action/action.yml"
    action = yaml.safe_load(path.read_text(encoding="utf-8"))
    run = next(step for step in action["runs"]["steps"] if "run" in step)
    run["run"] += 'echo "$RUNNER_TEMP/baton-bin" >> "$GITHUB_PATH"\n'
    path.write_text(yaml.safe_dump(action, sort_keys=False), encoding="utf-8")
    assert "github-env" in _one(problems(root), "action.yml", "GITHUB_PATH")


def _edit_action(root: Path, change: Callable[[dict[str, Any]], None]) -> None:
    path = root / "integrations/github-action/action.yml"
    action = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(action)
    path.write_text(yaml.safe_dump(action, sort_keys=False), encoding="utf-8")


def _last_step(action: dict[str, Any]) -> dict[str, Any]:
    step: dict[str, Any] = action["runs"]["steps"][-1]
    return step


def test_the_check_must_pass_the_workflows_outage_rule_to_the_cli(root: Path) -> None:
    def drop(action: dict[str, Any]) -> None:
        step = _last_step(action)
        step["run"] = step["run"].replace('flags=(--on-unreachable "$ON_UNREACHABLE")', "flags=()")

    _edit_action(root, drop)
    assert "--on-unreachable" in _one(problems(root), "action.yml", "last step")


def test_the_outage_rule_passes_by_default(root: Path) -> None:
    _edit_action(root, lambda action: action["inputs"]["on-unreachable"].update(default="fail"))
    assert "on-unreachable" in _one(problems(root), "action.yml", "default pass")


def test_a_fork_is_never_an_input_a_workflow_can_switch_off(root: Path) -> None:
    fork = {"description": "a fork", "required": False, "default": "false"}
    _edit_action(root, lambda action: action["inputs"].update(fork=fork))
    assert "from the event's repositories" in _one(problems(root), "action.yml", "`fork`")


def test_the_fork_flag_comes_from_the_events_repositories(root: Path) -> None:
    _edit_action(root, lambda action: _last_step(action)["env"].update(FORK="${{ inputs.head-branch == 'x' }}"))
    assert "FORK" in _one(problems(root), "action.yml", "head.repo.full_name")


def test_the_action_installs_the_cli_from_its_own_lockfile(root: Path) -> None:
    def tool_install(action: dict[str, Any]) -> None:
        install = next(step for step in action["runs"]["steps"] if step["name"].startswith("Install"))
        install["run"] = 'uv tool install --force "$ACTION_PATH/../../packages/cli"\n'

    _edit_action(root, tool_install)
    assert "uv.lock" in _one(problems(root), "action.yml", "uv sync --frozen")


def test_a_plugin_copy_of_the_skill_that_drifts_is_reported(root: Path) -> None:
    copy = root / "integrations/codex-plugin/skills/baton/SKILL.md"
    copy.write_text(copy.read_text(encoding="utf-8") + "\nA local edit.\n", encoding="utf-8")
    assert "build_integrations.py" in _one(problems(root), "integrations/codex-plugin/skills/baton")


def test_a_skill_over_5000_characters_is_reported(root: Path) -> None:
    source = root / "integrations/skill/baton/SKILL.md"
    source.write_text(source.read_text(encoding="utf-8") + "x" * 5000, encoding="utf-8")
    assert "5,000" in _one(problems(root), "integrations/skill/baton/SKILL.md")


def test_the_skill_references_list_every_mcp_tool(root: Path) -> None:
    def add_tool(document: Any) -> None:
        document["tools"].append({**document["tools"][0], "name": "baton_new_tool"})

    _edit_json(root, "contracts/mcp-tools.json", add_tool)
    assert "baton_new_tool" in _one(problems(root), "references")


def test_every_version_follows_the_cli(root: Path) -> None:
    _cli_version(root, "26.12.4")
    stale = [problem for problem in problems(root) if "26.12.4" in problem]
    # The two plugin manifests, the Claude marketplace's version and tag, the Codex marketplace's tag, the skill,
    # and both cloud setup scripts' tags.
    assert len(stale) == 8, stale
    setups = sorted(problem.split(":")[0] for problem in stale if "stamped_ref" in problem)
    assert setups == ["integrations/claude-code-cloud/setup.sh", "integrations/codex-cloud/setup.sh"]


def test_a_committed_cloud_setup_never_carries_the_hash_of_install_sh(root: Path) -> None:
    """Only the release's zip carries it: a hash in the repository's copy would pass for any release's install.sh."""
    setup = root / "integrations/claude-code-cloud/setup.sh"
    text = setup.read_text(encoding="utf-8")
    setup.write_text(
        text.replace('stamped_install_sha256=""', f'stamped_install_sha256="{"a" * 64}"'), encoding="utf-8"
    )

    found = [problem for problem in problems(root) if "stamped_install_sha256" in problem]

    assert len(found) == 1, found
    assert found[0].startswith('integrations/claude-code-cloud/setup.sh: the line `stamped_install_sha256=""`')
    assert build(root) == ["integrations/claude-code-cloud/setup.sh"]
    assert setup.read_text(encoding="utf-8") == text


def test_build_stamps_the_cli_version_and_copies_the_skill(root: Path) -> None:
    _cli_version(root, "26.12.4.dev0")
    changed = build(root)
    marketplace = json.loads(
        (root / "integrations/claude-code-marketplace/.claude-plugin/marketplace.json").read_text(encoding="utf-8")
    )
    assert marketplace["plugins"][0]["source"]["ref"] == "v26.12.4"
    assert "integrations/codex-plugin/.codex-plugin/plugin.json" in changed
    assert problems(root) == []


def test_build_twice_changes_nothing_the_second_time(root: Path) -> None:
    _cli_version(root, "26.12.5")
    build(root)
    assert build(root) == []


def test_build_removes_a_stale_file_from_a_plugin_copy_of_the_skill(root: Path) -> None:
    stale = root / "integrations/claude-code-plugin/skills/baton/references/old.md"
    stale.write_text("an old reference\n", encoding="utf-8")
    assert "integrations/claude-code-plugin/skills/baton/references/old.md" in build(root)
    assert not stale.exists()


def test_a_cli_version_that_is_not_calver_stops_the_build_with_its_fix(root: Path) -> None:
    _cli_version(root, "1.2.0")
    with pytest.raises(BuildError, match="dev calver"):
        build(root)


@pytest.mark.parametrize(
    ("pep440", "calver"),
    [("26.12.0.dev0", "26.12.0"), ("26.12.3", "26.12.3"), ("27.1.0rc1", "27.1.0")],
)
def test_the_release_version_is_the_calver_part_of_the_cli_version(pep440: str, calver: str) -> None:
    assert release_version(pep440) == calver


def test_the_check_command_exits_1_and_names_each_problem(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _edit_json(root, CLAUDE_HOOKS, lambda d: d["hooks"]["PostToolUse"][0].update(matcher="Edit"))
    assert main([str(root)]) == 1
    assert CLAUDE_HOOKS in capsys.readouterr().out


@pytest.mark.parametrize(
    ("command", "purpose"),
    [
        (main, "Check the agent host integrations against contracts/packaging.md"),
        (build_main, "Build the agent host integrations: copy the portable skill into both plugins"),
    ],
    ids=["check", "build"],
)
def test_help_says_what_the_command_does_and_exits_0(
    command: Callable[[list[str]], int], purpose: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as stopped:
        command(["--help"])
    assert stopped.value.code == 0
    shown = capsys.readouterr().out
    assert shown.splitlines()[0].endswith("[-h] [ROOT]")
    assert purpose in shown


@pytest.mark.parametrize("command", [main, build_main], ids=["check", "build"])
def test_a_root_that_is_not_a_checkout_is_named_with_its_fix(
    command: Callable[[list[str]], int], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert command([str(tmp_path)]) == 2
    said = capsys.readouterr().err
    assert f"{tmp_path.resolve()} is not a firefly-baton checkout" in said
    assert "pass the repository's root" in said


def _sandbox(tmp_path: Path) -> dict[str, str]:
    """A fresh home with none of this machine's baton, Claude or Codex settings, and uv's cache for offline installs."""
    home = tmp_path / "home"
    home.mkdir()
    folders: list[str] = []
    for tool in ("uv", "git", "bash"):
        found = shutil.which(tool)
        assert found is not None, f"the sandbox needs {tool}"
        folders.append(str(Path(found).parent))
    cache = subprocess.run(["uv", "cache", "dir"], capture_output=True, text=True, check=True).stdout.strip()
    return {
        "PATH": os.pathsep.join([*dict.fromkeys(folders), "/usr/bin", "/bin"]),
        "HOME": str(home),
        "UV_CACHE_DIR": cache,
        "UV_PYTHON": sys.executable,
        "UV_TOOL_DIR": str(tmp_path / "uv-tools"),
        "UV_TOOL_BIN_DIR": str(tmp_path / "bin"),
        "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
        "GIT_CONFIG_NOSYSTEM": "1",
    }


_RECORDING = 'printf "%s %s\\n" "$(basename "$0")" "$*" >> "$CALLS"\n'
# curl writes the stand-in install.sh to --output and records the URL; install.sh records its settings; baton records.
_STAND_IN_CURL = (
    "#!/bin/sh\n"
    'out=""; while [ "$#" -gt 1 ]; do [ "$1" = --output ] && out="$2"; shift; done\n'
    'printf "curl %s\\n" "$1" >> "$CALLS"; cp "$STAND_INS/install.sh" "$out"\n'
)
_STAND_IN_INSTALL = (
    "#!/bin/sh\n"
    'printf "install.sh no-modify-path=%s root=%s bin=%s\\n" "${BATON_NO_MODIFY_PATH:-}" "${BATON_INSTALL_DIR:-}" '
    '"${BATON_BIN_DIR:-}" >> "$CALLS"\n'
)
SETUPS = {"codex": "integrations/codex-cloud/setup.sh", "claude-code": "integrations/claude-code-cloud/setup.sh"}


def _stand_ins(tmp_path: Path) -> tuple[dict[str, str], Path, str]:
    """A home, stand-ins for curl, the release's install.sh and baton, and the SHA-256 of that install.sh."""
    stand_ins = tmp_path / "stand-ins"
    stand_ins.mkdir()
    for name, text in (
        ("curl", _STAND_IN_CURL),
        ("install.sh", _STAND_IN_INSTALL),
        ("baton", "#!/bin/sh\n" + _RECORDING),
    ):
        (stand_ins / name).write_text(text, encoding="utf-8")
        (stand_ins / name).chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    calls = tmp_path / "calls.txt"
    environment = {
        "PATH": os.pathsep.join([str(stand_ins), "/usr/bin", "/bin", "/usr/sbin", "/sbin"]),
        "HOME": str(home),
        "CALLS": str(calls),
        "STAND_INS": str(stand_ins),
        "BATON_URL": "https://baton.example.org",
        "BATON_TOKEN": "btn_con_test",
    }
    digest = hashlib.sha256((stand_ins / "install.sh").read_bytes()).hexdigest()
    return environment, calls, digest


def _setup(tmp_path: Path, host: str, installer_sha256: str | None) -> Path:
    """The host's setup script as the release's zip carries it, stamped with ``installer_sha256``, or as committed."""
    text = (ROOT / SETUPS[host]).read_text(encoding="utf-8")
    if installer_sha256 is not None:
        text = stamp_setup(text, release_version(cli_version(ROOT)), installer_sha256, SETUPS[host])
    script = tmp_path / f"{host}-setup.sh"
    script.write_text(text, encoding="utf-8")
    return script


def _run(script: Path, environment: dict[str, str], cwd: Path, **settings: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(script)], cwd=cwd, env=environment | settings, capture_output=True, text=True, check=False
    )


def _calls(calls: Path) -> list[str]:
    return calls.read_text(encoding="utf-8").splitlines() if calls.is_file() else []


@pytest.mark.skipif(os.name == "nt", reason="the setup scripts and the stand-ins are POSIX scripts")
@pytest.mark.parametrize("host", sorted(SETUPS))
def test_cloud_setup_runs_install_sh_only_with_its_hash(tmp_path: Path, host: str) -> None:
    environment, calls, digest = _stand_ins(tmp_path)
    tag = f"v{release_version(cli_version(ROOT))}"
    script = _setup(tmp_path, host, digest)

    for _ in range(2):  # safe to run again
        done = _run(script, environment, tmp_path)
        assert done.returncode == 0, done.stderr

    recorded = _calls(calls)
    url = f"https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/{tag}/install.sh"
    assert recorded.count(f"curl {url}") == 2
    if host == "codex":
        assert recorded.count("install.sh no-modify-path=1 root= bin=") == 2
        assert "baton hooks install --git" in recorded
        # The task's cloud session, after the git hooks, each run (contracts/hooks.md "Cloud sessions").
        assert recorded.count("baton session start --host codex") == 2
        assert recorded.index("baton hooks install --git") < recorded.index("baton session start --host codex")
        line = f'export PATH="{tmp_path / "home" / ".local" / "bin"}:$PATH"'
        assert (tmp_path / "home" / ".bashrc").read_text(encoding="utf-8").splitlines().count(line) == 1
    else:  # run as root before Claude Code starts; the repository's .claude/settings.json carries the hooks
        assert recorded.count("install.sh no-modify-path=1 root=/opt/firefly-baton bin=/usr/local/bin") == 2
        assert not [call for call in recorded if call.startswith("baton ")]

    changed = _setup(tmp_path, host, "0" * 64)
    calls.unlink()
    refused = _run(changed, environment, tmp_path)

    assert refused.returncode == 1
    assert f"install.sh of {tag} has SHA-256 {digest}, not {'0' * 64}; nothing was installed" in refused.stderr
    assert _calls(calls) == [f"curl {url}"]  # downloaded, checked, never run


@pytest.mark.skipif(os.name == "nt", reason="the setup scripts and the stand-ins are POSIX scripts")
def test_codex_setup_without_its_variables_or_a_session_installs_and_says_why_the_task_is_uncoordinated(
    tmp_path: Path,
) -> None:
    """The CLI and the git hooks are installed either way; the task's cloud session needs ``BATON_URL`` and
    ``BATON_TOKEN``, and a start that fails leaves the task uncoordinated, never without an environment."""
    environment, calls, digest = _stand_ins(tmp_path)
    script = _setup(tmp_path, "codex", digest)

    unset = _run(script, {name: value for name, value in environment.items() if name != "BATON_TOKEN"}, tmp_path)

    assert unset.returncode == 0, unset.stderr
    assert "baton setup: BATON_URL or BATON_TOKEN is not set, so the task has no cloud session" in unset.stderr
    assert "baton hooks install --git" in _calls(calls)
    assert not [call for call in _calls(calls) if call.startswith("baton session")]

    refusing = Path(environment["STAND_INS"]) / "baton"
    refusing.write_text("#!/bin/sh\n" + _RECORDING + '[ "$1" = session ] && exit 5\nexit 0\n', encoding="utf-8")
    failed = _run(script, environment, tmp_path)

    assert failed.returncode == 0, failed.stderr
    assert "baton setup: baton session start --host codex failed (exit 5), so the task works uncoordinated" in (
        failed.stderr
    )


@pytest.mark.skipif(os.name == "nt", reason="the setup scripts and the stand-ins are POSIX scripts")
@pytest.mark.parametrize("host", sorted(SETUPS))
def test_cloud_setup_refuses_a_branch_or_an_unstamped_tag(tmp_path: Path, host: str) -> None:
    environment, calls, digest = _stand_ins(tmp_path)
    stamped = _setup(tmp_path, host, digest)

    committed = _run(ROOT / SETUPS[host], environment, tmp_path)
    branch = _run(stamped, environment, tmp_path, BATON_REF="main")
    other = _run(stamped, environment, tmp_path, BATON_REF="v26.11.0")

    assert committed.returncode == 1
    assert "this copy of setup.sh carries no SHA-256 of install.sh" in committed.stderr
    assert branch.returncode == 1
    assert "BATON_REF must be a release tag" in branch.stderr
    assert other.returncode == 1
    assert "BATON_REF v26.11.0 is not the release this script was built for" in other.stderr
    assert _calls(calls) == []  # nothing was downloaded

    pinned = _run(stamped, environment, tmp_path, BATON_REF="v26.11.0", BATON_INSTALL_SHA256=digest)

    assert pinned.returncode == 0, pinned.stderr
    url = "https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/v26.11.0/install.sh"
    assert f"curl {url}" in _calls(calls)


@pytest.mark.skipif(os.name == "nt", reason="the stand-in baton is a POSIX script")
@pytest.mark.parametrize(("fork", "flagged"), [("false", False), ("true", True), ("", True)])
def test_the_check_step_passes_fork_unless_the_event_says_the_change_is_this_repositorys(
    tmp_path: Path, fork: str, flagged: bool
) -> None:
    """Only the literal false means the head repository is this one: anything else, a deleted fork included, is a
    fork, and the workflow's outage rule always reaches the CLI."""
    action = yaml.safe_load((ROOT / "integrations/github-action/action.yml").read_text(encoding="utf-8"))
    check = action["runs"]["steps"][-1]
    runner_temp = tmp_path / "runner-temp"
    stand_in = runner_temp / "baton-cli" / "bin" / "baton"
    stand_in.parent.mkdir(parents=True)
    recorded = tmp_path / "arguments.txt"
    stand_in.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{recorded}"\n', encoding="utf-8")
    stand_in.chmod(0o755)
    environment = _sandbox(tmp_path) | {
        "RUNNER_TEMP": str(runner_temp),
        "BASE_SHA": "1a2b3c4",
        "HEAD_SHA": "5d6e7f8",
        "BASE_BRANCH": "main",
        "HEAD_BRANCH": "feat/$(touch pwned) pricing",
        "ON_UNREACHABLE": "fail",
        "FORK": fork,
    }

    done = subprocess.run(["bash", "-c", check["run"]], env=environment, capture_output=True, text=True)

    arguments = recorded.read_text(encoding="utf-8").splitlines()
    assert done.returncode == 0, done.stderr
    assert arguments[arguments.index("--head-branch") + 1] == "feat/$(touch pwned) pricing"  # one word, never run
    assert arguments[arguments.index("--on-unreachable") + 1] == "fail"
    assert ("--fork" in arguments) is flagged


def _locked_versions() -> dict[str, str]:
    """``name -> version`` of every package uv.lock pins for the CLI, whatever the platform."""
    exported = subprocess.run(
        ["uv", "export", "--frozen", "--package", "firefly-baton-cli", "--no-dev", "--no-hashes", "--no-annotate"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    pins = (line.split(";", 1)[0].strip() for line in exported.splitlines() if "==" in line)
    return dict(pin.split("==", 1) for pin in pins)


def test_the_action_installs_the_cli_of_its_own_commit_at_the_versions_its_lockfile_pins(tmp_path: Path) -> None:
    action = yaml.safe_load((ROOT / "integrations/github-action/action.yml").read_text(encoding="utf-8"))
    install = next(step for step in action["runs"]["steps"] if step["name"].startswith("Install"))
    runner_temp = tmp_path / "runner-temp"
    runner_temp.mkdir()
    environment = _sandbox(tmp_path) | {
        "ACTION_PATH": str(ROOT / "integrations/github-action"),
        "RUNNER_TEMP": str(runner_temp),
    }
    done = subprocess.run(["bash", "-c", install["run"]], env=environment, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    installed_python = runner_temp / "baton-cli" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    listed = subprocess.run(
        ["uv", "pip", "list", "--format", "json", "--python", str(installed_python)],
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    installed = {package["name"]: package["version"] for package in json.loads(listed.stdout)}
    locked = _locked_versions()
    assert installed["firefly-baton-cli"] == cli_version(ROOT)
    assert {name: installed[name] for name in installed if not name.startswith("firefly-baton-")} == {
        name: locked[name] for name in installed if not name.startswith("firefly-baton-")
    }
    assert "keyring" in installed  # the CLI's own dependencies came with it
    baton = runner_temp / "baton-cli" / ("Scripts/baton.exe" if os.name == "nt" else "bin/baton")
    assert baton.is_file()  # where the check step calls it


@pytest.mark.skipif(shutil.which("claude") is None, reason="needs Claude Code's own validator, claude plugin validate")
@pytest.mark.parametrize("folder", ["integrations/claude-code-plugin", "integrations/claude-code-marketplace"])
def test_claude_codes_own_validator_accepts_the_plugin_and_the_marketplace(folder: str) -> None:
    done = subprocess.run(
        ["claude", "plugin", "validate", "--strict", str(ROOT / folder)], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Validation passed" in done.stdout
