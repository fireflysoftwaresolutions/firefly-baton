"""From file system hints to observations (ADR 0039 decisions 2, 3 and 5; R47.2, R47.5).

A hint is a path the file system named; nothing is recorded until ``lstat`` confirms it. Links are never followed:
symbolic links, Windows junctions and every other Windows reparse point that names another path (a WSL link among
them). On macOS and Linux a look (one batch of hints, or a sweep) holds the folder's root open and reaches each name
from it one folder at a time without following a link (``openat`` with ``O_NOFOLLOW``); a file is read by a second
such walk from the root, so a folder that someone swaps for a link between the look and the read never leads
outside. Windows, where Python has no ``openat``, takes a path only when its parent, every link resolved, is the
folder's real root or under it, checked for each file, and reads a file only once the open handle's final path
(``GetFinalPathNameByHandleW``) is inside the root too. A path that a link took the place of is recorded as deleted
at its first hint, as are the files of a folder that a link replaced. Cloud placeholders are never opened (their
change is recorded by its metadata), editor temporary and lock files are skipped (a lock file is kept as evidence of
who saved), and a nested git repository is left to the hooks.
Only a changed size, modification time or inode costs a hash: the git blob form, SHA-256 of ``blob <size>\\0`` and
the content, streamed, never for files under 64 bytes or over 2 GiB. A delete is recorded only once a look answers
that the file is not there (:data:`GONE`), and a new path with the inode of a path that is gone is a rename. Any
other answer, such as no permission or an input/output error, keeps what the index holds, and the log says it once.

A look records nothing when the root cannot be opened or read (a drive away), when it is not the folder the index
describes, or when it changed during the look. The index keeps the root's device and inode; a changed pair counts
only once a file the index knows is found unchanged (a drive plugged in again can get another device number). An
empty mount point that a drive left, or a folder put in the root's place, is said once in the log, with how to start
over when the folder was replaced for good.

Each observation carries a device-wide ``client_seq``; its index change waits until the sender has sent or buffered
it (:meth:`Observed.commit`), so a record the full buffer could not keep is observed again by the next sweep. A data
folder with no counter (a new device, or one whose data folder was reset) starts at the clock's milliseconds, above
any number it sent before, as baton ignores a number it already holds for the device.
"""

from __future__ import annotations

import errno
import fnmatch
import hashlib
import os
import stat
import sys
import time
from collections.abc import Callable, Generator, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePath
from typing import Any

from baton_cli.hook.files import FileLock, read_json, write_json
from baton_cli.watch.evidence import Evidence
from baton_cli.watch.folders import WatchedFolder
from baton_cli.watch.index import Entry, Index
from baton_protocol.paths import to_wire_path

MIN_HASH_BYTES = 64
MAX_HASH_BYTES = 2 * 1024**3
CHUNK = 1024 * 1024
SF_DATALESS = 0x40000000
RECALL_ON_DATA_ACCESS = 0x00400000
RECALL_ON_OPEN = 0x00040000
NAME_SURROGATE = 0x20000000
"""The bit of a Windows reparse tag that says the reparse point names another path: a junction
(``IO_REPARSE_TAG_MOUNT_POINT``), a symbolic link, a link WSL made (``IO_REPARSE_TAG_LX_SYMLINK``). Python 3.11 has no
``is_junction``, and ``os.lstat`` opens exactly these reparse points instead of what they name."""
GONE = frozenset({errno.ENOENT, errno.ENOTDIR, errno.ELOOP})
"""A look from the root finds nothing in the folder at the path: nothing there, a file where a folder was, or a link
in the way (``O_NOFOLLOW`` refuses one with ``ELOOP``, or with ``ENOTDIR`` on macOS when a folder is asked for). Only
these make a delete; any other error says nothing about the file."""
LEADS_OUT = "a link or a junction leads out of the folder"
ROOT_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
"""The open of the folder's root for one look: a folder, never through a link put in its place."""
CANNOT_READ = "{name} ({root}) cannot be read now ({reason}): nothing is recorded until it can"
NOT_THE_FOLDER = (
    "{name} ({root}) is not the folder it watched: a drive that went away can leave its empty mount point, or the "
    "folder was replaced. Nothing is recorded until it is back; if it was replaced for good, run baton watch remove "
    '{source}, then baton watch add {source} "{root}" --project {project}'
)
KEPT = (
    "{name}: could not look at {paths} ({reason}); nothing is recorded for them until it can, and none is taken for "
    "deleted"
)
IGNORED = (
    "~$*",
    ".~lock.*#",
    "*.tmp",
    "*.swp",
    "*.swx",
    ".DS_Store",
    "desktop.ini",
    "Thumbs.db",
    "*.partial",
    "*.crdownload",
)
"""Editor temporary and lock files and the systems' folder files (R47.5); never recorded."""
LOCK_FILES = ("~$*", ".~lock.*#")
"""Of those, the lock files Office and LibreOffice keep beside an open document: evidence for who saved it."""
SEQUENCE_FILE = Path("watch") / "sequence.json"


