"""The files of watched folders an agent edits, kept as the evidence ``baton watch`` names a session by (ADR 0039
decision 3, D76: ``agent_report``).

A folder that ``baton watch add`` mapped is no repository, so the hook has nothing to send for its files; instead,
after the tool ran (PostToolUse), it keeps each one its agent wrote in the session cache (``reported``: the absolute
path and the time, the last minute of them, at most 50), and the watcher names this session when it sees the save of
the same file within 10 seconds. The files come from the tool's input as the host names them: Claude Code's
``file_path`` or ``notebook_path``, the headers of a Codex ``apply_patch``. A device that maps no folder pays for one
missing file and nothing else.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from baton_cli.hook.files import read_json
from baton_protocol.hooks.patch import patch_paths

KEEP_SECONDS = 60.0
KEEP_AT_MOST = 50
EDIT_EVENTS = frozenset({"PostToolUse"})
"""Only an edit the tool made is evidence: a PreToolUse is the agent's intent, which the person may still deny."""


def watched_roots(data: Path) -> list[str]:
    """The local roots ``baton watch add`` mapped on this device, from ``watch/folders.json``."""
    stored = read_json(data / "watch" / "folders.json")
    table = stored.get("folders") if stored else None
    if not isinstance(table, dict):
        return []
    roots: list[str] = []
    for entry in cast(dict[str, object], table).values():
        root = cast(dict[str, object], entry).get("root") if isinstance(entry, dict) else None
        if isinstance(root, str) and root:
            roots.append(root)
    return roots


def edited_files(payload: Mapping[str, object]) -> list[str]:
    """The files the tool call names, absolute (a relative one is taken from the session's working directory)."""
    tool = payload.get("tool_input")
    if not isinstance(tool, dict):
        return []
    arguments = cast(dict[str, object], tool)
    named: list[str] = []
    for key in ("file_path", "notebook_path"):
        value = arguments.get(key)
        if isinstance(value, str) and value:
            named.append(value)
    command = arguments.get("command")
    if payload.get("tool_name") == "apply_patch" and isinstance(command, str):
        named += [path for path, _ in patch_paths(command)]
    cwd = payload.get("cwd")
    base = cwd if isinstance(cwd, str) and cwd else os.getcwd()
    return [path if os.path.isabs(path) else os.path.join(base, path) for path in named]


def in_watched_folders(paths: list[str], roots: list[str]) -> list[str]:
    """Of ``paths``, the real paths inside one of ``roots``."""
    found: list[str] = []
    for path in paths:
        real = os.path.realpath(path)
        folded = os.path.normcase(real)
        for root in roots:
            base = os.path.normcase(root).rstrip("\\/")
            if folded.startswith(base + os.sep):
                found.append(real)
                break
    return found


def remember_reported(data: dict[str, object], paths: list[str], now: float) -> None:
    """Keep ``paths`` at ``now`` in a session cache's ``reported``, with what is still within the last minute."""
    earlier = data.get("reported")
    kept: list[object] = []
    for item in cast(list[object], earlier) if isinstance(earlier, list) else []:
        pair = cast(list[object], item) if isinstance(item, list) else []
        if len(pair) == 2 and isinstance(pair[1], int | float) and now - float(pair[1]) <= KEEP_SECONDS:
            kept.append(pair)
    kept += [[path, now] for path in paths]
    data["reported"] = kept[-KEEP_AT_MOST:]
