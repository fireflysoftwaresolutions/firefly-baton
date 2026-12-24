"""``baton watch run``: from a save to baton and back to the editor's desktop (R47.2, R47.3; AC-219, AC-203).

Against the contract-checked server. Some tests drive the loop with given hints and a clock of their own; one watches a
real folder through ``watchfiles`` and the system's own events, and must see the conflict's notification within 10
seconds of the save.
"""

from __future__ import annotations

import itertools
import os
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from baton_cli_testing.cli import ORG, PROJECT, signed_in
from baton_cli_testing.contract import ApiServer

from baton_cli.cli import run as baton
from baton_cli.context import CommandError, Context
from baton_cli.hook.files import FileLock, read_json
from baton_cli.watch import folders
from baton_cli.watch.folders import WatchedFolder
from baton_cli.watch.limits import Mode
from baton_cli.watch.notify import Notifier
from baton_cli.watch.observe import Observer
from baton_cli.watch.runner import ALREADY_RUNNING, Watcher
from baton_cli.watch.wire import STATUS_FILE, UNCOORDINATED_TEXT

SOURCE = "src_01jfb0q4z6x8n2m4k6h8g0f2d4"
CLAIM = "clm_01jfb0q4z6x8n2m4k6h8g0f2d4"
NOTICE = "Ana Ruiz holds pricing/eu.xlsx (exclusive claim) in Marketing share: your save is recorded as a conflict."
CONTENT = b"Region,Price\nDE,1490\nFR,1520\nIT,1460\nES,1435\n# reviewed with the survey weighting\n"
NOW = 1_800_000_000.0
SWEEP_TAKES = 70.0


class Clock:
    def __init__(self) -> None:
        self.value = NOW

    def __call__(self) -> float:
        return self.value


class Desktop:
    def __init__(self) -> None:
        self.texts: list[str] = []
        self.shown = threading.Event()

    def __call__(self, text: str) -> None:
        self.texts.append(text)
        if text == NOTICE:
            self.shown.set()


