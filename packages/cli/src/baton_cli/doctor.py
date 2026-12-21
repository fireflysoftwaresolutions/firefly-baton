"""``baton doctor``: is this device set up so that coordination actually happens? (R12.11, C-DX-06, C-DX-09, C-DX-12)

Each check says ``ok``, ``warn`` or ``fail`` and what to do. It reports what weakens coordination silently: hooks that
are missing, disabled (``disableAllHooks``), or left to managed settings; a hook entry whose launcher moved; git
hook commands overridden in a repository (AB-34); a kernel keyring that a reboot clears; a data directory other
users can read; a heartbeat that died; an outage with buffered events. Exit 0 without failures, 2 otherwise.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, cast

from baton_cli.context import Context
from baton_cli.credentials import CredentialStore
from baton_cli.hook.buffer import OutageBuffer
from baton_cli.hook.entry import process_alive
from baton_cli.hook.files import read_json
from baton_cli.hook.origin import load_logins, select_origin
from baton_cli.hook.outage import OutageWindow
from baton_cli.hook.secrets import device_item, read_secret
from baton_cli.hook.transport import Unreachable, call
from baton_cli.install import GIT_EVENTS, claude_home, codex_home, git_command, git_version

Check = tuple[str, str, str]  # (state, name, detail)


def doctor(context: Context) -> int:
    checks = [*_login(context), *_storage(context), *_hosts(context), *_git(context), *_sessions(context)]
    marks = {"ok": "ok  ", "warn": "warn", "fail": "FAIL"}
    context.emit(
        {"checks": [{"state": state, "name": name, "detail": detail} for state, name, detail in checks]},
        "\n".join(f"{marks[state]}  {name}: {detail}" for state, name, detail in checks),
    )
    return 2 if any(state == "fail" for state, _, _ in checks) else 0


def _login(context: Context) -> list[Check]:
    selection = select_origin(context.data, context.environment)
    if selection.origin is None:
        return [("fail", "login", selection.warning or "not signed in: run baton login --url https://<server>")]
    checks: list[Check] = [
        ("ok", "login", selection.origin + (" (BATON_TOKEN)" if selection.environment_token else ""))
    ]
    token = selection.environment_token or read_secret(device_item(selection.origin), context.environment)
    if not token:
        checks.append(("fail", "device token", "missing from the credential store: run baton login again"))
        return checks
    try:
        call("GET", selection.origin, "/v1/meta", token=None, environment=context.environment, budget=3.0)
        me = call("GET", selection.origin, "/v1/me", token=token, environment=context.environment, budget=3.0)
    except Unreachable as error:
        checks.append(("warn", "server", f"unreachable ({error.reason}): hooks fail open and buffer"))
        return checks
    if me.status == 200:
        checks.append(("ok", "server", "reachable; the token is accepted"))
    else:
        checks.append(("fail", "server", f"the token is refused ({me.status}): run baton login again"))
    return checks


def _storage(context: Context) -> list[Check]:
    description = CredentialStore(context.environment).description()
    checks: list[Check] = [("warn" if "reboot" in description else "ok", "credential store", description)]
    folder = context.data
    if folder.exists() and os.name == "posix":
        mode = stat.S_IMODE(folder.stat().st_mode)
        state = "ok" if mode & 0o077 == 0 else "fail"
        checks.append(
            (state, "data directory", f"{folder} ({oct(mode)})" + ("" if state == "ok" else ": run chmod 700"))
        )
    else:
        checks.append(("ok", "data directory", str(folder)))
    return checks


def _hosts(context: Context) -> list[Check]:
    checks: list[Check] = []
    repository = context.repository()
    claude_files = [claude_home(context) / "settings.json"]
    codex_files = [codex_home(context) / "hooks.json"]
    if repository is not None:
        root = Path(repository.root)
        claude_files += [root / ".claude" / "settings.json", root / ".claude" / "settings.local.json"]
        codex_files.append(root / ".codex" / "hooks.json")
    for host, files in (("claude-code", claude_files), ("codex", codex_files)):
        entries, disabled = _entries(files, host)
        if disabled:
            checks.append(("fail", f"{host} hooks", f"disableAllHooks is set in {disabled}: baton's hooks never run"))
        elif not entries:
            checks.append(
                ("warn", f"{host} hooks", "none from baton hooks install (fine if the baton plugin is installed)")
            )
        else:
            missing = [program for program in entries if not Path(program).is_absolute() or not Path(program).exists()]
            if missing and any(Path(program).is_absolute() for program in missing):
                checks.append(("fail", f"{host} hooks", f"the launcher moved ({missing[0]}): run baton hooks install"))
            else:
                checks.append(("ok", f"{host} hooks", f"{len(entries)} entries"))
    if sys.platform == "win32":
        checks.append(
            (
                "warn",
                "windows",
                "prefer baton hooks install to the plugins' bare baton until the Windows "
                "spike shows a repository cannot shadow it (TM-10)",
            )
        )
    checks.append(("ok", "codex trust", "Codex skips a new or changed hook until you trust it with /hooks"))
    return checks


def _entries(files: list[Path], host: str) -> tuple[list[str], str | None]:
    programs: list[str] = []
    for path in files:
        try:
            data = cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
        if data.get("disableAllHooks") is True:
            return [], str(path)
        for groups in cast(dict[str, Any], data.get("hooks") or {}).values():
            for group in cast(list[Any], groups):
                for entry in cast(list[Any], cast(dict[str, Any], group).get("hooks") or []):
                    fields = cast(dict[str, Any], entry)
                    text = " ".join([str(fields.get("command", "")), *map(str, fields.get("args") or [])])
                    if f"hook {host}" in text and "baton" in text:
                        programs.append(str(fields.get("command", "")).split(" ")[0])
    return programs, None


def _git(context: Context) -> list[Check]:
    environment = context.environment
    version = git_version(environment)
    if version == (0, 0):
        return [("fail", "git", "git is not on the PATH")]
    checks: list[Check] = []
    repository = context.repository()
    for event in GIT_EVENTS:
        found = subprocess.run(  # noqa: S603 (git from PATH with fixed arguments, no shell)
            ["git", "config", "--get", f"hook.baton-{event}.command"],  # noqa: S607
            capture_output=True,
            text=True,
            env=environment,
            cwd=repository.root if repository else None,
            check=False,
        )
        command = found.stdout.strip()
        if not command:
            checks.append(("warn", f"git {event}", "not installed: run baton hooks install --git"))
        elif command != git_command(event):
            checks.append(("fail", f"git {event}", f"overridden ({command!r}): commits are not checked here"))
        else:
            checks.append(("ok", f"git {event}", "installed"))
    if repository is not None:
        hooks_path = subprocess.run(
            ["git", "config", "--get", "core.hooksPath"],  # noqa: S607
            capture_output=True,
            text=True,
            env=environment,
            cwd=repository.root,
            check=False,
        ).stdout.strip()
        if hooks_path:
            checks.append(("ok", "core.hooksPath", f"{hooks_path}: config hooks run next to it"))
    return checks


def _sessions(context: Context) -> list[Check]:
    checks: list[Check] = []
    now = time.time()
    for path in sorted((context.data / "sessions").glob("*.json")):
        cached = read_json(path) or {}
        if cached.get("ended") or not isinstance(cached.get("session"), str):
            continue
        pid = cached.get("heartbeat_pid")
        if cached.get("liveness") == "calls":
            checks.append(("warn", "heartbeat", f"{cached['session']}: kept alive by hook calls only"))
        elif isinstance(pid, int) and not process_alive(pid):
            checks.append(("warn", "heartbeat", f"{cached['session']}: its heartbeat stopped; leases expire when idle"))
    _, logins = load_logins(context.data)
    for origin, login in logins.items():
        if OutageWindow(context.data, origin).state(now=now) != "online":
            checks.append(("warn", "outage", f"{origin} unreachable since the last try"))
        pending = OutageBuffer(context.data, login.organization_id).pending(now=now)
        if pending:
            checks.append(("warn", "outage buffer", f"{len(pending)} events wait: run baton replay"))
    return checks
