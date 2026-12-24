"""Codex's MCP server and hook trust, as ``baton hooks install --codex`` and ``baton doctor`` see them (D312).

The CLI owns one table of ``$CODEX_HOME/config.toml``, ``[mcp_servers.baton]``, with the login origin's ``/mcp`` and
the header helper, which names that same URL (contracts/hooks.md, "Codex: hooks and the MCP server from the CLI"). It
changes that table line by line and nothing else, then reads the file back with ``tomllib``: the result must be the
member's document with only that table changed, or nothing is written. A server defined another way (an inline
table, dotted keys) is the member's to move into one table.

Codex keeps a hook's trust by hashes it computes itself (``hooks.state`` in ``config.toml``), so the trust check
asks Codex: ``codex app-server`` answers ``hooks/list`` with each entry's ``trustStatus``.
"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from baton_cli.context import INVALID, CommandError
from baton_cli.hook.files import replace_member_file

TABLE = ("mcp_servers", "baton")
NO_LOGIN = "Run baton login, then baton hooks install --codex again."
SHELL_CHANGES = (
    "Codex runs the header helper through a shell, which would change {url}: sign in with the server's DNS name, "
    "then run baton hooks install --codex again."
)
"""Why an address outside ``_SHELL_SAFE`` (an IPv6 literal, a host outside ASCII) gets no table."""
TRUST_SECONDS = 15.0
_HEADER = re.compile(r"^[ \t]*\[(?P<array>\[)?(?P<key>.*?)\](?(array)\])[ \t]*(?:#.*)?$")
_BARE = re.compile(r"[A-Za-z0-9_-]+")


@dataclass(frozen=True, slots=True)
class TableChange:
    """What an install or uninstall did to the table: ``state`` for the report, ``replaced`` its old keys."""

    state: str
    replaced: tuple[str, ...] = field(default_factory=tuple)

    def line(self) -> str:
        return self.state + (f"; replaced {', '.join(self.replaced)}" if self.replaced else "")


def config_path(codex_home: Path) -> Path:
    return codex_home / "config.toml"


def wanted_table(mcp_url: str, helper: str) -> dict[str, str]:
    return {"url": mcp_url, "http_headers_helper": helper}


def read_table(path: Path) -> dict[str, Any] | None:
    """The ``[mcp_servers.baton]`` table, or None when the file or the table is missing."""
    servers = _load(path, _read(path)).get("mcp_servers")
    table = cast(dict[str, Any], servers).get("baton") if isinstance(servers, dict) else None
    return cast(dict[str, Any], table) if isinstance(table, dict) else None


def write_table(path: Path, table: Mapping[str, str]) -> TableChange:
    """Put ``table`` as ``[mcp_servers.baton]``, keeping every other line of ``path`` as it is."""
    text = _read(path)
    before = _load(path, text)
    old = _baton(before)
    if old == dict(table):
        return TableChange(f"already installed in {path}")
    newline = "\r\n" if "\r\n" in text else "\n"
    lines, at = _without_table(text)
    block = [
        f"[{'.'.join(TABLE)}]{newline}",
        *(f"{key} = {_toml_string(value)}{newline}" for key, value in table.items()),
    ]
    if at is None:
        if lines and not lines[-1].endswith(("\n", "\r")):
            lines[-1] += newline
        if lines and lines[-1].strip():
            lines.append(newline)
        lines.extend(block)
    else:
        lines[at:at] = [*block, newline] if at < len(lines) else block
    expected = copy.deepcopy(before)
    cast(dict[str, Any], expected.setdefault("mcp_servers", {}))["baton"] = dict(table)
    _replace(path, "".join(lines), expected)
    replaced = tuple(sorted(key for key, value in (old or {}).items() if table.get(key) != value))
    return TableChange(f"installed in {path}", replaced if old is not None else ())


def remove_table(path: Path) -> TableChange:
    """Remove ``[mcp_servers.baton]`` (and its sub-tables), keeping every other line."""
    text = _read(path)
    before = _load(path, text)
    if _baton(before) is None:
        return TableChange(f"not installed in {path}")
    lines, _ = _without_table(text)
    expected = copy.deepcopy(before)
    servers = cast(dict[str, Any], expected["mcp_servers"])
    del servers["baton"]
    _replace(path, "".join(lines).rstrip("\r\n") + ("\n" if any(line.strip() for line in lines) else ""), expected)
    return TableChange(f"removed from {path}")


def installed_program(name: str, environment: Mapping[str, str]) -> str | None:
    """The first ``name`` in the PATH's absolute folders other than the current one, never a file of the folder the
    command runs in: Windows searches the current folder before PATH, and a relative or empty PATH entry names it
    on any system, so a repository's own ``codex.exe`` would run instead (TM-10)."""
    here = os.path.normcase(os.path.abspath(os.curdir))
    if os.name == "nt":
        extensions = [part for part in environment.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if part]
    else:
        extensions = [""]
    for folder in environment.get("PATH", os.environ.get("PATH", "")).split(os.pathsep):
        if not os.path.isabs(folder) or os.path.normcase(os.path.abspath(folder)) == here:
            continue
        for extension in extensions:
            candidate = os.path.join(folder, name + extension)
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def hook_trust(environment: Mapping[str, str], cwd: str, codex_home: Path) -> dict[str, str] | None:
    """``command -> trustStatus`` of every hook Codex loads for ``cwd``, from ``codex app-server``; None when Codex is
    not installed or does not answer within 15 seconds."""
    program = installed_program("codex", environment)
    if program is None:
        return None
    variables = {**environment, "CODEX_HOME": str(codex_home)}
    try:
        process = subprocess.Popen(  # noqa: S603 (the member's own codex, fixed arguments, no shell)
            [program, "app-server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=variables,
            cwd=cwd,
        )
    except OSError:
        return None
    timer = threading.Timer(TRUST_SECONDS, process.kill)
    timer.start()
    try:
        return _ask_hooks(process, cwd)
    finally:
        timer.cancel()
        process.kill()
        process.wait()


def _ask_hooks(process: subprocess.Popen[bytes], cwd: str) -> dict[str, str] | None:
    stdin, stdout = process.stdin, process.stdout
    if stdin is None or stdout is None:
        return None
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"clientInfo": {"name": "baton", "version": "1"}},
        },
        {"jsonrpc": "2.0", "method": "initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "hooks/list", "params": {"cwds": [cwd]}},
    ]
    try:
        stdin.write("".join(json.dumps(request) + "\n" for request in requests).encode())
        stdin.flush()
        for line in stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict) and cast(dict[str, Any], message).get("id") == 2:
                return _trust_of(cast(dict[str, Any], message).get("result"))
    except OSError:
        return None
    return None


