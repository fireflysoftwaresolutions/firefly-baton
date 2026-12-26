"""``baton doctor``'s lines for the watcher (ADR 0039 decisions 1 and 7, OQ-56): only when a folder is mapped.

- ``watch``: the folders, whether the ``watch`` extra is installed, and whether the per-user agent runs the watcher
  at sign-in (otherwise it runs only while ``baton watch run`` does);
- ``watch limit``, on Linux: for a folder that needs more than 80% of the free inotify watches, the limit, the
  count and the command an administrator runs; a folder on a network share is named as swept by design.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from baton_cli.installation import INSTALL_AGAIN
from baton_cli.watch import agent, folders
from baton_cli.watch.limits import PERSIST, SUPPORTED_DIRECTORIES, SYSCTL, Mode, decide

Check = tuple[str, str, str]


def checks(
    data: Path,
    environment: Mapping[str, str],
    *,
    platform: str = sys.platform,
    decide_mode: Callable[[str], Mode] = decide,
    has_watchfiles: Callable[[], bool] | None = None,
) -> list[Check]:
    mapped = folders.load(data)
    if not mapped:
        return []
    found: list[Check] = []
    names = ", ".join(sorted(folder.name for folder in mapped.values()))
    extra = has_watchfiles() if has_watchfiles is not None else _has_watchfiles()
    if not extra:
        found.append(
            (
                "fail",
                "watch",
                f"{names} mapped, but baton watch's watchfiles is missing, which every install of the release "
                f"includes: {INSTALL_AGAIN}",
            )
        )
    elif agent.installed(platform, environment) is None:
        found.append(
            (
                "warn",
                "watch",
                f"{names} watched only while baton watch run runs: baton watch install runs it at each sign-in",
            )
        )
    else:
        found.append(("ok", "watch", f"{names}, with the agent at each sign-in"))
    for folder in sorted(mapped.values(), key=lambda item: item.name.casefold()):
        mode = decide_mode(folder.root)
        if mode.mode == "native":
            if mode.directories is not None and mode.directories > SUPPORTED_DIRECTORIES:
                found.append(("warn", "watch limit", f"{folder.name}: {mode.directories} directories, more than the "
                                                      f"{SUPPORTED_DIRECTORIES} supported per device"))  # fmt: skip
            continue
        if mode.limit is not None:
            found.append(
                (
                    "warn",
                    "watch limit",
                    f"{folder.name} is watched by a sweep every 5 minutes: it has {mode.directories} directories, and "
                    f"Linux allows {mode.limit} inotify watches for you, {mode.in_use} in use; an administrator can "
                    f"run {SYSCTL} {PERSIST}, then baton watch watches it natively",
                )
            )
        else:
            found.append(("ok", "watch limit", f"{folder.name} is watched by a sweep every 5 minutes: {mode.reason}"))
    return found


def _has_watchfiles() -> bool:
    from importlib.util import find_spec

    return find_spec("watchfiles") is not None
