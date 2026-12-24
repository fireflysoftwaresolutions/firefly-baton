"""``baton hooks install|uninstall``: Claude Code, Codex and git hooks without the plugins (UC-29, R13.9).

Every entry runs the **absolute path of this installation's launcher**, so a ``baton.cmd`` or ``baton.exe`` in a
repository can never run instead (TM-10, C-DX-01, hooks.md "Hook commands and the launcher path"). Installing is
idempotent: baton replaces only its own entries, keeps everything else in the file, and says "already installed"
when nothing changed. Git hooks run next to husky, the pre-commit framework or ``core.hooksPath`` hooks: config
hooks with git 2.54 or later, otherwise an LF ``sh`` shim that runs the existing hook first.

| Host | User scope | Project scope |
| --- | --- | --- |
| Claude Code | ``$CLAUDE_CONFIG_DIR/settings.json`` (``~/.claude``) | ``.claude/settings.json`` |
| Codex | ``$CODEX_HOME/hooks.json`` (``~/.codex``) | ``.codex/hooks.json`` (trusted projects only) |
| git | global configuration (once per device) | ``--repo``: this repository |
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

from baton_cli.context import INVALID, CommandError, Context
from baton_cli.hook.files import replace_member_file

CLAUDE_EVENTS: list[tuple[str, str, str | None, int]] = [
    ("SessionStart", "session-start", None, 10),
    ("UserPromptSubmit", "prompt", None, 5),
    ("PreToolUse", "pre-tool", "Edit|Write|MultiEdit|NotebookEdit", 5),
    ("PostToolUse", "post-tool", "Edit|Write|MultiEdit|NotebookEdit", 5),
    ("Stop", "stop", None, 5),
    ("SessionEnd", "session-end", None, 3),
    ("SubagentStart", "subagent-start", None, 5),
    ("SubagentStop", "subagent-stop", None, 5),
]
CODEX_EVENTS: list[tuple[str, str, str | None, int]] = [
    ("SessionStart", "session-start", None, 5),
    ("UserPromptSubmit", "prompt", None, 5),
    ("PreToolUse", "pre-tool", "^apply_patch$", 5),
    ("PostToolUse", "post-tool", "^apply_patch$", 5),
    ("Stop", "stop", None, 5),
    ("SessionEnd", "session-end", None, 1),
    ("SubagentStart", "subagent-start", None, 5),
    ("SubagentStop", "subagent-stop", None, 5),
]
GIT_EVENTS = ("pre-commit", "pre-push", "post-commit")
CONFIG_HOOKS_GIT = (2, 54)
SHIM_MARKER = "# baton git hook: installed by baton hooks install"
_SHELL_SAFE = re.compile(r"^[A-Za-z0-9_./:\\~+-]+$")


def launcher() -> list[str]:
    """The absolute command that runs this installation's ``baton``: its launcher, or its Python with ``-m``."""
    script = Path(sys.executable).parent / ("baton.exe" if os.name == "nt" else "baton")
    if script.is_file():
        return [str(_stable(script.resolve()))]
    return [str(_stable(Path(sys.executable).resolve())), "-m", "baton_cli"]


def _stable(path: Path) -> Path:
    """A file of an installation that an upgrade replaces, through the link the upgrade moves to the new version: a
    Homebrew keg's ``<prefix>/Cellar/<formula>/<version>/…`` through ``<prefix>/opt/<formula>``, and the install
    script's ``<root>/cli/<version>/…`` through ``<root>/cli/current`` (packaging.md, "The install scripts"); any other
    path as it is. A link is used only while it leads to this very file, so a hook never names another installation."""
    for linked in (_through_opt(path.parts), _through_current(path.parts)):
        if linked is not None and linked.is_file() and linked.resolve() == path:
            return linked
    return path


def _through_opt(parts: tuple[str, ...]) -> Path | None:
    if "Cellar" not in parts:
        return None
    cellar = len(parts) - 1 - parts[::-1].index("Cellar")
    if len(parts) <= cellar + 3:
        return None
    return Path(*parts[:cellar], "opt", parts[cellar + 1], *parts[cellar + 3 :])


