"""Where this CLI came from, and the command that installs or upgrades it (ADR 0054, packaging.md "Distribution").

baton's clients ship from the GitHub release only, never from a package index, where anyone can publish their names.
The paste command runs the newest release's install script, which checks every file by its hash. ``baton doctor``
says which way installed this CLI, from the ``direct_url.json`` of its installed metadata and where it is installed,
and fails an install by name from an index. Messages that tell a person to install a part of the CLI give the paste
command too.

Only the standard library.
"""

from __future__ import annotations

import json
import sys
from pathlib import PurePath
from typing import cast
from urllib.parse import unquote, urlsplit

DISTRIBUTION = "firefly-baton-cli"
RELEASES = "https://github.com/fireflysoftwaresolutions/firefly-baton/releases"
PASTE_UNIX = f"curl --proto '=https' --tlsv1.2 -fsSL {RELEASES}/latest/download/install.sh | sh"
PASTE_WINDOWS = f"irm {RELEASES}/latest/download/install.ps1 | iex"
INSTALL_AGAIN = f"install baton again with {PASTE_UNIX} (Windows PowerShell: {PASTE_WINDOWS})"
"""The end of a message about a part of the CLI that is missing, which every install of the release includes."""
BREW_UPGRADE = f"brew upgrade {DISTRIBUTION}"

Check = tuple[str, str]


def paste_command(platform: str = sys.platform) -> str:
    """The command that installs the newest release on this system, or upgrades to it."""
    return PASTE_WINDOWS if platform == "win32" else PASTE_UNIX


def check(direct_url: str | None, version: str, prefix: str, platform: str = sys.platform) -> Check:
    """``baton doctor``'s ``installed by`` line, ``(state, detail)``, from ``direct_url.json`` (None when the install
    wrote none), the installed version and the environment's prefix."""
    found = _read(direct_url)
    url = found.get("url")
    info = found.get("dir_info")
    if isinstance(url, str) and isinstance(info, dict) and cast(dict[str, object], info).get("editable") is True:
        return "ok", f"a development checkout (editable): {_local_path(url)}"
    paste = paste_command(platform)
    if isinstance(url, str) and _release_file(url, version):
        if "Cellar" in PurePath(prefix).parts:
            return "ok", f"Homebrew, baton {version} from the GitHub release: upgrade with {BREW_UPGRADE}"
        return "ok", f"the GitHub release, baton {version} in {prefix}: upgrade with {paste}"
    source = (
        "a package index, where anyone can publish its name"
        if not isinstance(url, str)
        else f"{url}, which is no file of baton's GitHub release"
    )
    return "fail", f"baton was installed from {source}: remove it with {_removal(prefix)}, then install it with {paste}"


def _read(direct_url: str | None) -> dict[str, object]:
    if not direct_url:
        return {}
    try:
        found: object = json.loads(direct_url)
    except ValueError:
        return {}
    return cast(dict[str, object], found) if isinstance(found, dict) else {}


def _release_file(url: str, version: str) -> bool:
    """Whether ``url`` names a file of this version's release: ``…/releases/download/v<version>/<file>.whl``."""
    found, release = urlsplit(url), urlsplit(f"{RELEASES}/download/v{version}/")
    name = found.path.removeprefix(release.path)
    return (
        found.scheme == "https"
        and found.netloc == release.netloc
        and found.path.startswith(release.path)
        and "/" not in name
        and name.endswith(".whl")
    )


def _local_path(url: str) -> str:
    """The folder a ``file:`` URL names, in this system's form."""
    path = unquote(urlsplit(url).path)
    if sys.platform == "win32" and path[:1] == "/" and path[2:3] == ":":
        path = path[1:]  # file:///C:/… → C:/…
    return str(PurePath(path))


def _removal(prefix: str) -> str:
    """The command that removes an install by name: uv's and pipx's own environments, otherwise pip's."""
    path = PurePath(prefix)
    if path.name == DISTRIBUTION and path.parent.name == "tools":
        return f"uv tool uninstall {DISTRIBUTION}"
    if path.name == DISTRIBUTION and path.parent.name == "venvs":
        return f"pipx uninstall {DISTRIBUTION}"
    return f"pip uninstall {DISTRIBUTION}"
