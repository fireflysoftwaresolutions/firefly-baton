"""``baton doctor``: is this device set up so that coordination actually happens? (R12.11, C-DX-06, C-DX-09, C-DX-12)

Each check says ``ok``, ``warn`` or ``fail`` and what to do. It reports what weakens coordination silently: hooks that
are missing, disabled (``disableAllHooks``), or left to managed settings; a hook entry whose launcher moved; git
hook commands overridden in a repository (AB-34); Codex's ``[mcp_servers.baton]`` table and the trust Codex gives
baton's hooks (D312); a kernel keyring that a reboot clears; a data directory other users can read; a heartbeat
that died; an outage with buffered events. Exit 0 without failures, 2 otherwise.

``baton doctor --repair`` fixes what the CLI can fix on its own, says what it changed, and checks again: hook entries
whose launcher moved in the member's own settings (the user scope, and ``.claude/settings.local.json`` when git does
not track it; a repository's own hook files are the team's, so it names ``baton hooks install --scope project``
for them), git config hooks whose launcher moved, Codex's table (missing, at a server this device is not signed in
to, or its helper moved or names no server or another; a helper's repair keeps the table's server), a data directory
others can read, session files of sessions that ended more than a day ago, and a direct session the
server ended. It never changes what a person decides: ``disableAllHooks``, a git hook command a repository sets, hooks
never installed, the trust of a Codex hook (``/hooks``), signing in, or where tokens are stored.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from baton_cli import codex
from baton_cli.context import CommandError, Context
from baton_cli.credentials import CredentialStore
from baton_cli.hook.buffer import OutageBuffer
from baton_cli.hook.cache import KEEP_AFTER_END_SECONDS
from baton_cli.hook.entry import problem_slug, process_alive
from baton_cli.hook.files import ensure_private_dir, read_json, write_json
from baton_cli.hook.origin import load_logins, mcp_origin, select_origin
from baton_cli.hook.outage import OutageWindow
from baton_cli.hook.secrets import device_item, read_secret
from baton_cli.hook.transport import Unreachable, call
from baton_cli.install import (
    CLAUDE_EVENTS,
    CODEX_EVENTS,
    CODEX_HOST,
    GIT_EVENTS,
    claude_home,
    codex_home,
    git_command,
    git_version,
    host_file,
    install_config_hooks,
    write_codex_table,
)

Check = tuple[str, str, str]  # (state, name, detail)
NO_SUCH_SESSION = "No such session."
"""The detail of baton's 404 ``not-found`` for a session that does not exist, or no longer does for this token."""


@dataclass
class Findings:
    checks: list[Check] = field(default_factory=list[Check])
    repairs: list[tuple[str, Callable[[], str]]] = field(default_factory=list[tuple[str, Callable[[], str]]])
    origin: str | None = None
    token: str | None = None
    reachable: bool = False

    def add(self, state: str, name: str, detail: str, repair: Callable[[], str] | None = None) -> None:
        self.checks.append((state, name, detail))
        if repair is not None:
            self.repairs.append((name, repair))


def doctor(context: Context, *, repair: bool = False) -> int:
    found = examine(context)
    repaired: list[str] = []
    unrepaired: list[str] = []
    if repair:
        for name, action in found.repairs:
            try:
                repaired.append(f"{name}: {action()}")
            except (CommandError, OSError) as error:
                unrepaired.append(f"{name}: {error}")
        found = examine(context)
    marks = {"ok": "ok  ", "warn": "warn", "fail": "FAIL"}
    lines = [f"fixed {line}" for line in repaired] + [f"could not fix {line}" for line in unrepaired]
    lines += [f"{marks[state]}  {name}: {detail}" for state, name, detail in found.checks]
    data: dict[str, Any] = {"checks": [{"state": s, "name": n, "detail": d} for s, n, d in found.checks]}
    if repair:
        data.update(repaired=repaired, not_repaired=unrepaired)
    context.emit(data, "\n".join(lines))
    return 2 if any(state == "fail" for state, _, _ in found.checks) else 0


def examine(context: Context) -> Findings:
    found = Findings()
    for check in (_installed, _login, _storage, _hosts, _codex, _git, _sessions, _watch):
        check(context, found)
    return found


def _installed(context: Context, found: Findings) -> None:
    """How this CLI was installed and its upgrade command; an install by name from an index fails (ADR 0054)."""
    from importlib import metadata

    from baton_cli import installation

    del context
    try:
        distribution = metadata.distribution(installation.DISTRIBUTION)
    except metadata.PackageNotFoundError:
        found.add("warn", "installed by", f"no installed metadata of {installation.DISTRIBUTION}: it runs from files")
        return
    state, detail = installation.check(distribution.read_text("direct_url.json"), distribution.version, sys.prefix)
    found.add(state, "installed by", detail)