def ignored(name: str) -> bool:
    folded = name.casefold()
    return any(fnmatch.fnmatchcase(folded, pattern.casefold()) for pattern in IGNORED)


def is_lock_file(name: str) -> bool:
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in LOCK_FILES)


def is_placeholder(facts: os.stat_result) -> bool:
    """A cloud file whose content is not on this device: macOS dataless, or Windows recall on access or on open."""
    flags = getattr(facts, "st_flags", 0) or 0
    attributes = getattr(facts, "st_file_attributes", 0) or 0
    return bool(flags & SF_DATALESS) or bool(attributes & (RECALL_ON_DATA_ACCESS | RECALL_ON_OPEN))


def is_link(facts: os.stat_result) -> bool:
    """A path that leads elsewhere: a symbolic link, or on Windows any reparse point that names another path, such as
    a junction, which ``lstat`` gives as a folder. Other reparse points, such as a OneDrive folder whose files are in
    the cloud, are the folder itself."""
    return stat.S_ISLNK(facts.st_mode) or bool((getattr(facts, "st_reparse_tag", 0) or 0) & NAME_SURROGATE)


def to_the_log(text: str) -> None:
    """A line in the watcher's log: its stderr, which the system's agent keeps in ``watch/agent.log``."""
    sys.stderr.write(f"baton watch: {text}\n")
    sys.stderr.flush()


@dataclass
class Observed:
    """One observation and the index change to keep once it is sent or buffered."""

    observation: dict[str, Any]
    _change: Callable[[], None] = field(repr=False)

    def commit(self) -> None:
        self._change()


@dataclass(frozen=True, slots=True)
class _Seen:
    """A file a hint confirmed: its wire path, absolute path, facts and what the index held for it."""

    path: str
    absolute: str
    entry: Entry
    known: Entry | None


