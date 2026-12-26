"""``baton watch run``: the watcher's loop (ADR 0039, R47).

One process per device (the run lock). It sweeps every mapped folder once at the start (what changed while nobody
watched), then watches the folders it can watch natively through ``watchfiles`` (Rust ``notify``: FSEvents,
ReadDirectoryChangesW, inotify; debounced 1.6 s) and sweeps the others every 5 minutes. Every second it sends what is
queued (at most a batch every 2 seconds), sweeps 5 minutes after the last sweep ended, sweeps again after the device
wakes from sleep (a tick that comes a minute late; the loop's own work, a long sweep among it, never counts), and
starts over when ``baton watch add`` or ``remove`` changed the folders. With no folder mapped yet it waits for one, so
``baton watch install`` may come first.

Without a console (``pythonw.exe``, which the Windows agent starts) the process has no stdout or stderr: its output
goes to ``watch/agent.log`` in the data folder, the log the macOS agent writes too. The agent (``--agent``) ends as
done when it cannot watch until something changes (another watcher runs, watchfiles is missing), so the system does
not start it again every 30 seconds.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any, TextIO

from baton_cli.context import DONE, CommandError, Context
from baton_cli.hook.files import FileLock, ensure_private_dir, read_json, write_json
from baton_cli.installation import INSTALL_AGAIN
from baton_cli.watch import folders as mapping
from baton_cli.watch.agent import AGENT_LOG
from baton_cli.watch.evidence import Evidence
from baton_cli.watch.folders import WatchedFolder
from baton_cli.watch.index import Index
from baton_cli.watch.limits import Mode, decide
from baton_cli.watch.observe import Observer
from baton_cli.watch.wire import STATUS_FILE, Sender

WATCH_EXTRA = (
    f"baton watch needs watchfiles, which every install of the release includes: {INSTALL_AGAIN}, then run the "
    "command again"
)
ALREADY_RUNNING = "baton watch already runs on this device: baton watch status shows it"
TICK_SECONDS = 1.0
SWEEP_SECONDS = 300.0
WAKE_SECONDS = 60.0
DEBOUNCE_MS = 1600
Changes = Callable[[list[str], threading.Event], Iterator[set[tuple[Any, str]]]]


class CannotWatchError(CommandError):
    """The watcher cannot start, and starting it again changes nothing until the member acts."""


def require_watchfiles() -> Any:
    try:
        import watchfiles
    except ImportError as error:
        raise CannotWatchError(WATCH_EXTRA) from error
    return watchfiles


def native_changes(roots: list[str], stop: threading.Event) -> Iterator[set[tuple[Any, str]]]:
    """The file system's hints for ``roots``, and an empty set every second without any (the loop's tick)."""
    if not roots:
        while not stop.wait(TICK_SECONDS):
            yield set()
        return
    watchfiles = require_watchfiles()
    yield from watchfiles.watch(
        *roots,
        watch_filter=None,  # the observer decides what is ignored, and keeps lock files as evidence
        debounce=DEBOUNCE_MS,
        rust_timeout=int(TICK_SECONDS * 1000),
        yield_on_timeout=True,
        stop_event=stop,
        raise_interrupt=True,
        ignore_permission_denied=True,
    )


class Watcher:
    def __init__(
        self,
        context: Context,
        *,
        changes: Changes = native_changes,
        notify: Callable[[str], None] | None = None,
        clock: Callable[[], float] = time.time,
        stop: threading.Event | None = None,
        decide_mode: Callable[[str], Mode] = decide,
    ) -> None:
        self.context = context
        self.data = context.data
        self._changes = changes
        self._clock = clock
        self.stop = stop or threading.Event()
        self._decide = decide_mode
        if notify is None:
            from baton_cli.watch.notify import Notifier

            notify = Notifier()
        self._notify = notify

    def run(self) -> int:
        try:
            with FileLock(self.data / "watch" / ".run.lock", timeout=0.5):
                while not self.stop.is_set():
                    self._watch_until_the_folders_change()
        except TimeoutError as error:
            raise CannotWatchError(ALREADY_RUNNING) from error
        return 0

    def _watch_until_the_folders_change(self) -> None:
        folders = mapping.load(self.data)
        stamp = _stamp(mapping.folders_path(self.data))
        observers = {
            source: Observer(
                folder,
                Index.open(self.data, source),
                evidence=Evidence(self.data, folder.origin),
                data=self.data,
                clock=self._clock,
            )
            for source, folder in folders.items()
        }
        senders: dict[str, Sender] = {}
        for folder in folders.values():
            if folder.origin not in senders:
                senders[folder.origin] = Sender(
                    self.data,
                    folder.origin,
                    folder.organization,
                    environment=self.context.environment,
                    notify=self._notify,
                    clock=self._clock,
                )
        modes = {source: self._decide(folder.root) for source, folder in folders.items()}
        self._write_status(folders, modes)
        native = [folders[source].root for source, mode in modes.items() if mode.mode == "native"]
        try:
            self._sweep(folders, observers, senders)
            last_sweep = last_tick = self._clock()
            ready = False
            for batch in self._changes(native, self.stop):
                now = self._clock()
                if not ready:  # the first tick: the system's watch is set up
                    ready = True
                    self._mark_watching(now)
                if batch:
                    self._hinted(folders, observers, senders, (path for _, path in batch))
                if now - last_sweep >= SWEEP_SECONDS or now - last_tick >= WAKE_SECONDS:
                    self._sweep(folders, observers, senders)
                    last_sweep = self._clock()  # the next one 5 minutes after this one ended, however long it took
                for sender in senders.values():
                    sender.flush()
                last_tick = self._clock()  # a late tick is time spent waiting for the system, never this pass's work
                if self.stop.is_set() or _stamp(mapping.folders_path(self.data)) != stamp:
                    return
        finally:
            for observer in observers.values():
                observer.index.close()

    # Steps ------------------------------------------------------------------------------------------------

    def _hinted(
        self,
        folders: dict[str, WatchedFolder],
        observers: dict[str, Observer],
        senders: dict[str, Sender],
        paths: Iterable[str],
    ) -> None:
        by_folder: dict[str, list[str]] = {}
        roots = sorted(folders.values(), key=lambda folder: len(folder.root), reverse=True)
        for path in paths:
            folder = next((f for f in roots if _inside(path, f.root)), None)
            if folder is not None:
                by_folder.setdefault(folder.source, []).append(path)
        for source, hinted in by_folder.items():
            senders[folders[source].origin].submit(observers[source].hinted(hinted))

    def _sweep(
        self, folders: dict[str, WatchedFolder], observers: dict[str, Observer], senders: dict[str, Sender]
    ) -> None:
        for source, folder in folders.items():  # a folder away or in another folder's place records nothing
            senders[folder.origin].submit(observers[source].sweep())

    def _mark_watching(self, now: float) -> None:
        status = read_json(self.data / STATUS_FILE) or {}
        status["watching_since"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
        write_json(self.data / STATUS_FILE, status)

    def _write_status(self, folders: dict[str, WatchedFolder], modes: dict[str, Mode]) -> None:
        status = read_json(self.data / STATUS_FILE) or {}
        status.pop("watching_since", None)
        status.update(
            pid=os.getpid(),
            started_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self._clock())),
            modes={
                source: {
                    "mode": mode.mode,
                    "reason": mode.reason,
                    "directories": mode.directories,
                    "limit": mode.limit,
                    "in_use": mode.in_use,
                }
                for source, mode in modes.items()
            },
        )
        write_json(self.data / STATUS_FILE, status)


def run(context: Context, *, agent: bool = False) -> int:
    """``baton watch run``; ``agent`` when the system's agent runs it, which ends as done when it cannot start."""
    log_without_a_console(context)
    try:
        require_watchfiles()
        context.warn(f"baton watch: watching the folders of {mapping.folders_path(context.data)}; Ctrl-C stops it")
        return Watcher(context).run()
    except CannotWatchError as error:
        if not agent:
            raise
        # launchd's KeepAlive and systemd's Restart=on-failure would start it again every 30 seconds, to no end.
        context.warn(f"baton: {error}; the agent starts again at the next sign-in, or with baton watch install")
        return DONE


def log_without_a_console(context: Context) -> TextIO | None:
    """Under ``pythonw.exe`` the process has no stdout and no stderr (both None): send them, and the command's own
    streams, to ``watch/agent.log`` in the data folder. The log, or None when there is a console."""
    if not (_missing(sys.stdout) or _missing(sys.stderr)):
        return None
    path = context.data / AGENT_LOG
    ensure_private_dir(path.parent)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    log = os.fdopen(descriptor, "a", encoding="utf-8", errors="replace", buffering=1)  # a line at a time
    if _missing(sys.stdout):
        sys.stdout = log
    if _missing(sys.stderr):
        sys.stderr = log
    if _missing(context.out):
        context.out = log
    if _missing(context.err):
        context.err = log
    return log


def _missing(stream: object) -> bool:
    return stream is None


def _inside(path: str, root: str) -> bool:
    normalized, base = os.path.normcase(path), os.path.normcase(root)
    return normalized == base or normalized.startswith(base.rstrip("\\/") + os.sep)


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        facts = path.stat()
    except OSError:
        return None
    return facts.st_mtime_ns, facts.st_size
