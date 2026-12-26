"""Where this CLI came from, and the command that installs or upgrades it (ADR 0054, packaging.md "Distribution").

baton's clients ship from the GitHub release only, never from a package index, where anyone can publish their names.
The paste command runs the newest release's install script, which checks every file by its hash. ``baton doctor``
says which way installed this CLI, from the ``direct_url.json`` of each of baton's four distributions in its
environment and where it is installed, and fails any of them installed by name from an index, or from a file that is
not its own wheel of the installed release. Messages that tell a person to install a part of the CLI give the paste
command too.

Only the standard library.
"""

from __future__ import annotations

import json
import shlex
import sys
from collections.abc import Mapping
from pathlib import Path, PurePath, PurePosixPath
from typing import cast
from urllib.parse import unquote, urlsplit

DISTRIBUTION = "firefly-baton-cli"
DISTRIBUTIONS = (DISTRIBUTION, "firefly-baton-sdk", "firefly-baton-protocol", "firefly-baton-devkit-import")
"""The CLI and the distributions it installs with it; the devkit importer only with its ``devkit`` extra."""
RELEASES = "https://github.com/fireflysoftwaresolutions/firefly-baton/releases"
DOWNLOAD_UNIX = f"curl --proto '=https' --tlsv1.2 -fsSL {RELEASES}/latest/download/install.sh"
PASTE_UNIX = f"{DOWNLOAD_UNIX} | sh"
PASTE_WINDOWS = f"irm {RELEASES}/latest/download/install.ps1 | iex"
INSTALL_AGAIN = f"install baton again with {PASTE_UNIX} (Windows PowerShell: {PASTE_WINDOWS})"
"""The end of a message about a part of the CLI that is missing, which every install of the release includes."""
BREW_UPGRADE = f"brew upgrade {DISTRIBUTION}"
MARKER = ".baton-install"
"""The file the install scripts write in ``<root>``, beside ``<root>/cli/<V>``, the environment they build."""

Check = tuple[str, str]
Installed = Mapping[str, tuple[str | None, str]]
"""Each installed distribution's ``direct_url.json`` (None when its install wrote none) and version."""


def paste_command(platform: str = sys.platform) -> str:
    """The command that installs the newest release on this system, or upgrades to it."""
    return PASTE_WINDOWS if platform == "win32" else PASTE_UNIX


def installed() -> dict[str, tuple[str | None, str]]:
    """Each of :data:`DISTRIBUTIONS` that this environment has installed, from its installed metadata."""
    from importlib import metadata  # here: watch and migrate import this module for INSTALL_AGAIN alone

    found: dict[str, tuple[str | None, str]] = {}
    for name in DISTRIBUTIONS:
        try:
            distribution = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        found[name] = (distribution.read_text("direct_url.json"), distribution.version)
    return found


def checks(found: Installed, prefix: str, platform: str = sys.platform) -> list[Check]:
    """``baton doctor``'s ``installed by`` lines, ``(state, detail)``: the CLI's, then a failure for each other
    distribution in its environment (``prefix``) that did not come from the release as the CLI did."""
    if DISTRIBUTION not in found:
        return [("warn", f"no installed metadata of {DISTRIBUTION}: it runs from files")]
    direct_url, version = found[DISTRIBUTION]
    lines = [check(direct_url, version, prefix, platform)]
    for name in DISTRIBUTIONS[1:]:
        if name in found:
            state, detail = check(*found[name], prefix, platform, distribution=name)
            if state == "fail":
                lines.append((state, detail))
    return lines


