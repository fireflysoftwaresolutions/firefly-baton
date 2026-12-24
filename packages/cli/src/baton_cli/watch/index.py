"""The watch index of one folder: what the watcher last recorded for each file (hooks.md, "Local state").

``watch/index-<source>.sqlite`` in the data directory: per wire path, the size, modification time, inode and change
time the file had, and its last content hash. A new hint is compared with it, so only a changed size, modification
time or inode costs a hash, and a rename is told by the inode of a path that is gone. It also keeps the device and
inode of the folder's root, so a look can tell the folder from another one in its place (the empty mount point a
drive leaves). Only the watcher's one process writes it (``baton watch run`` holds the run lock).
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from baton_cli.hook.files import ensure_private_dir

_SAFE = re.compile(r"[^A-Za-z0-9_]")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    inode INTEGER NOT NULL,
    ctime_ns INTEGER NOT NULL,
    hash TEXT,
    placeholder INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS files_inode ON files (inode);
CREATE TABLE IF NOT EXISTS root (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    device TEXT NOT NULL,
    inode TEXT NOT NULL
);
"""
# The root's device and inode are text: a Windows file id can be wider than SQLite's 64-bit INTEGER.


@dataclass(frozen=True, slots=True)
class Entry:
    path: str
    size: int
    mtime_ns: int
    inode: int
    ctime_ns: int
    hash: str | None
    placeholder: bool

    def same_content_facts(self, other: Entry) -> bool:
        """Whether size, modification time and inode are unchanged: no new hash is needed."""
        return (self.size, self.mtime_ns, self.inode) == (other.size, other.mtime_ns, other.inode)


def index_path(data: Path, source: str) -> Path:
    return data / "watch" / f"index-{_SAFE.sub('_', source)}.sqlite"


class Index:
    def __init__(self, connection: sqlite3.Connection, path: Path) -> None:
        self._db = connection
        self.path = path

    @classmethod
    def open(cls, data: Path, source: str) -> Index:
        path = index_path(data, source)
        ensure_private_dir(path.parent)
        connection = sqlite3.connect(path, isolation_level=None)
        connection.executescript(_SCHEMA)
        return cls(connection, path)

    def close(self) -> None:
        self._db.close()

    def get(self, path: str) -> Entry | None:
        row = self._db.execute("SELECT * FROM files WHERE path = ?", (path,)).fetchone()
        return _entry(row) if row else None

    def by_inode(self, inode: int) -> list[Entry]:
        rows = self._db.execute("SELECT * FROM files WHERE inode = ? ORDER BY path", (inode,)).fetchall()
        return [_entry(row) for row in rows]

    def under(self, folder: str) -> list[Entry]:
        """Every entry inside the wire folder ``folder`` (a folder that may have gone as a whole)."""
        prefix = folder.rstrip("/") + "/"
        escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        rows = self._db.execute(
            "SELECT * FROM files WHERE path LIKE ? ESCAPE '\\' ORDER BY path", (escaped + "%",)
        ).fetchall()
        return [_entry(row) for row in rows]

    def paths(self) -> set[str]:
        return {row[0] for row in self._db.execute("SELECT path FROM files")}

    def put(self, entry: Entry) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                entry.path,
                entry.size,
                entry.mtime_ns,
                entry.inode,
                entry.ctime_ns,
                entry.hash,
                1 if entry.placeholder else 0,
            ),
        )

    def delete(self, path: str) -> None:
        self._db.execute("DELETE FROM files WHERE path = ?", (path,))

    def root(self) -> tuple[int, int] | None:
        """The device and inode of the folder's root as the last look that recorded anything found them; None before
        the first look."""
        row = self._db.execute("SELECT device, inode FROM root").fetchone()
        return (int(row[0]), int(row[1])) if row else None

    def set_root(self, device: int, inode: int) -> None:
        self._db.execute("INSERT OR REPLACE INTO root VALUES (1, ?, ?)", (str(device), str(inode)))


def _entry(row: tuple[object, ...]) -> Entry:
    path, size, mtime_ns, inode, ctime_ns, content_hash, placeholder = row
    return Entry(
        path=str(path),
        size=int(str(size)),
        mtime_ns=int(str(mtime_ns)),
        inode=int(str(inode)),
        ctime_ns=int(str(ctime_ns)),
        hash=content_hash if isinstance(content_hash, str) else None,
        placeholder=bool(placeholder),
    )