class Observer:
    def __init__(
        self,
        folder: WatchedFolder,
        index: Index,
        *,
        evidence: Evidence,
        data: Path,
        clock: Callable[[], float] = time.time,
        placeholder: Callable[[os.stat_result], bool] = is_placeholder,
        linked: Callable[[os.stat_result], bool] = is_link,
        log: Callable[[str], None] = to_the_log,
    ) -> None:
        self.folder = folder
        self.index = index
        self.evidence = evidence
        self._data = data
        self._clock = clock
        self._placeholder = placeholder
        self._linked = linked
        self._log = log
        self._root = self._key(dos_path(os.path.realpath(folder.root)))
        self._root_prefix = self._root.rstrip("\\/") + os.sep
        self._depth = len(PurePath(os.path.normpath(folder.root)).parts)
        self._root_descriptor: int | None = None  # POSIX: the root, open for the look under way
        self._said_root: str | None = None  # what the log last said about the root, until a look records again
        self._said_kept: dict[str, str] = {}  # the files the log said it could not look at, with the reason

    # Entry points -----------------------------------------------------------------------------------------

    def hinted(self, paths: Iterable[str]) -> list[Observed]:
        """Observations for the paths the file system named, each confirmed first."""
        with self._rooted() as identity:
            if identity is None:
                return []
            seen: dict[str, _Seen] = {}
            gone: dict[str, Entry] = {}
            kept: dict[str, str] = {}
            for absolute in dict.fromkeys(paths):
                path = self._wire(absolute)
                if path is not None:
                    self._confirm(absolute, path, None, seen, gone, kept)
            if not self._same_folder(identity, seen):
                return []
            self._say_kept(kept, every=False)
            return self._settled(identity, self._observations(seen, gone))

    def sweep(self) -> list[Observed]:
        """Observations for everything that differs from the index: what events a busy or sleeping system lost. A
        folder that is not there now (a synced folder on a drive that is away), that cannot be read, or that is not
        the folder the index describes records nothing."""
        with self._rooted() as identity:
            if identity is None:
                return []
            seen: dict[str, _Seen] = {}
            kept: dict[str, str] = {}
            try:
                for absolute, holder in self._walk(self.folder.root, None):
                    path = self._wire(absolute)
                    if path is not None:
                        self._confirm(absolute, path, holder, seen, {}, kept)
            except OSError as error:  # the root itself could not be listed
                self._say_root(CANNOT_READ.format(name=self.folder.name, root=self.folder.root, reason=_reason(error)))
                return []
            if not self._same_folder(identity, seen):
                return []
            gone: dict[str, Entry] = {}
            for path in self.index.paths() - set(seen) - set(kept):
                known = self.index.get(path)
                if known is not None:
                    self._check_gone(known, gone, kept)
            self._say_kept(kept, every=True)
            return self._settled(identity, self._observations(seen, gone))

    # The root ---------------------------------------------------------------------------------------------

    @contextmanager
    def _rooted(self) -> Generator[tuple[int, int] | None]:
        """One look from the folder's root: its device and inode, or None when it cannot be opened, which is said
        once. On POSIX the root stays open for the look, and every name of the look is reached from it, so a root
        that moves or goes meanwhile cannot change what one look finds."""
        opened = self._open_root()
        if opened is None:
            yield None
            return
        descriptor, facts = opened
        self._root_descriptor = descriptor
        try:
            yield facts.st_dev, facts.st_ino
        finally:
            self._root_descriptor = None
            if descriptor is not None:
                os.close(descriptor)

    def _open_root(self) -> tuple[int | None, os.stat_result] | None:
        """The root's descriptor (None on Windows, which opens no folder) and its facts; None when it cannot be
        opened, which the log says once. A link put in the root's place is never followed."""
        descriptor: int | None = None
        try:
            if sys.platform == "win32":
                return None, os.lstat(self.folder.root)
            descriptor = os.open(self.folder.root, ROOT_FLAGS)
            return descriptor, os.fstat(descriptor)
        except OSError as error:
            if descriptor is not None:
                os.close(descriptor)
            self._say_root(CANNOT_READ.format(name=self.folder.name, root=self.folder.root, reason=_reason(error)))
            return None

    def _held_root(self) -> int:
        """The descriptor of the root the look holds open (:meth:`_rooted`)."""
        if self._root_descriptor is None:  # every look opens the root first; a look outside one cannot tell anything
            raise OSError(errno.EBADF, "the folder's root is not open", self.folder.root)
        return self._root_descriptor

    def _same_folder(self, identity: tuple[int, int], seen: dict[str, _Seen]) -> bool:
        """Whether the root is the folder the index describes: the device and inode the index keeps, or, when those
        changed, a file the index knows found unchanged (a drive plugged in again can get another device number). An
        index that knows no file takes any root. Otherwise nothing is recorded, and the log says it once."""
        saved = self.index.root()
        if saved != identity:
            unchanged = any(
                item.known is not None and item.entry.same_content_facts(item.known) for item in seen.values()
            )
            if saved is not None and not unchanged and self.index.paths():
                folder = self.folder
                self._say_root(
                    NOT_THE_FOLDER.format(
                        name=folder.name, root=folder.root, source=folder.source, project=folder.project
                    )
                )
                return False
            self.index.set_root(*identity)
        self._said_root = None
        return True

    def _settled(self, identity: tuple[int, int], found: list[Observed]) -> list[Observed]:
        """``found``, unless the root's path no longer leads to the folder the look started from: what the look found
        belongs to a folder that is not there any more, and the next look decides."""
        try:
            facts = os.lstat(self.folder.root)
        except OSError:
            return []
        return found if (facts.st_dev, facts.st_ino) == identity else []

    def _say_root(self, text: str) -> None:
        if text != self._said_root:
            self._said_root = text
            self._log(text)

    def _say_kept(self, kept: dict[str, str], *, every: bool) -> None:
        """Say the files the look could not look at, once each, one line per reason. ``every`` when ``kept`` holds
        all of them (a sweep), so a file that can be looked at again is said again if it fails once more."""
        new = {path: reason for path, reason in kept.items() if self._said_kept.get(path) != reason}
        self._said_kept = dict(kept) if every else {**self._said_kept, **kept}
        by_reason: dict[str, list[str]] = {}
        for path, reason in sorted(new.items()):
            by_reason.setdefault(reason, []).append(path)
        for reason, paths in by_reason.items():
            named = ", ".join(paths[:3]) + (f" and {len(paths) - 3} more" if len(paths) > 3 else "")
            self._log(KEPT.format(name=self.folder.name, paths=named, reason=reason))

    # Confirming hints -------------------------------------------------------------------------------------

    def _confirm(
        self,
        absolute: str,
        path: str,
        folder: int | None,
        seen: dict[str, _Seen],
        gone: dict[str, Entry],
        kept: dict[str, str],
    ) -> None:
        """Confirm ``absolute`` (the wire ``path``) before anything is recorded: a file goes to ``seen``, the files of
        a folder are confirmed in turn, and what is not in the folder any more (nothing there, a link in its place or
        in its way) goes to ``gone`` when the index held it. A look that fails otherwise puts the path in ``kept``
        with the reason. ``folder`` is the descriptor of the folder that holds it when a walk has that open, or None
        to reach it from the root."""
        try:
            with self._reach(absolute, folder) as holder:
                if self._skipped(path, absolute):
                    return
                facts = self._look(absolute, holder)
                if self._linked(facts):  # never followed, never recorded; in the place of a file or folder, a delete
                    self._gone(path, gone, kept)
                elif stat.S_ISDIR(facts.st_mode):
                    for inside, within in self._walk(absolute, holder):
                        inner = self._wire(inside)
                        if inner is not None:
                            self._confirm(inside, inner, within, seen, gone, kept)
                elif stat.S_ISREG(facts.st_mode):
                    entry = Entry(
                        path=path,
                        size=facts.st_size,
                        mtime_ns=facts.st_mtime_ns,
                        inode=facts.st_ino,
                        ctime_ns=facts.st_ctime_ns,
                        hash=None,
                        placeholder=self._placeholder(facts),
                    )
                    seen[path] = _Seen(path, absolute, entry, self.index.get(path))
        except OSError as error:
            if error.errno in GONE:  # nothing there, or not in the folder any more: what the index held there is gone
                self._gone(path, gone, kept)
            else:  # no permission, an input/output error: nothing is known about it
                kept[path] = _reason(error)

    def _gone(self, path: str, gone: dict[str, Entry], kept: dict[str, str]) -> None:
        """What the index holds at ``path`` or under it that is no longer in the folder: a delete each."""
        for known in [self.index.get(path), *self.index.under(path)]:
            if known is not None:
                self._check_gone(known, gone, kept)

    def _check_gone(self, known: Entry, gone: dict[str, Entry], kept: dict[str, str]) -> None:
        """``known`` goes to ``gone`` when the folder has it no more, and to ``kept`` when the look cannot tell."""
        try:
            present = self._present(known.path)
        except OSError as error:
            kept[known.path] = _reason(error)
            return
        if not present:
            gone[known.path] = known

    def _skipped(self, path: str, absolute: str) -> bool:
        """Ignored names (a lock file noted as evidence first), and anything inside a git repository."""
        parts = path.split("/")
        name = parts[-1]
        if is_lock_file(name):
            self.evidence.saw_lock(os.path.dirname(absolute), name, self._clock())
        if any(ignored(part) for part in parts) or ".git" in parts:
            return True
        folder = self.folder.root
        for part in parts[:-1]:
            folder = os.path.join(folder, part)
            if os.path.lexists(os.path.join(folder, ".git")):
                return True
        return False

    def _walk(self, top: str, holder: int | None) -> Iterator[tuple[str, int | None]]:
        """Every file under the folder ``top``, with the descriptor of the folder that holds it (None on Windows),
        never entering a link, a junction, an ignored folder or a repository. ``holder`` is the descriptor of the
        folder that holds ``top`` (from :meth:`_reach`), or None when ``top`` is the root.

        On POSIX ``os.fwalk`` opens each folder once, relative to the one above it (the root the look holds open,
        for the root), and enters no folder whose open is not the one it listed, so a folder swapped for a link
        meanwhile is never entered; each file is then looked at in its folder's descriptor. Non-files come too: the
        look tells them apart. ``OSError`` when ``top`` itself cannot be listed; a folder inside that cannot be is
        skipped, and its files are left to the look at what the index holds."""
        if sys.platform == "win32":
            yield from ((path, None) for path in self._scan(top))
            return
        if holder is None:
            start, base, descriptor = ".", top, self._held_root()
        else:
            start, base, descriptor = self._names(top)[-1], os.path.dirname(top), holder
        for folder, names, files, inner in os.fwalk(start, dir_fd=descriptor, follow_symlinks=False):
            if ".git" in names or ".git" in files:
                names.clear()  # a repository: left to the hooks
                continue
            names[:] = [name for name in names if not ignored(name) and not self._linked_in(inner, name)]
            where = os.path.normpath(os.path.join(base, folder))
            for name in files:
                if not ignored(name):
                    yield os.path.join(where, name), inner

    def _linked_in(self, holder: int, name: str) -> bool:
        """Whether ``name`` in the folder ``holder`` leads elsewhere; a name that cannot be looked at is not entered."""
        try:
            return self._linked(os.stat(name, dir_fd=holder, follow_symlinks=False))
        except OSError:
            return True

    def _scan(self, top: str) -> Iterator[str]:
        """Windows: every regular file under ``top``, without following links or junctions or entering ignored
        folders or repositories. ``OSError`` when ``top`` cannot be listed; a folder inside that cannot be is
        skipped."""
        entries = list(os.scandir(top))
        if any(entry.name == ".git" for entry in entries):
            return
        for entry in entries:
            if ignored(entry.name):
                continue
            try:
                if entry.is_dir(follow_symlinks=False):  # true for a junction too, which Windows gives as a folder
                    if not self._linked(entry.stat(follow_symlinks=False)):
                        yield from self._scan(entry.path)
                elif entry.is_file(follow_symlinks=False):
                    yield entry.path
            except OSError:
                continue

    # Turning facts into observations ----------------------------------------------------------------------

    def _observations(self, seen: dict[str, _Seen], gone: dict[str, Entry]) -> list[Observed]:
        found: list[Observed] = []
        unclaimed_gone = dict(gone)
        for item in seen.values():
            if item.known is None:
                moved = next(
                    (
                        old
                        for old in unclaimed_gone.values()
                        if old.inode == item.entry.inode and old.size == item.entry.size and item.entry.inode
                    ),
                    None,
                )
                if moved is not None:
                    del unclaimed_gone[moved.path]
                    observed = self._content("renamed", item, previous=moved)
                else:
                    observed = self._content("created", item)
            elif item.entry.same_content_facts(item.known) and item.entry.placeholder == item.known.placeholder:
                if item.entry.ctime_ns == item.known.ctime_ns:
                    continue
                observed = self._metadata(item)
            else:
                observed = self._content("saved", item)
            if observed is not None:
                found.append(observed)
        for old in unclaimed_gone.values():
            found.append(self._deleted(old))
        return found

    def _content(self, event: str, item: _Seen, *, previous: Entry | None = None) -> Observed | None:
        entry = item.entry
        observation: dict[str, Any] = {"event": event, "path": item.path, "size": entry.size}
        if previous is not None:
            observation["from_path"] = previous.path
        content_hash: str | None = None
        if entry.placeholder:
            observation["placeholder"] = True
            signal, session = "sync_client", None
        else:
            if MIN_HASH_BYTES <= entry.size <= MAX_HASH_BYTES:
                if previous is not None and previous.hash and previous.same_content_facts(entry):
                    content_hash = previous.hash
                else:
                    content_hash = self._hash(item.absolute, entry)
                    if content_hash is None:
                        return None  # it changed while it was read: the next event or sweep records it
                observation["content_hash"] = content_hash
            signal, session = self.evidence.attribute(self.folder, item.path, item.absolute, self._clock())
        kept = replace(entry, hash=content_hash)

        def change() -> None:
            if previous is not None:
                self.index.delete(previous.path)
            self.index.put(kept)

        return self._observed(observation, signal, session, change)

    def _metadata(self, item: _Seen) -> Observed:
        known = item.known
        kept = replace(item.entry, hash=known.hash if known else None)
        observation: dict[str, Any] = {"event": "metadata_changed", "path": item.path, "size": item.entry.size}
        if item.entry.placeholder:
            observation["placeholder"] = True
        return self._observed(observation, "sync_client", None, lambda: self.index.put(kept))

    def _deleted(self, old: Entry) -> Observed:
        observation: dict[str, Any] = {"event": "deleted", "path": old.path}
        signal, session = self.evidence.attribute(self.folder, old.path, self._absolute(old.path), self._clock())
        return self._observed(observation, signal, session, lambda: self.index.delete(old.path))

    def _observed(
        self, observation: dict[str, Any], signal: str, session: str | None, change: Callable[[], None]
    ) -> Observed:
        now = self._clock()
        observation.update(
            client_seq=next_sequence(self._data, now),
            source=self.folder.source,
            signal=signal,
            client_time=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        )
        if session is not None:
            observation["session"] = session
        return Observed(observation, change)

    # Paths ------------------------------------------------------------------------------------------------

    def _wire(self, absolute: str) -> str | None:
        return to_wire_path(self.folder.root, absolute, case_insensitive=self.folder.case_insensitive)

    @contextmanager
    def _reach(self, absolute: str, folder: int | None = None) -> Generator[int | None]:
        """The folder that holds ``absolute``, reached without following a link; ``OSError`` with an errno of
        ``GONE`` when the path is not in the folder. A wire path is only text, so a linked folder inside would
        otherwise lead outside unnoticed.

        On POSIX it yields that folder's descriptor, opened one name at a time with ``O_NOFOLLOW`` from the root the
        look holds open, for :meth:`_look` and :meth:`_open` to use at once: a folder swapped for a link after this
        cannot change what they find. ``folder`` is that descriptor when a walk holds it open already. On Windows it
        yields None once the parent's real path is the root or under it (:meth:`_confined`).
        """
        if folder is not None:
            yield folder
            return
        if sys.platform == "win32":
            if not self._confined(absolute):
                raise OSError(errno.ELOOP, LEADS_OUT, absolute)
            yield None
            return
        descriptor, opened = self._held_root(), None
        try:
            for name in self._names(absolute)[:-1]:
                inner = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
                if opened is not None:
                    os.close(opened)
                descriptor = opened = inner
            yield descriptor
        finally:
            if opened is not None:  # the root stays open for the rest of the look
                os.close(opened)

    def _look(self, absolute: str, holder: int | None) -> os.stat_result:
        """``lstat`` of ``absolute`` in the folder :meth:`_reach` gave."""
        if holder is None:
            if sys.platform == "win32":
                return self._windows_look(absolute)
            return os.lstat(absolute)
        return os.stat(self._names(absolute)[-1], dir_fd=holder, follow_symlinks=False)

    def _windows_look(self, absolute: str) -> os.stat_result:
        """``lstat`` of ``absolute`` that is the folder's own file (Windows has no ``openat``): a handle opened on the
        path itself, a reparse point not followed and only its attributes read, so a cloud file is never recalled;
        the handle's final path must be in the folder, and ``lstat``'s facts count only when they are that same file
        (volume and file id). A junction swapped in after the parent's check, or after the handle's, gives nothing."""
        if sys.platform != "win32":
            raise OSError(errno.ENOSYS, "the Windows look runs on Windows", absolute)
        descriptor = open_attributes(absolute)
        try:
            if not self._inside(dos_path(final_path(descriptor))):
                raise OSError(errno.ELOOP, LEADS_OUT, absolute)
            facts = os.lstat(absolute)
            held = os.fstat(descriptor)
        finally:
            os.close(descriptor)
        if facts.st_ino == 0:  # lstat could not open the file and read its id: what it found cannot be told apart
            raise OSError(errno.EBUSY, "the file could not be looked at by its id", absolute)
        if (facts.st_dev, facts.st_ino) != (held.st_dev, held.st_ino):
            raise OSError(errno.ELOOP, LEADS_OUT, absolute)
        return facts

    def _open(self, absolute: str) -> int:
        """A descriptor to read the file at ``absolute``, which is still in the folder; ``OSError`` otherwise.

        On POSIX it opens the file in the folder :meth:`_reach` gives, with ``O_NOFOLLOW``, and ``O_NONBLOCK``, so a
        named pipe put in the file's place never makes the watcher wait for a writer. On Windows it checks the open
        handle's final path against the folder's real root before anything is read."""
        if sys.platform == "win32":
            descriptor = os.open(absolute, os.O_RDONLY | os.O_BINARY)
            try:
                if not self._inside(dos_path(final_path(descriptor))):
                    raise OSError(errno.ELOOP, LEADS_OUT, absolute)
            except BaseException:
                os.close(descriptor)
                raise
            return descriptor
        with self._reach(absolute) as holder:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            return os.open(self._names(absolute)[-1], flags, dir_fd=holder)

    def _hash(self, absolute: str, entry: Entry) -> str | None:
        """The file's git blob hash, read from the folder itself (:func:`blob_hash`); None when it cannot be opened
        there: gone, a link in its way, or not readable."""
        try:
            descriptor = self._open(absolute)
        except OSError:
            return None
        return blob_hash(descriptor, entry)

    def _names(self, absolute: str) -> tuple[str, ...]:
        """The names of ``absolute`` below the folder's root, as the disk spells them (a wire path is NFC)."""
        return PurePath(os.path.normpath(absolute)).parts[self._depth :]

    def _confined(self, absolute: str) -> bool:
        """Whether ``absolute`` is really in the folder: its parent, every link resolved, is the folder's real root
        or under it (Windows). Checked for each file and never kept: a folder can become a junction between two of
        its files, and the look that follows goes by path."""
        return self._inside(dos_path(os.path.realpath(os.path.dirname(absolute))))

    def _inside(self, real: str) -> bool:
        """Whether the real path ``real`` is the folder's real root or under it."""
        key = self._key(real)
        return key == self._root or key.startswith(self._root_prefix)

    def _present(self, path: str) -> bool:
        """Whether the file the index knows as ``path`` is still in the folder: reached through no link, and no link
        itself (what a link leads to is never the folder's). ``OSError`` when the look cannot tell: an error other
        than those of :data:`GONE`, such as no permission."""
        absolute = self._absolute(path)
        try:
            with self._reach(absolute) as holder:
                facts = self._look(absolute, holder)
        except OSError as error:
            if error.errno in GONE:
                return False
            raise
        return not self._linked(facts)

    def _key(self, absolute: str) -> str:
        return absolute.casefold() if self.folder.case_insensitive else os.path.normcase(absolute)

    def _absolute(self, path: str) -> str:
        return os.path.join(self.folder.root, *path.split("/"))