def _through_current(parts: tuple[str, ...]) -> Path | None:
    if "cli" not in parts:
        return None
    cli = len(parts) - 1 - parts[::-1].index("cli")
    if len(parts) <= cli + 2 or parts[cli + 1] == "current":
        return None
    return Path(*parts[: cli + 1], "current", *parts[cli + 2 :])


def hooks(context: Context, *, install: bool, claude_code: bool, codex: bool, git: bool, scope: str, repo: bool) -> int:
    if not (claude_code or codex or git):
        claude_code = codex = git = True
    results: dict[str, str] = {}
    root = _root(context) if scope == "project" or repo else None
    if claude_code:
        target = (root / ".claude" / "settings.json") if root else claude_home(context) / "settings.json"
        results["claude-code"] = host_file(target, CLAUDE_EVENTS, "claude-code", install, codex_shape=False)
    if codex:
        target = (root / ".codex" / "hooks.json") if root else codex_home(context) / "hooks.json"
        results["codex"] = host_file(target, CODEX_EVENTS, "codex", install, codex_shape=True)
        if root is None:  # the MCP table is user scope only (D312)
            results["codex-mcp"] = _codex_mcp(context, install=install)
    if git:
        results["git"] = _git_hooks(context, install=install, repository=root if repo else None)
    lines = [f"{name:<12} {state}" for name, state in results.items()]
    if install and codex and results.get("codex", "").startswith("installed"):
        lines.append("Codex runs a new or changed hook only after you trust it: open Codex and run /hooks.")
    context.emit(results, "\n".join(lines))
    return 0


def mcp_helper(mcp_url: str) -> str:
    """The header helper Codex runs as shell text (``sh -c``, ``cmd /C``): the absolute launcher and ``mcp-headers
    --host codex --url <mcp_url>``, since Codex passes the helper no variable but PATH that would name the host or
    the server it calls (hooks.md, D728, D741)."""
    return _shell_command(launcher(), ["mcp-headers", *CODEX_HOST, "--url", mcp_url])


CODEX_HOST = ("--host", "codex")
"""The helper's argument that names Codex as the host, so the helper starts a ``codex`` session (packaging.md)."""


def write_codex_table(path: Path, mcp_url: str) -> str:
    """Write ``[mcp_servers.baton]`` for ``mcp_url``: the same string is the table's ``url`` and the helper's
    ``--url``, so the helper serves the server Codex calls. A URL a shell would change gets no table (D741)."""
    from baton_cli import codex

    if not _SHELL_SAFE.match(mcp_url):
        return f"skipped: {codex.SHELL_CHANGES.format(url=mcp_url)}"
    return codex.write_table(path, codex.wanted_table(mcp_url, mcp_helper(mcp_url))).line()


def _codex_mcp(context: Context, *, install: bool) -> str:
    """The ``[mcp_servers.baton]`` table at the login origin, never ``BATON_URL`` (D312)."""
    from baton_cli import codex
    from baton_cli.hook.origin import load_logins

    path = codex.config_path(codex_home(context))
    if not install:
        return codex.remove_table(path).line()
    origin, _ = load_logins(context.data)
    if origin is None:
        return f"skipped: no login. {codex.NO_LOGIN}"
    return write_codex_table(path, f"{origin}/mcp")


# Host hook files ---------------------------------------------------------------------------------------------


