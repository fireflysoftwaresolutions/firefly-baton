"""The repository facts the CLI adds to events, from ``git`` itself (contracts/hooks.md ``repo``, ADR 0022).

- the root (``git rev-parse --show-toplevel``), the branch and the head commit;
- the directory from the root (``git rev-parse --show-prefix``), which a session's start sends as ``repo.path``;
- the remote, normalized per R2.2 by ``baton_protocol.paths.normalize_remote``, so the server sees one source;
- whether path case is ignored (Windows, or ``core.ignorecase`` on macOS volumes);
- the paths git ignores, which are never claimed or sent (R8.8);
- the git blob hash of a file as git would store it, after ``core.autocrlf`` and clean filters (R39.4).
"""

from __future__ import annotations

import os
import sys
import unicodedata
from dataclasses import dataclass
from typing import TYPE_CHECKING

from baton_protocol.paths import InvalidPathError, InvalidResourceError, normalize_remote, validate_wire_path

if TYPE_CHECKING:
    import subprocess

_TIMEOUT = 2.0


@dataclass(frozen=True, slots=True)
class Repository:
    root: str
    remote: str | None
    branch: str | None
    head: str | None
    case_insensitive: bool
    prefix: str | None = None
    """The directory the repository was resolved from, relative to its root, as a wire path; None at the root."""


def _git(cwd: str, *arguments: str, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes] | None:
    import subprocess  # here: a hook whose repository facts are cached runs no git and never loads it

    try:
        return subprocess.run(  # noqa: S603 (git from PATH with fixed arguments, no shell)
            ["git", "-C", cwd, *arguments],  # noqa: S607
            input=stdin,
            capture_output=True,
            timeout=_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def resolve_repository(cwd: str) -> Repository | None:
    """The repository that contains ``cwd``, or None outside one (or without git)."""
    if not os.path.isdir(cwd):
        return None
    found = _git(cwd, "rev-parse", "--show-toplevel", "--show-prefix", "HEAD", "--abbrev-ref", "HEAD")
    if found is None:
        return None
    lines = found.stdout.decode("utf-8", "replace").splitlines()
    if found.returncode != 0:
        # No commit yet: HEAD names no object. Ask for the root, the directory and the branch alone.
        top = _git(cwd, "rev-parse", "--show-toplevel", "--show-prefix")
        if top is None or top.returncode != 0:
            return None
        branch_name = _git(cwd, "symbolic-ref", "--short", "-q", "HEAD")
        branch = branch_name.stdout.decode().strip() if branch_name and branch_name.returncode == 0 else None
        lines = top.stdout.decode("utf-8", "replace").splitlines()
        root, head = lines[0].strip(), None
    else:
        root = lines[0]
        head = lines[2] if len(lines) > 2 else None
        branch = lines[3] if len(lines) > 3 and lines[3] != "HEAD" else None
    prefix = _wire_prefix(lines[1] if len(lines) > 1 else "")
    config = _git(root, "config", "--get-regexp", r"^(remote\.origin\.url|core\.ignorecase)$")
    settings: dict[str, str] = {}
    if config is not None and config.returncode == 0:
        for line in config.stdout.decode("utf-8", "replace").splitlines():
            name, _, value = line.partition(" ")
            settings[name.lower()] = value.strip()
    remote = None
    if settings.get("remote.origin.url"):
        try:
            remote = normalize_remote(settings["remote.origin.url"])
        except InvalidResourceError:
            remote = None
    case_insensitive = sys.platform == "win32" or settings.get("core.ignorecase", "").lower() == "true"
    return Repository(
        root=root, remote=remote, branch=branch, head=head, case_insensitive=case_insensitive, prefix=prefix
    )


def _wire_prefix(shown: str) -> str | None:
    """``git rev-parse --show-prefix`` as a wire path: its trailing ``/`` dropped, NFC; None at the root, and for a
    directory whose name is no wire path, which then picks no project rather than a wrong one."""
    prefix = unicodedata.normalize("NFC", shown.strip().removesuffix("/"))
    if not prefix:
        return None
    try:
        validate_wire_path(prefix)
    except InvalidPathError:
        return None
    return prefix


def ignored_paths(root: str, keys: list[str]) -> set[str]:
    """The wire paths among ``keys`` that git ignores in this checkout."""
    if not keys:
        return set()
    found = _git(root, "check-ignore", "--stdin", "-z", stdin=b"\0".join(key.encode() for key in keys) + b"\0")
    if found is None or found.returncode not in (0, 1):
        return set()
    return {item.decode("utf-8", "replace") for item in found.stdout.split(b"\0") if item}


def blob_hashes(root: str, keys: list[str]) -> dict[str, str]:
    """``key -> git blob hash`` of each existing file, as git would store it (filters and ``core.autocrlf``)."""
    hashes: dict[str, str] = {}
    for key in keys:
        if not os.path.isfile(os.path.join(root, key)):
            continue
        found = _git(root, "hash-object", f"--path={key}", "--", key)
        if found is not None and found.returncode == 0:
            hashes[key] = found.stdout.decode().strip()
    return hashes
