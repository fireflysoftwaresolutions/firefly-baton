"""What the folder watcher sends and how it reacts to baton's answers (ADR 0039 decisions 4 and 6; R47.3, R47.4).

Against the contract-checked server (contracts/openapi.yaml, ``postWatchEvents``): every batch the sender posts and
every answer it reads must match the contract, so these are also the contract tests of the watcher's wire.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from baton_cli_testing.contract import ApiServer

from baton_cli.credentials import CredentialStore
from baton_cli.hook.outage import OutageWindow
from baton_cli.hook.secrets import device_item
from baton_cli.watch.evidence import Evidence
from baton_cli.watch.folders import WatchedFolder
from baton_cli.watch.index import Index
from baton_cli.watch.observe import Observed, Observer
from baton_cli.watch.wire import UNCOORDINATED_TEXT, Sender, WatchBuffer, clean_notification

SOURCE = "src_01jfb0q4z6x8n2m4k6h8g0f2d4"
ORG = "org_01jfb0q4z6x8n2m4k6h8g0f2d4"
CLAIM = "clm_01jfb0q4z6x8n2m4k6h8g0f2d4"
NOTICE = "Ana Ruiz holds pricing/eu.xlsx (exclusive claim) in Marketing share: your save is recorded as a conflict."
NOW = 1_800_000_000.0
AT_NOW = "2027-01-15T08:00:00Z"


class Clock:
    def __init__(self) -> None:
        self.value = NOW

    def __call__(self) -> float:
        return self.value


class Shown:
    """The desktop: what the sender showed."""

    def __init__(self) -> None:
        self.texts: list[str] = []

    def __call__(self, text: str) -> None:
        self.texts.append(text)


@pytest.fixture
def data(sandbox: dict[str, str]) -> Path:
    return Path(sandbox["BATON_DATA_DIR"])


@pytest.fixture
def folder(tmp_path: Path, api: ApiServer, sandbox: dict[str, str]) -> WatchedFolder:
    CredentialStore(sandbox).set(device_item(api.origin), "btn_dev_secret", expires_in=None)
    root = tmp_path / "Marketing share"
    (root / "pricing").mkdir(parents=True)
    return WatchedFolder(SOURCE, os.path.realpath(root), "prj_01jfb0q4z6x8n2m4k6h8g0f2d4", "Marketing share",
                         api.origin, ORG, False)  # fmt: skip


def _sender(data: Path, folder: WatchedFolder, sandbox: dict[str, str], clock: Clock, shown: Shown) -> Sender:
    return Sender(data, folder.origin, folder.organization, environment=dict(sandbox), notify=shown, clock=clock)


def _saves(data: Path, folder: WatchedFolder, clock: Clock, *names: str) -> list[Observed]:
    observer = Observer(folder, Index.open(data, folder.source), evidence=Evidence(data, folder.origin), data=data,
                        clock=clock)  # fmt: skip
    paths = []
    for name in names:
        target = Path(folder.root) / name
        target.write_bytes(f"{name}: the EU pricing figures, version for review by the study team.\n".encode())
        paths.append(str(target))
    return observer.hinted(paths)


def _conflict(client_seq: int, path: str = "pricing/eu.xlsx") -> dict[str, Any]:
    return {
        "client_seq": client_seq,
        "path": path,
        "conflict": {"claim": CLAIM, "mode": "exclusive", "holder": {"member": None, "your_other_session": False}},
        "notification": NOTICE,
    }


def test_a_blank_baton_token_leaves_the_watch_on_the_device_token(data: Path, sandbox: dict[str, str]) -> None:
    from baton_cli.watch.device import device_token

    origin = "https://baton.acme.dev"
    CredentialStore(sandbox).set(device_item(origin), "btn_dev_secret", expires_in=None)

    assert device_token(data, origin, {**sandbox, "BATON_TOKEN": "  "}) == "btn_dev_secret"


def test_a_save_is_sent_with_the_device_token_and_a_conflict_is_shown_as_the_server_words_it(
    data: Path, folder: WatchedFolder, api: ApiServer, sandbox: dict[str, str]
) -> None:
    clock, shown = Clock(), Shown()
    sender = _sender(data, folder, sandbox, clock, shown)
    (saved,) = _saves(data, folder, clock, "pricing/eu.xlsx")
    api.answer(
        "postWatchEvents",
        {"accepted": 1, "duplicates": 0, "conflicts": [_conflict(saved.observation["client_seq"])], "ignored": []},
    )

    sender.submit([saved])
    sender.flush()

    (call,) = api.calls("postWatchEvents")
    assert call.headers["authorization"] == "Bearer btn_dev_secret"
    assert [(o["event"], o["path"], o["source"], o["signal"]) for o in call.body["observations"]] == [
        ("created", "pricing/eu.xlsx", SOURCE, "unattributed")
    ]
    assert shown.texts == [NOTICE]
    assert Index.open(data, SOURCE).get("pricing/eu.xlsx") is not None  # kept once sent


def test_batches_hold_at_most_500_observations_and_leave_at_most_every_2_seconds(
    data: Path, folder: WatchedFolder, api: ApiServer, sandbox: dict[str, str]
) -> None:
    clock, shown = Clock(), Shown()
    sender = _sender(data, folder, sandbox, clock, shown)
    sender.submit(_saves(data, folder, clock, *[f"pricing/sheet-{n:03d}.csv" for n in range(501)]))
    api.answer("postWatchEvents", {"accepted": 500, "duplicates": 0, "conflicts": [], "ignored": []})

    sender.flush()
    clock.value += 1.9
    sender.flush()
    early = len(api.calls("postWatchEvents"))
    clock.value += 0.1
    sender.flush()

    sizes = [len(call.body["observations"]) for call in api.calls("postWatchEvents")]
    assert (early, sizes) == (1, [500, 1])
    sequence = [o["client_seq"] for call in api.calls("postWatchEvents") for o in call.body["observations"]]
    assert sequence == sorted(sequence)


def test_unreachable_it_says_working_uncoordinated_once_then_replays_in_order_flagged_as_an_outage(
    data: Path, folder: WatchedFolder, api: ApiServer, sandbox: dict[str, str]
) -> None:
    """AC-221 on the client: nothing waits for baton, and the records keep their order and their times."""
    clock, shown = Clock(), Shown()
    sender = _sender(data, folder, sandbox, clock, shown)
    api.down = True
    for n in range(12):
        sender.submit(_saves(data, folder, clock, f"pricing/report-{n:02d}.docx"))
        clock.value += 100  # a save every 100 seconds, from 10:00 to 10:20
        sender.flush()
    times = [record.event["client_time"] for record in WatchBuffer(data, ORG).pending(now=clock.value)]
    api.down = False
    api.answer("postWatchEvents", {"accepted": 12, "duplicates": 0, "conflicts": [], "ignored": []})
    clock.value += 31  # past the 30 seconds the device skips the network after a failure
    sender.flush()

    assert shown.texts == [UNCOORDINATED_TEXT]
    sent = [o for call in api.calls("postWatchEvents") for o in call.body["observations"]]
    assert [o["path"] for o in sent] == [f"pricing/report-{n:02d}.docx" for n in range(12)]
    assert [o["client_time"] for o in sent] == times
    assert all(o["outage"] is True for o in sent)
    assert WatchBuffer(data, ORG).pending(now=clock.value) == []
    assert OutageWindow(data, folder.origin).state(now=clock.value) == "online"


def test_a_record_the_full_buffer_cannot_keep_is_observed_again_by_the_next_sweep(
    data: Path, folder: WatchedFolder, api: ApiServer, sandbox: dict[str, str]
) -> None:
    clock, shown = Clock(), Shown()
    sender = Sender(data, folder.origin, folder.organization, environment=dict(sandbox), notify=shown, clock=clock,
                    buffer=WatchBuffer(data, ORG, max_events=1))  # fmt: skip
    api.down = True
    sender.submit(_saves(data, folder, clock, "pricing/a.docx", "pricing/b.docx"))
    sender.flush()

    observer = Observer(folder, Index.open(data, SOURCE), evidence=Evidence(data, folder.origin), data=data,
                        clock=clock)  # fmt: skip
    again = [item.observation["path"] for item in observer.sweep()]

    assert len(WatchBuffer(data, ORG).pending(now=clock.value)) == 1
    assert again == ["pricing/b.docx"]


def test_the_same_warning_for_one_file_is_shown_at_most_every_ten_minutes(
    data: Path, folder: WatchedFolder, api: ApiServer, sandbox: dict[str, str]
) -> None:
    """Word saves every few minutes; the conflict is recorded each time, the editor told once in ten minutes."""
    clock, shown = Clock(), Shown()
    sender = _sender(data, folder, sandbox, clock, shown)
    for minutes in (0, 3, 11):
        clock.value = NOW + minutes * 60
        (saved,) = _saves(data, folder, clock, "pricing/eu.xlsx")
        api.answer(
            "postWatchEvents",
            {"accepted": 1, "duplicates": 0, "conflicts": [_conflict(saved.observation["client_seq"])], "ignored": []},
        )
        sender.submit([saved])
        sender.flush()
        saved.commit()

    assert (len(api.calls("postWatchEvents")), shown.texts) == (3, [NOTICE, NOTICE])


@pytest.mark.parametrize(
    ("given", "shown"),
    [
        ("Ana Ruiz holds\nreport.docx\x1b[31m", "Ana Ruiz holds report.docx[31m"),
        ("Ana ‮Ruiz", "Ana Ruiz"),
        ("x" * 250, "x" * 199 + "…"),
    ],
)
def test_a_notification_keeps_no_control_characters_and_at_most_200_of_them(given: str, shown: str) -> None:
    assert clean_notification(given) == shown


def test_an_observation_baton_refuses_is_dropped_and_the_rest_of_its_batch_is_sent_at_once(
    data: Path, folder: WatchedFolder, api: ApiServer, sandbox: dict[str, str]
) -> None:
    """A refused batch records nothing, and the server names the first observation it refused: that one goes, so
    one record it cannot take never costs the others of the batch."""
    clock, shown = Clock(), Shown()
    sender = _sender(data, folder, sandbox, clock, shown)
    sender.submit(_saves(data, folder, clock, "pricing/a.docx", "pricing/b.docx", "pricing/c.docx"))
    api.problem(
        "postWatchEvents", 422, "validation", errors=[{"pointer": "/observations/1/path", "message": "invalid"}]
    )
    api.answer("postWatchEvents", {"accepted": 2, "duplicates": 0, "conflicts": [], "ignored": []})

    sender.flush()

    first, second = api.calls("postWatchEvents")
    assert [o["path"] for o in first.body["observations"]] == ["pricing/a.docx", "pricing/b.docx", "pricing/c.docx"]
    assert [o["path"] for o in second.body["observations"]] == ["pricing/a.docx", "pricing/c.docx"]
    assert sender.queue == []
    assert sorted(Index.open(data, SOURCE).paths()) == ["pricing/a.docx", "pricing/b.docx", "pricing/c.docx"]


def test_a_file_looked_at_twice_before_it_is_sent_is_sent_once_with_its_newest_facts(
    data: Path, folder: WatchedFolder, api: ApiServer, sandbox: dict[str, str]
) -> None:
    """A sweep can come before the queue left (baton slow to answer, a sweep after a wake): the newer look at a file
    takes the place of the one waiting, so baton records the file once and the index keeps what was sent."""
    clock, shown = Clock(), Shown()
    sender = _sender(data, folder, sandbox, clock, shown)
    observer = Observer(folder, Index.open(data, SOURCE), evidence=Evidence(data, folder.origin), data=data,
                        clock=clock)  # fmt: skip
    target = Path(folder.root) / "pricing" / "eu.xlsx"
    target.write_bytes(b"EU pricing, draft one: the figures before the survey weighting was checked.\n")
    sender.submit(observer.sweep())
    target.write_bytes(b"EU pricing, draft two: the figures after the survey weighting was checked, with notes.\n")
    (newest,) = observer.sweep()
    sender.submit([newest])
    api.answer("postWatchEvents", {"accepted": 1, "duplicates": 0, "conflicts": [], "ignored": []})

    sender.flush()

    (call,) = api.calls("postWatchEvents")
    assert [o["client_seq"] for o in call.body["observations"]] == [newest.observation["client_seq"]]
    kept = Index.open(data, SOURCE).get("pricing/eu.xlsx")
    assert kept is not None
    assert kept.hash == newest.observation["content_hash"]


def test_observations_unsent_after_five_refusals_wait_for_the_next_batch_and_keep_the_index_as_it_was(
    data: Path, folder: WatchedFolder, api: ApiServer, sandbox: dict[str, str]
) -> None:
    """Each refusal drops the observation baton names, at most five rounds a batch: the ones baton never got to are
    not lost, and are observed again by nothing until they are sent."""
    clock, shown = Clock(), Shown()
    sender = _sender(data, folder, sandbox, clock, shown)
    names = [f"pricing/{letter}.docx" for letter in "abcdefg"]
    sender.submit(_saves(data, folder, clock, *names))
    for _ in range(5):
        api.problem(
            "postWatchEvents", 422, "validation", errors=[{"pointer": "/observations/0/path", "message": "invalid"}]
        )
    api.answer("postWatchEvents", {"accepted": 2, "duplicates": 0, "conflicts": [], "ignored": []})  # the next batch

    sender.flush()

    assert len(api.calls("postWatchEvents")) == 5
    assert [item.observation["path"] for item in sender.queue] == names[5:]
    assert sorted(Index.open(data, SOURCE).paths()) == names[:5]  # the refused are dropped with their index change
    clock.value += 2.0
    sender.flush()
    assert [o["path"] for o in api.calls("postWatchEvents")[-1].body["observations"]] == names[5:]
    assert sorted(Index.open(data, SOURCE).paths()) == names


def test_buffered_observations_unsent_after_five_refusals_stay_in_the_buffer(
    data: Path, folder: WatchedFolder, api: ApiServer, sandbox: dict[str, str]
) -> None:
    clock, shown = Clock(), Shown()
    sender = _sender(data, folder, sandbox, clock, shown)
    names = [f"pricing/{letter}.docx" for letter in "abcdefg"]
    api.down = True
    sender.submit(_saves(data, folder, clock, *names))
    sender.flush()  # baton away: all seven go to the outage buffer
    api.down = False
    for _ in range(5):
        api.problem(
            "postWatchEvents", 422, "validation", errors=[{"pointer": "/observations/0/path", "message": "invalid"}]
        )
    clock.value += 31  # past the 30 seconds the device skips the network after a failure

    sender.flush()

    assert [record.event["path"] for record in WatchBuffer(data, ORG).pending(now=clock.value)] == names[5:]


def test_with_a_notify_file_each_conflict_shown_is_also_written_there_with_its_attribution(
    data: Path, folder: WatchedFolder, api: ApiServer, sandbox: dict[str, str], tmp_path: Path
) -> None:
    """BATON_WATCH_NOTIFY_FILE: a reader that is not a person (a test harness, a script) sees what the desktop
    showed, one JSON line each, with the claim and how the save was attributed; never the file's content."""
    sink = tmp_path / "notifications.jsonl"
    clock, shown = Clock(), Shown()
    environment = {**sandbox, "BATON_WATCH_NOTIFY_FILE": str(sink)}
    sender = Sender(data, folder.origin, folder.organization, environment=environment, notify=shown, clock=clock)
    (saved,) = _saves(data, folder, clock, "pricing/eu.xlsx")
    seq = saved.observation["client_seq"]
    api.answer("postWatchEvents", {"accepted": 1, "duplicates": 0, "conflicts": [_conflict(seq)], "ignored": []})

    sender.submit([saved])
    sender.flush()

    assert shown.texts == [NOTICE]
    assert [json.loads(line) for line in sink.read_text(encoding="utf-8").splitlines()] == [
        {
            "at": AT_NOW,
            "kind": "conflict",
            "text": NOTICE,
            "source": SOURCE,
            "path": "pricing/eu.xlsx",
            "client_seq": seq,
            "claim": CLAIM,
            "signal": "unattributed",
        }
    ]