def blob_hash(descriptor: int, entry: Entry) -> str | None:
    """The git blob form SHA-256 of the open file ``descriptor``, streamed, which it closes; None when it is not the
    file ``entry`` describes (its size, modification time and inode), changed while it was read, or cannot be read."""
    digest = hashlib.sha256(b"blob %d\0" % entry.size)
    try:
        before = os.fstat(descriptor)
        if (before.st_size, before.st_mtime_ns, before.st_ino) != (entry.size, entry.mtime_ns, entry.inode):
            return None
        read = 0
        while chunk := os.read(descriptor, CHUNK):
            digest.update(chunk)
            read += len(chunk)
        after = os.fstat(descriptor)
    except OSError:
        return None
    finally:
        os.close(descriptor)
    if read != entry.size or (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
        return None
    return digest.hexdigest()


def next_sequence(data: Path, now: float) -> int:
    """The device's next ``client_seq`` for watch observations: one counter for every folder, kept across runs.

    Without a counter (a new data folder, or one the member reset while the device and its token stayed) it starts at
    ``now`` in milliseconds: above every number sent before, unless the device sent more than one observation a
    millisecond since then, which its batches of 500 every 2 seconds never do."""
    path = data / SEQUENCE_FILE
    with FileLock(path.with_name(".sequence.lock")):
        stored = read_json(path) or {}
        last = stored.get("last")
        number = last + 1 if isinstance(last, int) and last >= 1 else max(int(now * 1000), 1)
        write_json(path, {"last": number})
        return number


def dos_path(final: str) -> str:
    """``final`` as Windows spells it without the long path prefix ``GetFinalPathNameByHandleW`` adds:
    ``\\\\?\\C:\\…`` is ``C:\\…``, and ``\\\\?\\UNC\\server\\share\\…`` is ``\\\\server\\share\\…``.
    Other paths are kept."""
    if final.startswith("\\\\?\\UNC\\"):
        return "\\\\" + final[len("\\\\?\\UNC\\") :]
    if final.startswith("\\\\?\\"):
        return final[len("\\\\?\\") :]
    return final


def _reason(error: OSError) -> str:
    """What the system said, for the log: ``Permission denied``, never the path again."""
    return error.strerror or str(error)


if sys.platform == "win32":
    import ctypes
    import functools
    import msvcrt
    from ctypes import wintypes

    _FILE_READ_ATTRIBUTES = 0x80
    _SHARE_ALL = 0x1 | 0x2 | 0x4  # FILE_SHARE_READ, FILE_SHARE_WRITE, FILE_SHARE_DELETE
    _OPEN_EXISTING = 3
    _OPEN_ITSELF = 0x00200000 | 0x02000000  # FILE_FLAG_OPEN_REPARSE_POINT, FILE_FLAG_BACKUP_SEMANTICS (a folder too)

    @functools.cache
    def _create_file_function() -> Any:
        function = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
        function.argtypes = (
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        )
        function.restype = wintypes.HANDLE
        return function

    def open_attributes(path: str) -> int:
        """A descriptor on ``path`` itself that reads only its attributes: a reparse point is opened, never what it
        names, and a cloud file is not recalled. ``OSError`` with the system's error when it cannot be opened."""
        handle = _create_file_function()(
            path, _FILE_READ_ATTRIBUTES, _SHARE_ALL, None, _OPEN_EXISTING, _OPEN_ITSELF, None
        )
        if handle is None or handle == wintypes.HANDLE(-1).value:  # INVALID_HANDLE_VALUE
            raise ctypes.WinError(ctypes.get_last_error())
        return msvcrt.open_osfhandle(handle, os.O_RDONLY)

    @functools.cache
    def _final_path_function() -> Any:
        function = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
        function.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
        function.restype = wintypes.DWORD
        return function

    def final_path(descriptor: int) -> str:
        """The path of the open file ``descriptor`` with every link and junction resolved, as Windows names it
        (``GetFinalPathNameByHandleW``, normalized, with the drive letter): ``OSError`` when Windows cannot say."""
        handle = msvcrt.get_osfhandle(descriptor)
        size = 512
        while True:
            buffer = ctypes.create_unicode_buffer(size)
            length = _final_path_function()(handle, buffer, size, 0)  # FILE_NAME_NORMALIZED | VOLUME_NAME_DOS
            if length == 0:
                raise ctypes.WinError(ctypes.get_last_error())
            if length < size:
                return buffer.value
            size = length  # the buffer it needs, its final null counted