def host_file(
    target: Path, events: list[tuple[str, str, str | None, int]], host: str, install: bool, *, codex_shape: bool
) -> str:
    settings = _read(target)
    table = cast(dict[str, Any], settings.setdefault("hooks", {}))
    before = json.dumps(table, sort_keys=True)
    for event, _, _, _ in events:
        groups = [_without_baton(group, host) for group in cast(list[Any], table.get(event, []))]
        table[event] = [group for group in groups if group.get("hooks")]
        if not table[event]:
            del table[event]
    if install:
        command = launcher()
        for event, word, matcher, timeout in events:
            entry: dict[str, Any] = {"type": "command", "timeout": timeout}
            if codex_shape:
                text = _shell_command(command, ["hook", host, word])
                entry.update(command=text, commandWindows=text)
            else:
                entry.update(command=command[0], args=[*command[1:], "hook", host, word], onFailure="continue")
            group: dict[str, Any] = {"hooks": [entry]}
            if matcher:
                group = {"matcher": matcher, **group}
            table.setdefault(event, []).append(group)
    if not table:
        settings.pop("hooks", None)
    if json.dumps(table, sort_keys=True) == before:
        return f"already installed in {target}" if install else f"not installed in {target}"
    _write(target, settings)
    return f"installed in {target}" if install else f"removed from {target}"


def _without_baton(group: Any, host: str) -> dict[str, Any]:
    if not isinstance(group, dict):
        return {}
    entries = [
        entry for entry in cast(list[Any], cast(dict[str, Any], group).get("hooks", [])) if not _is_baton(entry, host)
    ]
    return {**cast(dict[str, Any], group), "hooks": entries}


def _is_baton(entry: Any, host: str) -> bool:
    """An entry baton wrote: its command or arguments run ``baton … hook <host> …``."""
    if not isinstance(entry, dict):
        return False
    fields = cast(dict[str, Any], entry)
    words = [str(fields.get("command", ""))] + [str(word) for word in cast(list[Any], fields.get("args") or [])]
    text = " ".join(words)
    return f"hook {host}" in text and ("baton" in text)


def _shell_command(command: list[str], words: list[str]) -> str:
    """One string that sh, cmd and PowerShell parse alike: no quotes, ``$`` or ``%`` (hooks.md, Codex)."""
    program = command[0]
    if not _SHELL_SAFE.match(program) and sys.platform == "win32":
        program = _short_path(program) or program
    if not _SHELL_SAFE.match(program) or (len(command) > 1 and not all(_SHELL_SAFE.match(part) for part in command)):
        return " ".join(["baton", *words])
    return " ".join([program, *command[1:], *words])


def _short_path(path: str) -> str | None:
    """The 8.3 short form of a Windows path with spaces, when the volume keeps short names."""
    if sys.platform != "win32":
        return None
    import ctypes

    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetShortPathNameW(path, buffer, len(buffer))  # type: ignore[attr-defined]
    return buffer.value if 0 < length < len(buffer) else None


def _read(target: Path) -> dict[str, Any]:
    try:
        data: object = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError as error:
        raise CommandError(
            f"{target} is not valid JSON ({error}); fix it, then run baton hooks install again"
        ) from error
    if not isinstance(data, dict):
        raise CommandError(f"{target} does not hold a JSON object; fix it, then run baton hooks install again")
    return cast(dict[str, Any], data)


def _write(target: Path, settings: dict[str, Any]) -> None:
    replace_member_file(target, json.dumps(settings, indent=2, ensure_ascii=False) + "\n")


def claude_home(context: Context) -> Path:
    configured = context.environment.get("CLAUDE_CONFIG_DIR")
    return Path(configured) if configured else _home(context) / ".claude"


def codex_home(context: Context) -> Path:
    configured = context.environment.get("CODEX_HOME")
    return Path(configured) if configured else _home(context) / ".codex"


def _home(context: Context) -> Path:
    home = context.environment.get("USERPROFILE" if os.name == "nt" else "HOME")
    return Path(home) if home else Path.home()


def _root(context: Context) -> Path:
    repository = context.repository()
    if repository is None:
        raise CommandError("project scope and --repo need a git repository: run this inside one", INVALID)
    return Path(repository.root)


# Git hooks ---------------------------------------------------------------------------------------------------


