"""The data directory and the small private files the hook path keeps there.

The data directory is the platform's user (not roaming) state directory, as ``platformdirs.user_state_dir`` gives
it, computed here without importing ``platformdirs`` so that a hook starts fast (ADR 0022 point 8): macOS
``~/Library/Application Support/firefly-baton``, Windows ``%LOCALAPPDATA%\\firefly-baton``, Linux
``$XDG_STATE_HOME/firefly-baton``. ``BATON_DATA_DIR`` overrides it (tests, harnesses, several profiles). It is
user-only: ``0700`` on POSIX; on Windows the profile's ACL already limits it to the user (C-DX-09).
"""

from __future__ import annotations

import contextlib
import json
import os
import stat
import sys
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from types import TracebackType
from typing import ClassVar, cast

APP = "firefly-baton"


def data_dir(environment: Mapping[str, str]) -> Path:
    override = environment.get("BATON_DATA_DIR")
    if override:
        return Path(override)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP
    if sys.platform == "win32":
        local = environment.get("LOCALAPPDATA")
        return (Path(local) if local else Path.home() / "AppData" / "Local") / APP
    state = environment.get("XDG_STATE_HOME", "").strip()
    base = Path(state) if state and Path(state).is_absolute() else Path.home() / ".local" / "state"
    return base / APP


def ensure_private_dir(path: Path) -> Path:
    """Create ``path`` and its parents; make it user-only on POSIX, also when it already existed."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        # 0o700 is owner-only, the private state folder's intended mode: reviewed, no finding. Never widen it.
        # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions
        os.chmod(path, 0o700)
    return path


def read_json(path: Path) -> dict[str, object] | None:
    """The JSON object in ``path``; None when the file is missing, unreadable, corrupt or not an object."""
    try:
        data: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return {str(key): value for key, value in cast(dict[object, object], data).items()}


def write_json(path: Path, data: Mapping[str, object]) -> None:
    """Replace ``path`` atomically with ``data``, user-only, so that a crash never leaves half a file."""
    ensure_private_dir(path.parent)
    # A name of this process and thread alone, created exclusively and user-only (what tempfile.mkstemp does, without
    # the import a hook pays for on every start).
    temporary = path.parent / f".{path.name}.{os.getpid()}.{threading.get_ident()}.{time.monotonic_ns()}"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, separators=(",", ":"))
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


def replace_member_file(path: Path, text: str) -> None:
    """Replace a file the member owns (a host's settings, Codex's ``config.toml``) atomically with ``text``.

    A link stays a link: the file it names is the one replaced, as a dotfiles folder expects. The new content is
    written under a name of this process alone, created exclusively, never through a link planted there, and with
    the file's own mode from the start (user-only for a new file, as these files can hold the member's secrets).
    """
    target = path.resolve() if path.is_symlink() else path
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = stat.S_IMODE(target.stat().st_mode)
    except FileNotFoundError:
        mode = 0o600
    temporary = target.parent / f".{target.name}.{os.getpid()}.{threading.get_ident()}.{time.monotonic_ns()}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    descriptor = os.open(temporary, flags, mode & 0o600)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            if os.name == "posix":
                os.fchmod(handle.fileno(), mode)  # the member's own mode, whatever the umask
            handle.write(text.encode("utf-8"))
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


class FileLock:
    """An exclusive lock on a lock file, between processes and between threads of one process.

    Held only around a read-modify-write of a small file, never across a hook's network call. The header helper's
    lock is the one held across a session start, so that runs at once start one session.
    """

    _thread_locks: ClassVar[dict[str, threading.Lock]] = {}
    _guard: ClassVar[threading.Lock] = threading.Lock()

    def __init__(self, path: Path, *, timeout: float = 5.0) -> None:
        self._path = path
        self._timeout = timeout
        self._handle: int | None = None
        with FileLock._guard:
            self._thread_lock = FileLock._thread_locks.setdefault(str(path), threading.Lock())

    def __enter__(self) -> FileLock:
        if not self._thread_lock.acquire(timeout=self._timeout):
            raise TimeoutError(f"{self._path} stayed locked")
        try:
            ensure_private_dir(self._path.parent)
            # Never through a link: a link planted in the data directory cannot redirect the lock elsewhere.
            self._handle = os.open(self._path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
            _lock(self._handle, self._timeout)
        except BaseException:
            self._release()
            raise
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self._release()

    def _release(self) -> None:
        if self._handle is not None:
            with contextlib.suppress(OSError):
                _unlock(self._handle)
            os.close(self._handle)
            self._handle = None
        self._thread_lock.release()


if sys.platform == "win32":
    import msvcrt

    def _lock(handle: int, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while True:
            try:
                os.lseek(handle, 0, os.SEEK_SET)
                msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("lock file stayed locked") from None
                time.sleep(0.01)

    def _unlock(handle: int) -> None:
        os.lseek(handle, 0, os.SEEK_SET)
        msvcrt.locking(handle, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock(handle: int, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("lock file stayed locked") from None
                time.sleep(0.005)

    def _unlock(handle: int) -> None:
        fcntl.flock(handle, fcntl.LOCK_UN)