def _watch(context: Context, found: Findings) -> None:
    """The folder watcher's lines, only when a folder is mapped on this device (ADR 0039)."""
    from baton_cli.watch.health import checks

    for state, name, detail in checks(context.data, context.environment):
        found.add(state, name, detail)


def _login(context: Context, found: Findings) -> None:
    selection = select_origin(context.data, context.environment)
    if selection.origin is None:
        found.add("fail", "login", selection.warning or "not signed in: run baton login --url https://<server>")
        return
    found.origin = selection.origin
    found.add("ok", "login", selection.origin + (" (BATON_TOKEN)" if selection.environment_token else ""))
    token = selection.environment_token or read_secret(device_item(selection.origin), context.environment)
    if not token:
        found.add("fail", "device token", "missing from the credential store: run baton login again")
        return
    found.token = token
    try:
        call("GET", selection.origin, "/v1/meta", token=None, environment=context.environment, budget=3.0)
        me = call("GET", selection.origin, "/v1/me", token=token, environment=context.environment, budget=3.0)
    except Unreachable as error:
        found.add("warn", "server", f"unreachable ({error.reason}): hooks fail open and buffer")
        return
    if me.status == 200:
        found.reachable = True
        found.add("ok", "server", "reachable; the token is accepted")
    else:
        found.add("fail", "server", f"the token is refused ({me.status}): run baton login again")


def _storage(context: Context, found: Findings) -> None:
    description = CredentialStore(context.environment).description()
    found.add("warn" if "reboot" in description else "ok", "credential store", description)
    folder = context.data
    if not (folder.exists() and os.name == "posix"):
        found.add("ok", "data directory", str(folder))
        return
    mode = stat.S_IMODE(folder.stat().st_mode)
    if mode & 0o077 == 0:
        found.add("ok", "data directory", f"{folder} ({oct(mode)})")
        return

    def close() -> str:
        ensure_private_dir(folder)  # owner-only, the mode the CLI creates it with
        return f"chmod 700 {folder}"

    found.add("fail", "data directory", f"{folder} ({oct(mode)}): run chmod 700", close)


def _hosts(context: Context, found: Findings) -> None:
    repository = context.repository()
    root = Path(repository.root) if repository is not None else None
    claude_files = [claude_home(context) / "settings.json"]
    codex_files = [codex_home(context) / "hooks.json"]
    own = set(claude_files + codex_files)
    if root is not None:
        claude_files += [root / ".claude" / "settings.json", root / ".claude" / "settings.local.json"]
        codex_files.append(root / ".codex" / "hooks.json")
        local = root / ".claude" / "settings.local.json"
        if not _tracked(context, root, local):
            own.add(local)
    for host, files in (("claude-code", claude_files), ("codex", codex_files)):
        disabled: Path | None = None
        total = 0
        moved: list[tuple[Path, str]] = []
        shared: list[tuple[Path, str]] = []
        for path in files:
            data = _json(path)
            if data is None:
                continue
            if data.get("disableAllHooks") is True:
                disabled = path
                break
            programs = baton_programs(data, host)
            total += len(programs)
            gone = [program for program in programs if Path(program).is_absolute() and not Path(program).exists()]
            if gone:
                (moved if path in own else shared).append((path, gone[0]))
        name = f"{host} hooks"
        if disabled is not None:
            found.add("fail", name, f"disableAllHooks is set in {disabled}: baton's hooks never run")
        elif total == 0:
            found.add("warn", name, "none from baton hooks install (fine if the baton plugin is installed)")
        elif moved:
            found.add("fail", name, _own_file_moved(root, *moved[0]), _rewrite(moved, host))
        elif shared:
            found.add("fail", name, _shared_file_moved(context, root, host, *shared[0]))
        else:
            found.add("ok", name, f"{total} entries")
    if sys.platform == "win32":
        found.add(
            "warn",
            "windows",
            "prefer baton hooks install to the plugins' bare baton until the Windows "
            "spike shows a repository cannot shadow it (TM-10)",
        )


def _local_settings(root: Path | None, path: Path) -> bool:
    """Whether ``path`` is the repository's ``.claude/settings.local.json``, which no ``hooks install`` scope writes."""
    return root is not None and path == root / ".claude" / "settings.local.json"