def check(
    direct_url: str | None, version: str, prefix: str, platform: str = sys.platform, *, distribution: str = DISTRIBUTION
) -> Check:
    """How ``distribution`` was installed, ``(state, detail)``, from its ``direct_url.json`` (None when the install
    wrote none), its installed version and the environment's prefix."""
    found = _read(direct_url)
    url = found.get("url")
    info = found.get("dir_info")
    if isinstance(url, str) and isinstance(info, dict) and cast(dict[str, object], info).get("editable") is True:
        return "ok", f"a development checkout (editable): {_local_path(url)}"
    paste = paste_command(platform)
    homebrew = "Cellar" in PurePath(prefix).parts
    if isinstance(url, str) and (
        _release_wheel(url, distribution, version) or (homebrew and _staged_wheel(url, distribution, version))
    ):
        if homebrew:
            return "ok", f"Homebrew, baton {version} from the GitHub release: upgrade with {BREW_UPGRADE}"
        return "ok", f"the GitHub release, baton {version} in {prefix}: upgrade with {paste}"
    source = (
        "a package index, where anyone can publish its name"
        if not isinstance(url, str)
        else f"{url}, which is not its wheel on baton's GitHub release"
    )
    name, again = ("baton", "it") if distribution == DISTRIBUTION else (distribution, "baton")
    removal, install = _removal(prefix, distribution, platform)
    return "fail", f"{name} was installed from {source}: remove it with {removal}, then install {again} with {install}"


def _read(direct_url: str | None) -> dict[str, object]:
    if not direct_url:
        return {}
    try:
        found: object = json.loads(direct_url)
    except ValueError:
        return {}
    return cast(dict[str, object], found) if isinstance(found, dict) else {}


def _wheel(distribution: str, version: str) -> str:
    """The file name of ``distribution``'s pure-Python wheel at ``version``."""
    return f"{distribution.replace('-', '_')}-{version}-py3-none-any.whl"


def _release_wheel(url: str, distribution: str, version: str) -> bool:
    """Whether ``url`` is ``distribution``'s wheel on the release of ``version``: ``…/download/v<version>/<wheel>``."""
    found = urlsplit(url)
    release = urlsplit(f"{RELEASES}/download/v{version}/{_wheel(distribution, version)}")
    return (found.scheme, found.netloc, found.path) == (release.scheme, release.netloc, release.path)


def _staged_wheel(url: str, distribution: str, version: str) -> bool:
    """Whether ``url`` is the local file Homebrew staged ``distribution``'s release wheel as: a ``file:`` URL named
    exactly as that wheel (the formula downloads it from the release with ``using: :nounzip``, pinned by SHA-256)."""
    found = urlsplit(url)
    return found.scheme == "file" and PurePosixPath(unquote(found.path)).name == _wheel(distribution, version)


def _local_path(url: str) -> str:
    """The folder a ``file:`` URL names, in this system's form."""
    path = unquote(urlsplit(url).path)
    if sys.platform == "win32" and path[:1] == "/" and path[2:3] == ":":
        path = path[1:]  # file:///C:/… → C:/…
    return str(PurePath(path))


def _removal(prefix: str, distribution: str, platform: str) -> tuple[str, str]:
    """The command that removes the install, and the one that installs baton after it: uv's and pipx's own
    environments, the install script's, otherwise pip's.

    The install script builds ``<root>/cli/<V>`` with uv and no pip, and its paste command keeps a current release of
    the same version as it is, so only its own uninstall removes that environment; both commands name ``<root>``, so
    the release goes back into the folder it was in."""
    paste = paste_command(platform)
    path = PurePath(prefix)
    if path.name == DISTRIBUTION and path.parent.name == "tools":
        return f"uv tool uninstall {DISTRIBUTION}", paste
    if path.name == DISTRIBUTION and path.parent.name == "venvs":
        return f"pipx uninstall {DISTRIBUTION}", paste
    root = Path(prefix).parent.parent
    if path.parent.name == "cli" and (root / MARKER).is_file():
        if platform == "win32":
            folder = "$env:BATON_INSTALL_DIR = '" + str(root).replace("'", "''") + "'"
            uninstall = f"{folder}; $env:BATON_ACTION = 'uninstall'; {paste}"
            return (
                f"{uninstall}; Remove-Item Env:BATON_ACTION, Env:BATON_INSTALL_DIR",
                f"{folder}; {paste}; Remove-Item Env:BATON_INSTALL_DIR",
            )
        folder = f"BATON_INSTALL_DIR={shlex.quote(str(root))}"
        return f"{DOWNLOAD_UNIX} | {folder} BATON_ACTION=uninstall sh", f"{DOWNLOAD_UNIX} | {folder} sh"
    return f"pip uninstall {distribution}", paste