def _mapped(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> tuple[Context, Path]:
    baton = signed_in(sandbox, api.origin, tmp_path)
    share = tmp_path / "OneDrive - Acme" / "Marketing"
    (share / "pricing").mkdir(parents=True)
    folders.save(baton.data, WatchedFolder(SOURCE, os.path.realpath(share), PROJECT, "Marketing share", api.origin,
                                           ORG, False))  # fmt: skip
    return Context(dict(baton.env), cwd=str(tmp_path)), share


def _answer_with_a_conflict(api: ApiServer) -> None:
    def answer(recorded: Any) -> Any:
        conflicts = [
            {"client_seq": o["client_seq"], "path": o["path"], "notification": NOTICE,
             "conflict": {"claim": CLAIM, "mode": "exclusive", "holder": {"member": None, "your_other_session": False}}}
            for o in recorded.body["observations"] if o["path"] == "pricing/eu.xlsx"
        ]  # fmt: skip
        return {"accepted": len(recorded.body["observations"]), "duplicates": 0, "conflicts": conflicts, "ignored": []}

    original = api.route

    def route(recorded: Any) -> Any:
        if recorded.path == "/v1/watch/events":
            api.answer("postWatchEvents", answer(recorded))
        return original(recorded)

    api.route = route


def test_a_hinted_save_reaches_baton_and_its_conflict_reaches_the_desktop(
    sandbox: dict[str, str], api: ApiServer, tmp_path: Path
) -> None:
    context, share = _mapped(sandbox, api, tmp_path)
    _answer_with_a_conflict(api)
    desktop = Desktop()
    saved = share / "pricing" / "eu.xlsx"

    def changes(roots: list[str], stop: threading.Event) -> Iterator[set[tuple[Any, str]]]:
        assert roots == [os.path.realpath(share)]
        yield set()  # the start's sweep found an empty folder
        saved.write_bytes(CONTENT)
        yield {(2, str(saved))}
        stop.set()
        yield set()

    Watcher(context, changes=changes, notify=desktop, decide_mode=lambda root: Mode("native")).run()

    observations = [o for call in api.calls("postWatchEvents") for o in call.body["observations"]]
    assert [(o["event"], o["path"], o["signal"]) for o in observations] == [
        ("created", "pricing/eu.xlsx", "unattributed")
    ]
    assert desktop.texts == [NOTICE]
    assert saved.read_bytes() == CONTENT  # baton never changes the file


def test_the_start_sweeps_what_changed_while_nobody_watched(
    sandbox: dict[str, str], api: ApiServer, tmp_path: Path
) -> None:
    context, share = _mapped(sandbox, api, tmp_path)
    (share / "pricing" / "de.xlsx").write_bytes(CONTENT)
    _answer_with_a_conflict(api)

    def changes(roots: list[str], stop: threading.Event) -> Iterator[set[tuple[Any, str]]]:
        stop.set()
        yield set()

    Watcher(
        context, changes=changes, notify=Desktop(), decide_mode=lambda root: Mode("polling", "a network share (smbfs)")
    ).run()

    (call,) = api.calls("postWatchEvents")
    assert [o["path"] for o in call.body["observations"]] == ["pricing/de.xlsx"]


def test_a_second_watcher_on_the_device_is_refused(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> None:
    context, _ = _mapped(sandbox, api, tmp_path)

    with FileLock(context.data / "watch" / ".run.lock"), pytest.raises(CommandError) as raised:
        Watcher(context, changes=lambda roots, stop: iter(()), notify=Desktop()).run()

    assert str(raised.value) == ALREADY_RUNNING


def _a_large_folder(monkeypatch: pytest.MonkeyPatch, clock: Clock) -> list[float]:
    """Every sweep really walks the folder and then takes 70 seconds of the clock, as on a folder of many thousand
    files; the times the sweeps started."""
    started: list[float] = []
    walk = Observer.sweep

    def slow(observer: Observer) -> list[Any]:
        started.append(clock.value)
        found = walk(observer)
        clock.value += SWEEP_TAKES
        return found

    monkeypatch.setattr(Observer, "sweep", slow)
    return started


def _sent(api: ApiServer) -> list[tuple[str, str]]:
    return [(o["event"], o["path"]) for call in api.calls("postWatchEvents") for o in call.body["observations"]]


def test_waking_from_sleep_sweeps_once_even_when_a_sweep_takes_70_seconds(
    sandbox: dict[str, str], api: ApiServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tick a minute late means the device slept, and events were lost meanwhile; a long sweep is no sleep."""
    context, share = _mapped(sandbox, api, tmp_path)
    _answer_with_a_conflict(api)
    clock = Clock()
    sweeps = _a_large_folder(monkeypatch, clock)

    def changes(roots: list[str], stop: threading.Event) -> Iterator[set[tuple[Any, str]]]:
        for tick in range(10):  # ten idle ticks, one second apart
            if tick == 3:  # the lid closes; a sync client writes a file meanwhile, and nobody hears of it
                (share / "pricing" / "de.xlsx").write_bytes(CONTENT)
                clock.value += 120.0
            else:
                clock.value += 1.0
            yield set()
        stop.set()
        yield set()

    Watcher(context, changes=changes, notify=Desktop(), clock=clock, decide_mode=lambda root: Mode("native")).run()

    assert sweeps == [NOW, NOW + SWEEP_TAKES + 3 + 120]  # at the start, and once at the first tick after the wake
    assert _sent(api) == [("created", "pricing/de.xlsx")]


def test_a_folder_watched_by_sweeps_is_swept_5_minutes_after_the_last_sweep_ended(
    sandbox: dict[str, str], api: ApiServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context, share = _mapped(sandbox, api, tmp_path)
    _answer_with_a_conflict(api)
    clock = Clock()
    sweeps = _a_large_folder(monkeypatch, clock)
    sent_by_tick: list[int] = []

    def changes(roots: list[str], stop: threading.Event) -> Iterator[set[tuple[Any, str]]]:
        assert roots == []  # a network share: no system events, only sweeps
        for tick in range(20):  # a tick every 30 seconds, as the clock sees them: two sweeps after the start's
            if tick == 1:
                (share / "pricing" / "de.xlsx").write_bytes(CONTENT)
            clock.value += 30.0
            sent_by_tick.append(len(api.calls("postWatchEvents")))
            yield set()
        stop.set()
        yield set()

    Watcher(
        context,
        changes=changes,
        notify=Desktop(),
        clock=clock,
        decide_mode=lambda root: Mode("polling", "a network share (smbfs)"),
    ).run()

    # Each sweep starts 5 minutes after the one before ended: the start's, then two in the loop, so the loop's own
    # sweep times the next one from its end too.
    assert [later - (earlier + SWEEP_TAKES) for earlier, later in itertools.pairwise(sweeps)] == [300.0, 300.0]
    assert _sent(api) == [("created", "pricing/de.xlsx")]
    assert sent_by_tick.index(1) == 10  # sent at the tick after the sweep that found it, not before


def test_without_a_console_the_watcher_writes_to_its_log(
    sandbox: dict[str, str], api: ApiServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pythonw.exe, which the Windows agent starts so no console window opens, gives a program no stdout and no
    stderr: the watcher's lines, the command's own errors and the warnings with no desktop go to watch/agent.log."""
    pytest.importorskip("watchfiles", reason="the watch extra is not installed")
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    context, _ = _mapped(sandbox, api, tmp_path)  # its streams are the process's: None
    log = context.data / "watch" / "agent.log"
    try:
        with FileLock(context.data / "watch" / ".run.lock"):  # another watcher runs: this one stops at once
            code = baton(["watch", "run"], context)
        Notifier("linux", run=lambda command, environment: None, which=lambda name: None)(UNCOORDINATED_TEXT)
    finally:
        if sys.stderr is not None:
            sys.stderr.close()

    lines = log.read_text(encoding="utf-8").splitlines()
    assert code == 2
    assert lines[0].startswith("baton watch: watching the folders of ")
    assert lines[1:] == [f"baton: {ALREADY_RUNNING}", f"baton watch: {UNCOORDINATED_TEXT}"]


def test_a_real_save_is_warned_on_the_desktop_within_10_seconds(
    sandbox: dict[str, str], api: ApiServer, tmp_path: Path
) -> None:
    """AC-219 on this platform: the system's own file events, watchfiles' debounce, the batch and the answer."""
    pytest.importorskip("watchfiles", reason="the watch extra is not installed")
    context, share = _mapped(sandbox, api, tmp_path)
    _answer_with_a_conflict(api)
    desktop = Desktop()
    watcher = Watcher(context, notify=desktop, decide_mode=lambda root: Mode("native"))
    thread = threading.Thread(target=watcher.run, daemon=True)
    thread.start()
    try:
        assert _until(lambda: "watching_since" in (read_json(context.data / STATUS_FILE) or {}), 10.0)
        started = time.monotonic()
        (share / "pricing" / "eu.xlsx").write_bytes(CONTENT)

        shown = desktop.shown.wait(timeout=10.0)
        elapsed = time.monotonic() - started
    finally:
        watcher.stop.set()
        thread.join(timeout=10.0)

    assert shown, f"no notification within 10 s; posted: {[c.body for c in api.calls('postWatchEvents')]}"
    assert elapsed < 10.0
    assert not thread.is_alive()


def _until(condition: Any, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        threading.Event().wait(0.05)  # a short pause between two looks at the status file
    return False