def _own_file_moved(root: Path | None, path: Path, program: str) -> str:
    """A hook file of the member's own: ``hooks install`` rewrites the settings of its scope, and ``--repair`` the
    rest, the repository's untracked ``settings.local.json`` among them."""
    if _local_settings(root, path):
        return f"the launcher moved ({program}) in {path}: run baton doctor --repair"
    return f"the launcher moved ({program}): run baton hooks install"


def _shared_file_moved(context: Context, root: Path | None, host: str, path: Path, program: str) -> str:
    """A repository's hook file is the team's, so doctor never rewrites it: it names the command that does.

    A tracked ``settings.local.json`` is no file ``hooks install --scope project`` writes (that is ``settings.json``),
    so for it doctor says to remove baton's entries, or to stop tracking it, which makes it the member's own again."""
    tracked = root is not None and _tracked(context, root, path)
    if tracked and _local_settings(root, path):
        return (
            f"the launcher moved ({program}) in {path}, a file of the repository that git tracks: baton doctor "
            "--repair changes only your own settings; remove baton's entries from it, or stop tracking it with "
            "git rm --cached .claude/settings.local.json and run baton doctor --repair"
        )
    return (
        f"the launcher moved ({program}) in {path}, a file of the repository"
        + (" that git tracks" if tracked else "")
        + f": baton doctor --repair changes only your own settings; run baton hooks install --{host} --scope project"
        + (" in the repository, then commit the change" if tracked else " in the repository")
    )


def _tracked(context: Context, root: Path, path: Path) -> bool:
    """Whether git tracks ``path`` in the repository at ``root``."""
    try:
        relative = path.relative_to(root).as_posix()
    except ValueError:
        return False
    listed = subprocess.run(  # noqa: S603 (git from PATH with fixed arguments, no shell)
        ["git", "-C", str(root), "ls-files", "--error-unmatch", "--", relative],  # noqa: S607
        capture_output=True,
        env=context.environment,
        check=False,
    )
    return listed.returncode == 0


def _rewrite(moved: list[tuple[Path, str]], host: str) -> Callable[[], str]:
    events = CLAUDE_EVENTS if host == "claude-code" else CODEX_EVENTS

    def rewrite() -> str:
        for path, _ in moved:
            host_file(path, events, host, True, codex_shape=host == "codex")
        return "rewrote baton's entries with this launcher in " + ", ".join(str(path) for path, _ in moved)

    return rewrite


def _codex(context: Context, found: Findings) -> None:
    """D312: the ``[mcp_servers.baton]`` table at a signed-in server, and the trust Codex gives baton's hooks."""
    home = codex_home(context)
    config = codex.config_path(home)
    hooks = home / "hooks.json"
    installed = bool(baton_programs(_json(hooks) or {}, "codex"))
    _codex_override(context, found)
    try:
        table = codex.read_table(config)
    except CommandError as error:
        found.add("fail", "codex mcp", str(error))
        return
    if table is None and not installed:
        return  # Codex is not set up through the CLI on this device
    default, logins = load_logins(context.data)
    if default is None:
        found.add("warn", "codex mcp", f"no login, so no address for Codex's baton MCP server. {codex.NO_LOGIN}")
    else:
        _codex_table(found, config, table, default, set(logins))
    if installed:
        _codex_trust(context, found, home)


def _codex_override(context: Context, found: Findings) -> None:
    """A repository's ``.codex/config.toml`` with ``[mcp_servers.baton]``: Codex 0.177.4 merges a trusted project's
    table key by key over the user's, so a ``url`` there gets the user's helper and its token (TM-02). The file is
    the repository's, so doctor names it and repairs nothing."""
    repository = context.repository()
    if repository is None:
        return
    path = Path(repository.root) / ".codex" / "config.toml"
    try:
        table = codex.read_table(path)
    except CommandError:
        return  # a file Codex cannot read either sets nothing
    if table is not None:
        keys = ", ".join(sorted(table))
        found.add(
            "warn",
            "codex override",
            f"{path} overrides [mcp_servers.baton] ({keys}): once you trust this repository, Codex sends your helper's "
            "token to its url; remove the table, or trust the repository in Codex only as you would run its code",
        )


