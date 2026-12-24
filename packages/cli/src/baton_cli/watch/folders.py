"""The folders this device watches: folder source id → local root, in ``watch/folders.json`` (hooks.md, "Local state").

The file is user-only, like the rest of the data directory, and the local root never leaves the device: what baton
receives is the source id and paths relative to the root (R42.2). One folder source maps to one local folder per
device; the same source at another path on another device is the same source.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import cast

from baton_cli.hook.files import FileLock, read_json, write_json

FOLDERS_FILE = Path("watch") / "folders.json"


@dataclass(frozen=True, slots=True)
class WatchedFolder:
    source: str
    """The folder source's ``src_`` id."""
    root: str
    """The absolute local folder, as its real path (the file system's events name real paths)."""
    project: str
    name: str
    """The source's name as ``baton source ls`` prints it, for people."""
    origin: str
    """The baton server whose device token reports this folder."""
    organization: str
    case_insensitive: bool
    """True for SharePoint and OneDrive libraries and the folders that sync them (``path_case`` insensitive)."""


def folders_path(data: Path) -> Path:
    return data / FOLDERS_FILE


def load(data: Path) -> dict[str, WatchedFolder]:
    """Every folder mapped on this device, by source id; entries that no longer read whole are left out."""
    stored = read_json(folders_path(data)) or {}
    table = stored.get("folders")
    found: dict[str, WatchedFolder] = {}
    for source, entry in (cast(dict[str, object], table) if isinstance(table, dict) else {}).items():
        if not isinstance(entry, dict):
            continue
        fields = cast(dict[str, object], entry)
        try:
            found[source] = WatchedFolder(
                source=source,
                root=str(fields["root"]),
                project=str(fields["project"]),
                name=str(fields["name"]),
                origin=str(fields["origin"]),
                organization=str(fields["organization"]),
                case_insensitive=fields.get("case_insensitive") is True,
            )
        except KeyError:
            continue
    return found


def save(data: Path, folder: WatchedFolder) -> None:
    """Map ``folder``, replacing an earlier mapping of the same source on this device."""
    with FileLock(data / "watch" / ".folders.lock"):
        stored = read_json(folders_path(data)) or {}
        table = dict(cast(dict[str, object], stored.get("folders") or {}))
        entry = {key: value for key, value in asdict(folder).items() if key != "source"}
        table[folder.source] = entry
        write_json(folders_path(data), {"version": 1, "folders": table})


def remove(data: Path, source: str) -> WatchedFolder | None:
    """Forget the mapping of ``source``; the folder it was, or None when it was not mapped."""
    with FileLock(data / "watch" / ".folders.lock"):
        known = load(data)
        if source not in known:
            return None
        stored = read_json(folders_path(data)) or {}
        table = dict(cast(dict[str, object], stored.get("folders") or {}))
        table.pop(source, None)
        write_json(folders_path(data), {"version": 1, "folders": table})
        return known[source]


def covering(data: Path, path: str) -> tuple[WatchedFolder, str] | None:
    """The mapped folder that holds the absolute ``path``, with the path's place under its root (OS separators)."""
    import os

    real = os.path.realpath(path)
    for folder in load(data).values():
        root = folder.root
        try:
            common = os.path.commonpath([root, real])
        except ValueError:  # another drive on Windows
            continue
        same = os.path.normcase(common) == os.path.normcase(root)
        if same and os.path.normcase(real) != os.path.normcase(root):
            return folder, os.path.relpath(real, root)
        if same:
            return folder, ""
    return None