def test_with_a_notify_file_working_uncoordinated_is_written_there_too(
    data: Path, folder: WatchedFolder, api: ApiServer, sandbox: dict[str, str], tmp_path: Path
) -> None:
    sink = tmp_path / "notifications.jsonl"
    clock, shown = Clock(), Shown()
    environment = {**sandbox, "BATON_WATCH_NOTIFY_FILE": str(sink)}
    sender = Sender(data, folder.origin, folder.organization, environment=environment, notify=shown, clock=clock)
    api.down = True

    sender.submit(_saves(data, folder, clock, "pricing/eu.xlsx"))
    sender.flush()

    assert [json.loads(line) for line in sink.read_text(encoding="utf-8").splitlines()] == [
        {"at": AT_NOW, "kind": "uncoordinated", "text": UNCOORDINATED_TEXT}
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits; Windows keeps the profile's own access")
@pytest.mark.parametrize("existing", [False, True], ids=["a new file", "a file made before, readable by all"])
def test_the_notify_file_is_readable_by_its_owner_only(
    data: Path, folder: WatchedFolder, api: ApiServer, sandbox: dict[str, str], tmp_path: Path, existing: bool
) -> None:
    """The lines name the folder's paths and who holds them: nobody else on the device reads them."""
    sink = tmp_path / "notifications.jsonl"
    if existing:
        sink.write_text("", encoding="utf-8")
        os.chmod(sink, 0o644)
    environment = {**sandbox, "BATON_WATCH_NOTIFY_FILE": str(sink)}
    sender = Sender(data, folder.origin, folder.organization, environment=environment, notify=Shown(), clock=Clock())
    api.down = True

    sender.submit(_saves(data, folder, Clock(), "pricing/eu.xlsx"))
    sender.flush()

    assert (stat.S_IMODE(sink.stat().st_mode), len(sink.read_text(encoding="utf-8").splitlines())) == (0o600, 1)


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need a privilege on Windows")
def test_a_notify_file_that_is_a_link_is_left_alone(
    data: Path,
    folder: WatchedFolder,
    api: ApiServer,
    sandbox: dict[str, str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A link in its place would send the lines, and the owner-only mode, to whatever file it leads to."""
    elsewhere = tmp_path / "team-report.txt"
    elsewhere.write_text("kept as it was\n", encoding="utf-8")
    os.chmod(elsewhere, 0o644)
    sink = tmp_path / "notifications.jsonl"
    sink.symlink_to(elsewhere)
    environment = {**sandbox, "BATON_WATCH_NOTIFY_FILE": str(sink)}
    sender = Sender(data, folder.origin, folder.organization, environment=environment, notify=Shown(), clock=Clock())
    api.down = True

    sender.submit(_saves(data, folder, Clock(), "pricing/eu.xlsx"))
    sender.flush()

    kept = (elsewhere.read_text(encoding="utf-8"), stat.S_IMODE(elsewhere.stat().st_mode))
    assert kept == ("kept as it was\n", 0o644)
    assert any(
        line.startswith("baton watch: could not write the notification to BATON_WATCH_NOTIFY_FILE")
        for line in capsys.readouterr().err.splitlines()
    )


@pytest.mark.parametrize(
    ("reader", "said"),
    [
        (False, "baton watch: could not write the notification to BATON_WATCH_NOTIFY_FILE ("),
        (True, "baton watch: BATON_WATCH_NOTIFY_FILE is not a regular file (a named pipe, a device or a socket): "),
    ],
    ids=["nobody reads it", "something reads it"],
)
def test_a_named_pipe_at_the_notify_file_never_stops_the_watcher_or_gets_a_line(
    data: Path,
    folder: WatchedFolder,
    api: ApiServer,
    sandbox: dict[str, str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    reader: bool,
    said: str,
) -> None:
    """Opening a named pipe to write waits for a reader, and whatever reads it would get the lines: only a regular
    file is written."""
    if sys.platform == "win32":
        pytest.skip("Windows has no named pipes in a folder")
    sink = tmp_path / "notifications.jsonl"
    os.mkfifo(sink)
    listening = os.open(sink, os.O_RDONLY | os.O_NONBLOCK) if reader else None
    environment = {**sandbox, "BATON_WATCH_NOTIFY_FILE": str(sink)}
    api.down = True

    def tell() -> None:  # the index is the thread's own, as in the watcher
        clock = Clock()
        sender = Sender(data, folder.origin, folder.organization, environment=environment, notify=Shown(), clock=clock)
        sender.submit(_saves(data, folder, clock, "pricing/eu.xlsx"))
        sender.flush()

    telling = threading.Thread(target=tell, daemon=True)
    telling.start()
    telling.join(timeout=10.0)
    stuck = telling.is_alive()
    if stuck:  # a reader lets the stuck open end, so the test process can
        unstuck = os.open(sink, os.O_RDONLY | os.O_NONBLOCK)
        telling.join(timeout=10.0)
        os.close(unstuck)
    written = b""
    if listening is not None:
        try:
            written = os.read(listening, 65536)
        except BlockingIOError:
            written = b""
        os.close(listening)

    assert (stuck, written) == (False, b"")
    assert any(line.startswith(said) for line in capsys.readouterr().err.splitlines())


def test_a_relative_notify_file_is_refused_and_nothing_is_written_where_the_watcher_started(
    data: Path,
    folder: WatchedFolder,
    api: ApiServer,
    sandbox: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A relative path would land in whatever folder the system's agent started the watcher in."""
    started_in = tmp_path / "started-in"
    started_in.mkdir()
    monkeypatch.chdir(started_in)
    environment = {**sandbox, "BATON_WATCH_NOTIFY_FILE": "notifications.jsonl"}
    shown = Shown()
    sender = Sender(data, folder.origin, folder.organization, environment=environment, notify=shown, clock=Clock())
    api.down = True

    sender.submit(_saves(data, folder, Clock(), "pricing/eu.xlsx"))
    sender.flush()

    assert shown.texts == [UNCOORDINATED_TEXT]  # the desktop is still told
    assert list(started_in.iterdir()) == []
    assert (
        "baton watch: BATON_WATCH_NOTIFY_FILE must be an absolute path; notifications.jsonl is left alone"
        in capsys.readouterr().err.splitlines()
    )