def _trust_of(result: object) -> dict[str, str] | None:
    if not isinstance(result, dict):
        return None
    found: dict[str, str] = {}
    for folder in cast(list[Any], cast(dict[str, Any], result).get("data") or []):
        for hook in cast(list[Any], cast(dict[str, Any], folder).get("hooks") or []):
            fields = cast(dict[str, Any], hook)
            command, status = fields.get("command"), fields.get("trustStatus")
            if isinstance(command, str) and isinstance(status, str):
                found[command] = status
    return found


# The table, line by line ------------------------------------------------------------------------------------


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def _load(path: Path, text: str) -> dict[str, Any]:
    import tomllib

    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise CommandError(f"{path} is not valid TOML ({error}); fix it, then run the command again", INVALID) from None


def _baton(document: Mapping[str, Any]) -> dict[str, Any] | None:
    servers = document.get("mcp_servers")
    table = cast(dict[str, Any], servers).get("baton") if isinstance(servers, dict) else None
    return cast(dict[str, Any], table) if isinstance(table, dict) else None


def _without_table(text: str) -> tuple[list[str], int | None]:
    """The lines without ``[mcp_servers.baton]`` and its sub-tables, and where the first of them stood."""
    kept: list[str] = []
    at: int | None = None
    inside = False
    for line in text.splitlines(keepends=True):
        match = _HEADER.match(line.rstrip("\r\n"))
        if match is not None:
            path = _key_path(match.group("key"))
            inside = path is not None and path[: len(TABLE)] == TABLE
            if inside and at is None:
                at = len(kept)
        if not inside:
            kept.append(line)
    return kept, at


def _toml_string(text: str) -> str:
    """A TOML basic string: quote, backslash and control characters escaped, every other character as itself (a JSON
    encoder would leave DEL raw and write characters beyond U+FFFF as surrogate pairs, which TOML refuses)."""
    escaped: list[str] = []
    for character in text:
        code = ord(character)
        if character in {'"', "\\"}:
            escaped.append("\\" + character)
        elif code < 0x20 or code == 0x7F:
            escaped.append(f"\\u{code:04X}")
        else:
            escaped.append(character)
    return '"' + "".join(escaped) + '"'


def _key_path(text: str) -> tuple[str, ...] | None:
    """``mcp_servers."baton".env`` → ``("mcp_servers", "baton", "env")``; None when it is not a plain key."""
    parts: list[str] = []
    rest = text.strip()
    while rest:
        if rest[0] in "\"'":
            end = rest.find(rest[0], 1)
            if end < 0:
                return None
            parts.append(rest[1:end])
            rest = rest[end + 1 :].lstrip()
        else:
            match = _BARE.match(rest)
            if match is None:
                return None
            parts.append(match.group(0))
            rest = rest[match.end() :].lstrip()
        if rest.startswith("."):
            rest = rest[1:].lstrip()
        elif rest:
            return None
    return tuple(parts) or None


def _replace(path: Path, text: str, expected: dict[str, Any]) -> None:
    """Write ``text`` only if it reads back as ``expected``: the member's document with only the table changed."""
    import tomllib

    try:
        after = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        after = None
    if after is not None and after.get("mcp_servers") == {} and expected.get("mcp_servers") == {}:
        after.pop("mcp_servers")
    if after is not None and expected.get("mcp_servers") == {} and "mcp_servers" not in after:
        expected.pop("mcp_servers")
    if after != expected:
        raise CommandError(
            f"{path} defines the baton MCP server outside a [mcp_servers.baton] table of its own (an inline table or "
            "dotted keys), which baton does not rewrite: move it into one [mcp_servers.baton] table, then run the "
            "command again",
            INVALID,
        )
    # A dotfiles link stays a link, the member's file keeps its mode, and a new one is the member's alone, as Codex
    # config can hold their secrets.
    replace_member_file(path, text)