def git_version(environment: dict[str, str]) -> tuple[int, int]:
    found = subprocess.run(["git", "--version"], capture_output=True, text=True, env=environment, check=False)  # noqa: S607
    match = re.search(r"(\d+)\.(\d+)", found.stdout)
    return (int(match.group(1)), int(match.group(2))) if match else (0, 0)


def git_command(event: str) -> str:
    """The git hook command, the launcher quoted for git's shell when it holds a space."""
    parts = launcher()
    quoted = [f'"{part}"' if not _SHELL_SAFE.match(part) else part for part in parts]
    return " ".join([*quoted, "git-hook", event])


def _git_hooks(context: Context, *, install: bool, repository: Path | None) -> str:
    environment = context.environment
    if git_version(environment) >= CONFIG_HOOKS_GIT:
        return install_config_hooks(environment, install=install, repository=repository)
    if repository is None:
        raise CommandError("git older than 2.54 has no config hooks: install per repository with --repo", INVALID)
    return _shim_hooks(repository, install=install)


def _git(environment: dict[str, str], repository: Path | None, *arguments: str) -> subprocess.CompletedProcess[str]:
    where = ["-C", str(repository)] if repository else []
    command = ["git", *where, *arguments]
    return subprocess.run(command, capture_output=True, text=True, env=environment, check=False)  # noqa: S603


def install_config_hooks(environment: dict[str, str], *, install: bool, repository: Path | None) -> str:
    scope = "--local" if repository else "--global"
    changed = False
    for event in GIT_EVENTS:
        name = f"hook.baton-{event}"
        current = _git(environment, repository, "config", scope, "--get", f"{name}.command").stdout.strip()
        if install:
            wanted = git_command(event)
            if current != wanted:
                _git(environment, repository, "config", scope, f"{name}.command", wanted)
                _git(environment, repository, "config", scope, f"{name}.event", event)
                changed = True
        elif current:
            _git(environment, repository, "config", scope, "--remove-section", name)
            changed = True
    where = "this repository" if repository else "the global git configuration"
    if install:
        return f"installed in {where}" if changed else f"already installed in {where}"
    return f"removed from {where}" if changed else f"not installed in {where}"


def _hooks_dir(repository: Path) -> Path:
    command = ["git", "-C", str(repository), "rev-parse", "--git-path", "hooks"]
    found = subprocess.run(command, capture_output=True, text=True, check=True)  # noqa: S603
    path = Path(found.stdout.strip())
    return path if path.is_absolute() else repository / path


def _shim(event: str) -> bytes:
    launch = git_command(event)
    if event == "pre-push":
        body = (
            "input=$(cat)\n"
            'if [ -x "$0.pre-baton" ]; then printf \'%s\\n\' "$input" | "$0.pre-baton" "$@" || exit $?; fi\n'
            f'printf \'%s\\n\' "$input" | exec {launch} "$@"\n'
        )
    else:
        body = f'if [ -x "$0.pre-baton" ]; then "$0.pre-baton" "$@" || exit $?; fi\nexec {launch} "$@"\n'
    return f"#!/bin/sh\n{SHIM_MARKER}\n{body}".encode()


def _shim_hooks(repository: Path, *, install: bool) -> str:
    folder = _hooks_dir(repository)
    changed = False
    for event in GIT_EVENTS:
        hook = folder / event
        chained = folder / f"{event}.pre-baton"
        ours = hook.is_file() and SHIM_MARKER.encode() in hook.read_bytes()
        if install:
            wanted = _shim(event)
            if ours and hook.read_bytes() == wanted:
                continue
            folder.mkdir(parents=True, exist_ok=True)
            if hook.exists() and not ours:
                os.replace(hook, chained)  # never overwritten: it runs first, from the shim
            hook.write_bytes(wanted)
            hook.chmod(0o755)
            changed = True
        elif ours:
            hook.unlink()
            if chained.exists():
                os.replace(chained, hook)
            changed = True
    if install:
        return "installed as shims in .git/hooks" if changed else "already installed as shims in .git/hooks"
    return "removed from .git/hooks" if changed else "not installed in .git/hooks"