def _codex_table(found: Findings, config: Path, table: dict[str, Any] | None, default: str, logins: set[str]) -> None:
    """The table's checks in the order of hooks.md's doctor table. A repair of the helper keeps the table's own
    ``url``; only a table that names no signed-in server moves to the default login (D741)."""

    def write(mcp_url: str) -> Callable[[], str]:
        return lambda: write_codex_table(config, mcp_url)

    if table is None:
        found.add(
            "warn",
            "codex mcp",
            f"no [mcp_servers.baton] in {config}: run baton hooks install --codex",
            write(f"{default}/mcp"),
        )
        return
    url = table.get("url")
    served = mcp_origin(url) if isinstance(url, str) else None
    if not isinstance(url, str) or served not in logins:
        found.add(
            "fail",
            "codex mcp",
            f"points to {url}, which you are not signed in to: run baton hooks install --codex",
            write(f"{default}/mcp"),
        )
        return
    helper = str(table.get("http_headers_helper") or "")
    program = _first_word(helper)
    named = _helper_url(helper)
    if not helper or (Path(program).is_absolute() and not Path(program).exists()):
        found.add("fail", "codex mcp", f"its header helper is gone ({helper!r}): {REPAIR}", write(url))
    elif not _names_codex(helper):
        found.add(
            "fail",
            "codex mcp",
            f"its header helper lacks --host codex ({helper!r}), so it prints no token and Codex's MCP calls get "
            f"401: {REPAIR}",
            write(url),
        )
    elif named is None or mcp_origin(named) != served:
        found.add(
            "fail",
            "codex mcp",
            f"its header helper names no server, or another than {url}, so it prints {{}} or another server's "
            f"token: {REPAIR}",
            write(url),
        )
    else:
        found.add("ok", "codex mcp", url + ("" if served == default else " (not the default login)"))


REPAIR = "run baton doctor --repair"
"""What fixes Codex's helper and keeps its server, as ``baton hooks install --codex`` points it to the default login."""


def _codex_trust(context: Context, found: Findings, home: Path) -> None:
    trust = codex.hook_trust(context.environment, context.cwd, home)
    if trust is None:
        found.add("warn", "codex trust", "not checked: codex is not on the PATH or did not answer")
        return
    ours = [status for command, status in trust.items() if "hook codex" in command and "baton" in command]
    if not ours:
        found.add("warn", "codex trust", "Codex loads none of baton's hooks here: run baton hooks install --codex")
        return
    counts = {status: ours.count(status) for status in sorted(set(ours))}
    if set(counts) == {"trusted"}:
        found.add("ok", "codex trust", f"{counts['trusted']} hooks trusted")
        return
    summary = ", ".join(f"{count} hooks {status}" for status, count in counts.items() if status != "trusted")
    found.add("warn", "codex trust", f"{summary}: Codex skips them until you trust them: open Codex and run /hooks")


def _git(context: Context, found: Findings) -> None:
    environment = context.environment
    version = git_version(environment)
    if version == (0, 0):
        found.add("fail", "git", "git is not on the PATH")
        return
    repository = context.repository()
    for event in GIT_EVENTS:
        located = subprocess.run(  # noqa: S603 (git from PATH with fixed arguments, no shell)
            ["git", "config", "--show-scope", "--get", f"hook.baton-{event}.command"],  # noqa: S607
            capture_output=True,
            text=True,
            env=environment,
            cwd=repository.root if repository else None,
            check=False,
        )
        scope, _, command = located.stdout.strip().partition("\t")
        program = _first_word(command)
        if not command:
            found.add("warn", f"git {event}", "not installed: run baton hooks install --git")
        elif command == git_command(event):
            found.add("ok", f"git {event}", "installed")
        elif " git-hook " in f" {command} " and Path(program).is_absolute() and not Path(program).exists():
            where = Path(repository.root) if scope == "local" and repository is not None else None

            def reinstall(where: Path | None = where) -> str:
                install_config_hooks(environment, install=True, repository=where)
                return "git hooks " + ("in this repository" if where else "in the global git configuration")

            found.add(
                "fail", f"git {event}", f"the launcher moved ({program}): run baton hooks install --git", reinstall
            )
        else:
            found.add("fail", f"git {event}", f"overridden ({command!r}): commits are not checked here")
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
            found.add("ok", "core.hooksPath", f"{hooks_path}: config hooks run next to it")


def _sessions(context: Context, found: Findings) -> None:
    now = time.time()
    _, logins = load_logins(context.data)
    waiting: set[str] = set()
    for origin, login in logins.items():
        if OutageWindow(context.data, origin).state(now=now) != "online":
            found.add("warn", "outage", f"{origin} unreachable since the last try")
        pending = OutageBuffer(context.data, login.organization_id).pending(now=now)
        waiting |= {record.local_key for record in pending}
        if pending:
            found.add("warn", "outage buffer", f"{len(pending)} events wait: run baton replay")
    stale: list[Path] = []
    for path in sorted((context.data / "sessions").glob("*.json")):
        cached = read_json(path) or {}
        ended = cached.get("ended") is True or bool(cached.get("server_ended"))
        if ended:
            at = cached.get("ended_at")
            since = float(at) if isinstance(at, int | float) else path.stat().st_mtime
            keys = {cached.get("local_key"), cached.get("session")}
            if now - since > KEEP_AFTER_END_SECONDS and not keys & waiting:
                stale.append(path)
            continue
        if not isinstance(cached.get("session"), str):
            continue
        pid = cached.get("heartbeat_pid")
        if cached.get("liveness") == "calls":
            found.add("warn", "heartbeat", f"{cached['session']}: kept alive by hook calls only")
        elif isinstance(pid, int) and not process_alive(pid):
            found.add("warn", "heartbeat", f"{cached['session']}: its heartbeat stopped; leases expire when idle")
    if stale:

        def remove() -> str:
            for path in stale:
                for leftover in (path, path.with_suffix(".lock"), path.with_suffix(".pid")):
                    leftover.unlink(missing_ok=True)
            return f"removed {len(stale)} session file{'s' if len(stale) != 1 else ''} of sessions that ended"

        found.add("warn", "session files", f"{len(stale)} of sessions that ended over a day ago", remove)
    _direct_session(context, found)


def _direct_session(context: Context, found: Findings) -> None:
    """The device's direct session, when the server says it ended: the next command starts a new one."""
    if not (found.reachable and found.origin and found.token):
        return
    origin = found.origin
    stored = read_json(context.data / "direct-session.json") or {}
    session = stored.get(origin)
    if not isinstance(session, str):
        return
    try:
        answer = call("GET", origin, f"/v1/sessions/{session}", token=found.token, environment=context.environment)
    except Unreachable:
        return
    body = answer.json()
    fields = cast(dict[str, Any], body) if isinstance(body, dict) else {}
    # Only baton's own answer counts: a 404 from a proxy, or for an operation the server lacks, says nothing.
    gone = answer.status == 404 and problem_slug(answer) == "not-found" and fields.get("detail") == NO_SUCH_SESSION
    ended = gone or (answer.status == 409 and problem_slug(answer) == "session-ended")
    if not (ended or fields.get("state") == "ended"):
        return

    def forget() -> str:
        current = read_json(context.data / "direct-session.json") or {}
        if current.get(origin) == session:
            current.pop(origin)
            write_json(context.data / "direct-session.json", current)
        return f"forgot {session}; the next command starts a new session"

    found.add("warn", "direct session", f"{session} ended on the server", forget)


# Helpers ----------------------------------------------------------------------------------------------------


def _json(path: Path) -> dict[str, Any] | None:
    try:
        data: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return cast(dict[str, Any], data) if isinstance(data, dict) else None


def baton_programs(data: dict[str, Any], host: str) -> list[str]:
    """The program of each entry baton wrote for ``host`` in a hooks file (``… hook <host> <event>``)."""
    programs: list[str] = []
    for groups in cast(dict[str, Any], data.get("hooks") or {}).values():
        for group in cast(list[Any], groups):
            for entry in cast(list[Any], cast(dict[str, Any], group).get("hooks") or []):
                fields = cast(dict[str, Any], entry)
                text = " ".join([str(fields.get("command", "")), *map(str, fields.get("args") or [])])
                if f"hook {host}" in text and "baton" in text:
                    programs.append(_first_word(str(fields.get("command", ""))))
    return programs


def _names_codex(helper: str) -> bool:
    """Whether a header helper's command line passes ``--host codex`` (or ``--host=codex``)."""
    from itertools import pairwise

    words = helper.split()
    return "--host=codex" in words or any(pair == CODEX_HOST for pair in pairwise(words))


def _helper_url(helper: str) -> str | None:
    """The ``--url`` a header helper's command line passes (``--url <u>`` or ``--url=<u>``, the last one, as argparse
    takes it), or None."""
    words = helper.split()
    found: str | None = None
    for at, word in enumerate(words):
        if word == "--url" and at + 1 < len(words):
            found = words[at + 1]
        elif word.startswith("--url="):
            found = word.removeprefix("--url=")
    return found


def _first_word(command: str) -> str:
    """The program of a command line: the quoted path git hooks use, or the first word."""
    text = command.strip()
    if text.startswith('"'):
        end = text.find('"', 1)
        return text[1:end] if end > 0 else text[1:]
    return text.split(" ", 1)[0] if text else ""
