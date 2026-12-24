"""What the folder watcher records from the file system (ADR 0039 decisions 2, 3 and 5; R47.2, R47.5).

Events are hints: each path is confirmed with ``lstat`` before anything is recorded, a delete only after the file is
really gone, a rename by the inode the index remembers. These tests use real files in the sandbox's temporary folder
and the real index; only the cloud placeholder attributes, which no test can set, come from a double.
"""

from __future__ import annotations

import errno
import os
import shutil
import stat
import subprocess
import sys
import threading
import unicodedata
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from baton_cli.watch import observe
from baton_cli.watch.evidence import Evidence
from baton_cli.watch.folders import WatchedFolder
from baton_cli.watch.index import Index
from baton_cli.watch.observe import Observer, dos_path, is_link, is_placeholder
from baton_protocol.paths import covers, parse_pattern, path_key

SOURCE = "src_01jfb0q4z6x8n2m4k6h8g0f2d4"
ROOT_USER = sys.platform != "win32" and os.geteuid() == 0  # root reads a folder whatever its permission bits say
EU_STUDY = b"Q4 pricing for the EU study: draft two, with the survey weighting checked.\n"
# git hash-object of EU_STUDY in a repository with --object-format=sha256 (git 2.56.0): the git blob form.
EU_STUDY_BLOB = "4562701e36f9cd7f1e6b27bb332e70b017863c1289fd2eacb17527f146996283"
NOW = 1_800_000_000.0


class Clock:
    def __init__(self) -> None:
        self.value = NOW

    def __call__(self) -> float:
        return self.value


@pytest.fixture
def folder(tmp_path: Path) -> WatchedFolder:
    root = tmp_path / "Marketing share"
    root.mkdir()
    return WatchedFolder(
        source=SOURCE,
        root=os.path.realpath(root),
        project="prj_01jfb0q4z6x8n2m4k6h8g0f2d4",
        name="Marketing share",
        origin="https://baton.acme.example",
        organization="org_01jfb0q4z6x8n2m4k6h8g0f2d4",
        case_insensitive=False,
    )


def _observer(folder: WatchedFolder, data: Path, clock: Clock, **options: Any) -> Observer:
    data.mkdir(parents=True, exist_ok=True)
    return Observer(
        folder,
        Index.open(data, folder.source),
        evidence=Evidence(data, folder.origin),
        data=data,
        clock=clock,
        **options,
    )


def _recorded(observer: Observer, *paths: Path) -> list[dict[str, Any]]:
    """Observe hints for ``paths``, keep what they change in the index (as the sender does once they are sent)."""
    found = observer.hinted([str(path) for path in paths])
    for item in found:
        item.commit()
    return [dict(item.observation) for item in found]


def _fields(observation: dict[str, Any], *keys: str) -> tuple[Any, ...]:
    return tuple(observation.get(key) for key in keys)


def test_a_new_file_and_its_save_are_recorded_with_the_git_blob_hash_and_never_the_content(
    folder: WatchedFolder, tmp_path: Path
) -> None:
    clock = Clock()
    observer = _observer(folder, tmp_path / "data", clock)
    target = Path(folder.root) / "pricing" / "eu-study.txt"
    target.parent.mkdir()
    target.write_bytes(b"Q4 pricing: draft one, before the survey weighting.\n" + b"x" * 40)

    created = _recorded(observer, target)
    target.write_bytes(EU_STUDY)
    os.utime(target, ns=(10**18, 10**18))  # a save within the same clock tick still moves the modification time
    clock.value += 30
    saved = _recorded(observer, target)

    assert [_fields(o, "event", "path", "source", "signal") for o in created] == [
        ("created", "pricing/eu-study.txt", SOURCE, "unattributed")
    ]
    assert [_fields(o, "event", "path", "size", "content_hash") for o in saved] == [
        ("saved", "pricing/eu-study.txt", 75, EU_STUDY_BLOB)
    ]
    assert saved[0]["client_seq"] > created[0]["client_seq"]
    assert saved[0]["client_time"] == "2027-01-15T08:00:30Z"
    assert "Q4 pricing" not in repr(created + saved)


def test_a_file_under_64_bytes_records_its_size_without_a_hash(folder: WatchedFolder, tmp_path: Path) -> None:
    target = Path(folder.root) / "todo.txt"
    target.write_bytes(b"x" * 63)

    (observation,) = _recorded(_observer(folder, tmp_path / "data", Clock()), target)

    assert (observation["size"], "content_hash" in observation) == (63, False)


@pytest.mark.skipif(sys.platform == "win32", reason="a sparse file of 2 GiB is instant on APFS and ext4 only")
def test_a_file_over_2_gib_records_its_size_without_reading_it(folder: WatchedFolder, tmp_path: Path) -> None:
    target = Path(folder.root) / "survey-export.csv"
    with open(target, "wb") as handle:
        handle.truncate(2 * 1024**3 + 1)

    (observation,) = _recorded(_observer(folder, tmp_path / "data", Clock()), target)

    assert (observation["size"], "content_hash" in observation) == (2 * 1024**3 + 1, False)


@pytest.mark.parametrize(
    "name",
    [
        "~$eu-study.docx",
        ".~lock.report.odt#",
        "export.tmp",
        ".eu-study.md.swp",
        ".DS_Store",
        "desktop.ini",
        "Thumbs.db",
        "survey.csv.partial",
        "survey.csv.crdownload",
    ],
)
def test_editor_temporary_and_lock_files_are_not_recorded(folder: WatchedFolder, tmp_path: Path, name: str) -> None:
    """AC-222 (in part: the claim on the original): temporary and lock files are ignored."""
    target = Path(folder.root) / name
    target.write_bytes(b"lock file of the editor, long enough to be hashed if it were recorded......\n")

    assert _recorded(_observer(folder, tmp_path / "data", Clock()), target) == []


def test_words_lock_file_is_not_recorded_and_a_conflicted_copy_is_a_new_file_the_originals_claim_misses(
    folder: WatchedFolder, tmp_path: Path
) -> None:
    """AC-222 (R47.5): Word writes ``~$eu-study.docx`` and OneDrive writes ``eu-study (Ben's conflicted copy).docx`` in
    Ben's folder: the first is not recorded, and the second is recorded as a new file that Ana's claim on
    ``eu-study.docx`` does not cover."""
    observer = _observer(folder, tmp_path / "data", Clock())
    lock = Path(folder.root) / "~$eu-study.docx"
    lock.write_bytes(b"Ana Maria                                                         \n")
    copy = Path(folder.root) / "eu-study (Ben's conflicted copy).docx"
    copy.write_bytes(EU_STUDY)

    recorded = _recorded(observer, lock, copy)

    assert [_fields(observation, "event", "path") for observation in recorded] == [
        ("created", "eu-study (Ben's conflicted copy).docx")
    ]
    anas_claim = parse_pattern("eu-study.docx").key
    assert (covers(anas_claim, path_key(recorded[0]["path"])), covers(anas_claim, path_key("eu-study.docx"))) == (
        False,
        True,
    )


def test_a_sync_clients_conflicted_copy_is_recorded_as_a_new_file(folder: WatchedFolder, tmp_path: Path) -> None:
    """AC-222 (in part: the claim on the original): a conflicted copy is a new file."""
    target = Path(folder.root) / "eu-study (Ben's conflicted copy).docx"
    target.write_bytes(EU_STUDY)

    (observation,) = _recorded(_observer(folder, tmp_path / "data", Clock()), target)

    assert _fields(observation, "event", "path") == ("created", "eu-study (Ben's conflicted copy).docx")


def test_a_path_is_sent_relative_to_the_folder_in_nfc(folder: WatchedFolder, tmp_path: Path) -> None:
    decomposed = unicodedata.normalize("NFD", "Präsentation März.pptx")
    target = Path(folder.root) / decomposed
    target.write_bytes(EU_STUDY)

    (observation,) = _recorded(_observer(folder, tmp_path / "data", Clock()), target)

    assert observation["path"] == unicodedata.normalize("NFC", "Präsentation März.pptx")


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need a privilege on Windows")
def test_a_symbolic_link_is_never_followed_or_recorded(folder: WatchedFolder, tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_bytes(EU_STUDY)
    link = Path(folder.root) / "linked.txt"
    link.symlink_to(outside)

    assert _recorded(_observer(folder, tmp_path / "data", Clock()), link) == []


def _private_folder(tmp_path: Path) -> Path:
    """A folder outside the watched one, with files its member keeps to themselves."""
    private = tmp_path / "private"
    (private / "plans").mkdir(parents=True)
    (private / "salary.xlsx").write_bytes(EU_STUDY + b"salaries\n")
    (private / "plans" / "2027.docx").write_bytes(EU_STUDY + b"plans\n")
    return private


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need a privilege on Windows")
def test_a_file_hint_through_a_linked_folder_records_nothing_outside_the_folder(
    folder: WatchedFolder, tmp_path: Path
) -> None:
    """A shared folder can hold a link to a folder its member keeps private: what the link leads to is not shared."""
    link = Path(folder.root) / "linked"
    link.symlink_to(_private_folder(tmp_path), target_is_directory=True)

    assert _recorded(_observer(folder, tmp_path / "data", Clock()), link / "salary.xlsx") == []


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need a privilege on Windows")
def test_a_folder_hint_through_a_linked_folder_records_nothing_outside_the_folder(
    folder: WatchedFolder, tmp_path: Path
) -> None:
    link = Path(folder.root) / "linked"
    link.symlink_to(_private_folder(tmp_path), target_is_directory=True)

    assert _recorded(_observer(folder, tmp_path / "data", Clock()), link / "plans") == []


def _link_folder(link: Path, target: Path) -> None:
    """``link`` leads to the folder ``target``: a symbolic link, or on Windows a junction, which needs no privilege."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def _plans_swept(folder: WatchedFolder, tmp_path: Path) -> tuple[Observer, Path]:
    """A folder ``plans`` whose file the index knows, then replaced by a link to a private folder of the same name."""
    observer = _observer(folder, tmp_path / "data", Clock())
    plans = Path(folder.root) / "plans"
    plans.mkdir()
    (plans / "2027.docx").write_bytes(EU_STUDY + b"plans\n")
    for item in observer.sweep():
        item.commit()
    (plans / "2027.docx").unlink()
    plans.rmdir()
    _link_folder(plans, _private_folder(tmp_path) / "plans")  # the same name, elsewhere
    return observer, plans


def test_a_file_whose_folder_became_a_link_elsewhere_is_recorded_as_deleted(
    folder: WatchedFolder, tmp_path: Path
) -> None:
    observer, _ = _plans_swept(folder, tmp_path)

    assert [_fields(item.observation, "event", "path") for item in observer.sweep()] == [("deleted", "plans/2027.docx")]


@pytest.mark.parametrize("hinted", ["plans", "plans/2027.docx"], ids=["the folder", "the file it held"])
def test_a_folder_replaced_by_a_link_is_recorded_as_deleted_at_its_first_hint(
    folder: WatchedFolder, tmp_path: Path, hinted: str
) -> None:
    """The system names the folder or its file when the folder goes: the delete need not wait for the next sweep."""
    observer, _ = _plans_swept(folder, tmp_path)

    found = _recorded(observer, Path(folder.root, *hinted.split("/")))

    assert [_fields(o, "event", "path") for o in found] == [("deleted", "plans/2027.docx")]


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need a privilege on Windows")
@pytest.mark.parametrize("look", ["hint", "sweep"])
def test_a_file_replaced_by_a_link_is_recorded_as_deleted(folder: WatchedFolder, tmp_path: Path, look: str) -> None:
    observer = _observer(folder, tmp_path / "data", Clock())
    target = Path(folder.root) / "salary-bands.xlsx"
    target.write_bytes(EU_STUDY + b"bands\n")
    _recorded(observer, target)
    target.unlink()
    target.symlink_to(_private_folder(tmp_path) / "salary.xlsx")

    found = observer.hinted([str(target)]) if look == "hint" else observer.sweep()

    assert [_fields(item.observation, "event", "path") for item in found] == [("deleted", "salary-bands.xlsx")]


def test_a_folder_swapped_for_a_link_while_its_hints_are_confirmed_is_never_read(
    folder: WatchedFolder, tmp_path: Path
) -> None:
    """Someone who can write in the folder swaps a folder for a link to the member's private one between two files
    of one batch of hints (here right after the first file's ``lstat``): what the link leads to is never read."""
    private = _private_folder(tmp_path)
    plans = Path(folder.root) / "plans"
    plans.mkdir()
    (plans / "agenda.docx").write_bytes(EU_STUDY + b"agenda\n")
    swapped: list[str] = []

    def placeholder(facts: os.stat_result) -> bool:
        if not swapped:
            swapped.append("plans")
            plans.rename(Path(folder.root) / "plans-before")
            _link_folder(plans, private / "plans")
        return False

    observer = _observer(folder, tmp_path / "data", Clock(), placeholder=placeholder)

    found = _recorded(observer, plans / "agenda.docx", plans / "2027.docx")

    assert swapped == ["plans"]
    assert [_fields(o, "event", "path", "size") for o in found] == []


def test_a_file_swapped_for_a_pipe_before_it_is_read_never_stops_the_watcher(
    folder: WatchedFolder, tmp_path: Path
) -> None:
    """Opening a named pipe to read waits for a writer: the watcher would wait forever, and record nothing more."""
    if sys.platform == "win32":
        pytest.skip("Windows has no named pipes in a folder")
    target = Path(folder.root) / "notes.md"
    target.write_bytes(EU_STUDY)

    def placeholder(facts: os.stat_result) -> bool:
        target.unlink()
        if sys.platform != "win32":  # the test runs on POSIX only; a nested function is type-checked on its own
            os.mkfifo(target)
        return False

    found: list[list[dict[str, Any]]] = []

    def look() -> None:  # the index is the thread's own, as in the watcher
        observer = _observer(folder, tmp_path / "data", Clock(), placeholder=placeholder)
        found.append(_recorded(observer, target))

    looking = threading.Thread(target=look, daemon=True)
    looking.start()
    looking.join(timeout=10.0)
    stuck = looking.is_alive()
    if stuck:  # a writer lets the stuck look end, so the test process can
        os.close(os.open(target, os.O_WRONLY | os.O_NONBLOCK))
        looking.join(timeout=10.0)

    assert (stuck, found) == (False, [[]])


@pytest.mark.parametrize(
    ("final", "expected"),
    [
        ("\\\\?\\C:\\Users\\ana\\Marketing share\\eu.xlsx", "C:\\Users\\ana\\Marketing share\\eu.xlsx"),
        ("\\\\?\\UNC\\files.acme.example\\marketing\\eu.xlsx", "\\\\files.acme.example\\marketing\\eu.xlsx"),
        ("C:\\Users\\ana\\eu.xlsx", "C:\\Users\\ana\\eu.xlsx"),
    ],
    ids=["a drive", "a network share", "no prefix"],
)
def test_a_windows_final_path_is_compared_without_its_long_path_prefix(final: str, expected: str) -> None:
    """``GetFinalPathNameByHandleW`` answers ``\\\\?\\`` paths; the folder's real root has none."""
    assert dos_path(final) == expected


def test_the_sweep_never_enters_a_junction(folder: WatchedFolder, tmp_path: Path) -> None:
    """A Windows junction leads elsewhere like a linked folder, yet is no symbolic link: no test can make one here,
    so a double tells this folder for one (its reparse tag is checked below)."""
    (Path(folder.root) / "report.md").write_bytes(EU_STUDY)
    junction = Path(folder.root) / "archive"
    junction.mkdir()
    (junction / "2019.md").write_bytes(EU_STUDY + b"2019\n")
    junction_inode = junction.stat().st_ino

    def linked(facts: os.stat_result) -> bool:
        return facts.st_ino == junction_inode or is_link(facts)

    observer = _observer(folder, tmp_path / "data", Clock(), linked=linked)

    assert [item.observation["path"] for item in observer.sweep()] == ["report.md"]
    assert _recorded(observer, junction) == []


def _windows_look(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Windows look on macOS and Linux too: a symbolic link stands in for the junction, and the system's own calls
    for the handle Windows opens on the file itself and for that handle's final path."""
    if sys.platform == "win32":
        return
    monkeypatch.setattr(observe, "sys", SimpleNamespace(platform="win32", stderr=sys.stderr))
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    monkeypatch.setattr(observe, "open_attributes", lambda path: os.open(path, flags), raising=False)
    monkeypatch.setattr(observe, "final_path", _descriptor_path, raising=False)


def _descriptor_path(descriptor: int) -> str:
    if sys.platform == "darwin":
        import fcntl

        return fcntl.fcntl(descriptor, fcntl.F_GETPATH, bytes(1024)).rstrip(b"\0").decode()
    return os.readlink(f"/proc/self/fd/{descriptor}")


@pytest.mark.parametrize(
    "moment",
    [
        "after the folder check",
        pytest.param(
            "after the handle's check",
            marks=pytest.mark.skipif(sys.platform == "win32", reason="Windows renames no folder a handle holds open"),
        ),
    ],
)
def test_on_windows_a_folder_swapped_for_a_junction_before_a_files_look_gives_nothing_from_outside(
    folder: WatchedFolder, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moment: str
) -> None:
    """Windows has no openat: the file's parent is checked, then the file is looked at by path, and a file under 64
    bytes is never opened to be hashed. A junction swapped in between must give neither its size nor its times: the
    look opens the file itself, checks that handle's final path, and keeps lstat's facts only for that same file."""
    _windows_look(monkeypatch)
    plans = Path(folder.root) / "plans"
    plans.mkdir()
    (plans / "a.md").write_bytes(b"i" * 40)
    outside = tmp_path / "private" / "plans"
    outside.mkdir(parents=True)
    (outside / "a.md").write_bytes(b"o" * 50)
    swapped: list[bool] = []

    def swap() -> None:
        if not swapped:
            swapped.append(True)
            plans.rename(Path(folder.root) / "plans-before")
            _link_folder(plans, outside)

    if moment == "after the folder check":
        checked = observe.Observer._confined

        def confined(observer: Observer, absolute: str) -> bool:
            inside = checked(observer, absolute)
            swap()
            return inside

        monkeypatch.setattr(observe.Observer, "_confined", confined)
    else:
        resolved = cast(Any, observe).final_path

        def final(descriptor: int) -> str:
            path = cast(str, resolved(descriptor))
            swap()
            return path

        monkeypatch.setattr(observe, "final_path", final, raising=False)

    found = _recorded(_observer(folder, tmp_path / "data", Clock()), plans / "a.md")

    assert swapped == [True]
    assert found == []


def test_on_windows_a_folder_that_becomes_a_junction_during_a_sweep_never_gives_an_outside_files_size(
    folder: WatchedFolder, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows has no ``openat``: a look goes by path once the file's parent, every link resolved, is in the folder.
    A folder can become a junction between two of its files, and a file under 64 bytes is never opened, so only the
    check of each file's own parent keeps an outside file's size and modification time out. On macOS and Linux the
    Windows look runs here, with a symbolic link in place of the junction."""
    _windows_look(monkeypatch)
    plans = Path(folder.root) / "plans"
    plans.mkdir()
    outside = tmp_path / "private" / "plans"
    outside.mkdir(parents=True)
    for name, size in (("a.md", 40), ("b.md", 41)):
        (plans / name).write_bytes(b"i" * size)
        (outside / name).write_bytes(b"o" * (size + 10))
    armed: list[bool] = []
    first: list[str] = []

    def placeholder(facts: os.stat_result) -> bool:
        if armed and not first:  # the second sweep's first file in plans, then plans becomes a junction
            first.append({40: "a.md", 41: "b.md"}[facts.st_size])
            plans.rename(Path(folder.root) / "plans-before")
            _link_folder(plans, outside)
        return False

    observer = _observer(folder, tmp_path / "data", Clock(), placeholder=placeholder)
    for item in observer.sweep():
        item.commit()
    armed.append(True)

    found = observer.sweep()

    other = "b.md" if first == ["a.md"] else "a.md"
    assert [_fields(item.observation, "event", "path", "size") for item in found] == [
        ("deleted", f"plans/{other}", None)
    ]


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        ({"st_mode": stat.S_IFLNK | 0o777}, True),  # a symbolic link, on every system
        ({"st_mode": stat.S_IFDIR | 0o755, "st_reparse_tag": 0xA0000003}, True),  # IO_REPARSE_TAG_MOUNT_POINT
        ({"st_mode": stat.S_IFREG | 0o644, "st_reparse_tag": 0xA000001D}, True),  # IO_REPARSE_TAG_LX_SYMLINK (WSL)
        ({"st_mode": stat.S_IFDIR | 0o755, "st_reparse_tag": 0xA000000C}, True),  # IO_REPARSE_TAG_SYMLINK, as a folder
        ({"st_mode": stat.S_IFDIR | 0o755, "st_reparse_tag": 0x9000601A}, False),  # a OneDrive folder in the cloud
        ({"st_mode": stat.S_IFDIR | 0o755}, False),  # an ordinary folder (macOS and Linux have no reparse tag)
    ],
)
def test_links_and_junctions_are_told_by_their_attributes(facts: dict[str, int], expected: bool) -> None:
    assert is_link(cast(os.stat_result, SimpleNamespace(**facts))) is expected


def test_a_rename_is_recorded_once_with_the_old_path(folder: WatchedFolder, tmp_path: Path) -> None:
    observer = _observer(folder, tmp_path / "data", Clock())
    old = Path(folder.root) / "draft.docx"
    old.write_bytes(EU_STUDY)
    _recorded(observer, old)
    new = Path(folder.root) / "final.docx"
    old.rename(new)

    moved = _recorded(observer, old, new)

    assert [_fields(o, "event", "path", "from_path", "content_hash") for o in moved] == [
        ("renamed", "final.docx", "draft.docx", EU_STUDY_BLOB)
    ]


def test_after_the_data_folder_is_reset_the_next_client_seq_is_above_every_earlier_one(
    folder: WatchedFolder, tmp_path: Path
) -> None:
    """baton keeps one record per device and ``client_seq``: a counter that started again at 1 would make every new
    observation a repeat that baton answers and ignores."""
    clock, data = Clock(), tmp_path / "data"
    target = Path(folder.root) / "eu-study.docx"
    target.write_bytes(EU_STUDY)
    observer = _observer(folder, data, clock)
    earlier = [o["client_seq"] for o in _recorded(observer, target)]
    target.write_bytes(EU_STUDY + b"second draft\n")
    earlier += [o["client_seq"] for o in _recorded(observer, target)]
    observer.index.close()
    shutil.rmtree(data)  # the member resets the device's data folder; the device and its token stay
    clock.value += 1.0

    (after,) = _recorded(_observer(folder, data, clock), target)

    assert len(earlier) == 2
    assert after["client_seq"] > max(earlier)


def test_observations_at_the_same_clock_value_get_increasing_client_seq_numbers(
    folder: WatchedFolder, tmp_path: Path
) -> None:
    """A second observation with the number of the first would be a repeat that baton answers and ignores. A new data
    folder starts at the clock's milliseconds, then counts up whatever the clock says."""
    targets = [Path(folder.root) / name for name in ("agenda.docx", "budget.xlsx", "plan.pptx")]
    for target in targets:
        target.write_bytes(EU_STUDY + target.name.encode())

    found = _recorded(_observer(folder, tmp_path / "data", Clock()), *targets)

    assert [o["client_seq"] for o in found] == [1_800_000_000_000, 1_800_000_000_001, 1_800_000_000_002]


def test_a_delete_hint_for_a_file_that_is_still_there_records_nothing(folder: WatchedFolder, tmp_path: Path) -> None:
    """macOS reported a false delete in the spike: a delete is recorded only after a stat fails."""
    observer = _observer(folder, tmp_path / "data", Clock())
    target = Path(folder.root) / "eu-study.docx"
    target.write_bytes(EU_STUDY)
    _recorded(observer, target)

    again = _recorded(observer, target)
    target.unlink()
    gone = _recorded(observer, target)

    assert again == []
    assert [_fields(o, "event", "path", "content_hash") for o in gone] == [("deleted", "eu-study.docx", None)]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits move the change time")
def test_a_change_of_metadata_only_is_recorded_as_the_sync_clients(folder: WatchedFolder, tmp_path: Path) -> None:
    observer = _observer(folder, tmp_path / "data", Clock())
    target = Path(folder.root) / "eu-study.docx"
    target.write_bytes(EU_STUDY)
    _recorded(observer, target)
    before = target.stat()
    os.chmod(target, 0o600)
    os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))  # only the change time moves

    changed = _recorded(observer, target)

    assert [_fields(o, "event", "signal", "content_hash") for o in changed] == [
        ("metadata_changed", "sync_client", None)
    ]


def test_a_placeholder_is_recorded_by_its_metadata_and_never_opened(folder: WatchedFolder, tmp_path: Path) -> None:
    target = Path(folder.root) / "budget.xlsx"
    target.write_bytes(EU_STUDY)
    os.chmod(target, 0o000)  # opening it would fail: a placeholder must not be read
    observer = _observer(folder, tmp_path / "data", Clock(), placeholder=lambda facts: True)

    try:
        (observation,) = _recorded(observer, target)
    finally:
        os.chmod(target, 0o644)

    assert _fields(observation, "event", "placeholder", "signal", "content_hash") == (
        "created",
        True,
        "sync_client",
        None,
    )


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        ({"st_flags": 0x40000000}, True),  # macOS SF_DATALESS: a File Provider file whose content is in the cloud
        ({"st_file_attributes": 0x00400000}, True),  # Windows FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
        ({"st_file_attributes": 0x00040000}, True),  # Windows FILE_ATTRIBUTE_RECALL_ON_OPEN
        ({"st_flags": 0, "st_file_attributes": 0x20}, False),  # an ordinary archived file
    ],
)
def test_cloud_placeholders_are_told_by_their_attributes(extra: dict[str, int], expected: bool) -> None:
    facts = SimpleNamespace(st_mode=0o100644, st_size=75, **extra)  # each system has only its own of the two

    assert is_placeholder(cast(os.stat_result, facts)) is expected


def test_an_office_lock_file_beside_the_saved_file_is_the_evidence(folder: WatchedFolder, tmp_path: Path) -> None:
    """Word keeps ~$ plus the name without its first two characters while the document is open."""
    observer = _observer(folder, tmp_path / "data", Clock())
    target = Path(folder.root) / "eu-study.docx"
    (Path(folder.root) / "~$-study.docx").write_bytes(b"owner")
    target.write_bytes(EU_STUDY)

    (observation,) = _recorded(observer, target)

    assert _fields(observation, "signal", "session") == ("office_lock", None)


def test_a_nested_git_repository_is_left_to_the_hooks(folder: WatchedFolder, tmp_path: Path) -> None:
    nested = Path(folder.root) / "analysis-code"
    nested.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=nested, check=True)
    inside = nested / "model.py"
    inside.write_bytes(EU_STUDY)

    observer = _observer(folder, tmp_path / "data", Clock())

    assert _recorded(observer, inside) == []
    assert [o.observation["path"] for o in observer.sweep()] == []


def test_the_sweep_finds_what_changed_while_nobody_watched(folder: WatchedFolder, tmp_path: Path) -> None:
    observer = _observer(folder, tmp_path / "data", Clock())
    kept = Path(folder.root) / "notes" / "kept.md"
    kept.parent.mkdir()
    kept.write_bytes(EU_STUDY)
    removed = Path(folder.root) / "old.md"
    removed.write_bytes(EU_STUDY + b"old\n")
    for item in observer.sweep():
        item.commit()
    removed.unlink()
    (Path(folder.root) / "new.md").write_bytes(EU_STUDY + b"new\n")

    found = sorted(_fields(item.observation, "event", "path") for item in observer.sweep())

    assert found == [("created", "new.md"), ("deleted", "old.md")]


def test_a_sweep_while_the_folder_is_away_records_nothing(folder: WatchedFolder, tmp_path: Path) -> None:
    """A synced folder on a drive that is away is not a folder whose files were all deleted."""
    observer = _observer(folder, tmp_path / "data", Clock())
    (Path(folder.root) / "report.md").write_bytes(EU_STUDY)
    for item in observer.sweep():
        item.commit()
    Path(folder.root).rename(tmp_path / "drive away")

    assert observer.sweep() == []


def _two_files_swept(observer: Observer, root: Path) -> None:
    for name in ("plan.docx", "budget.xlsx"):
        (root / name).write_bytes(EU_STUDY + name.encode())
    for item in observer.sweep():
        item.commit()


@pytest.mark.skipif(sys.platform == "win32" or ROOT_USER, reason="POSIX permission bits, which root ignores")
def test_a_folder_that_cannot_be_read_keeps_its_files_and_says_so_once(folder: WatchedFolder, tmp_path: Path) -> None:
    """A folder the member cannot read for a moment (its permissions changed, a share that refuses them) is not a
    folder whose files were deleted: only an answer that a file is not there is a delete."""
    lines: list[str] = []
    observer = _observer(folder, tmp_path / "data", Clock(), log=lines.append)
    team = Path(folder.root) / "team"
    team.mkdir()
    _two_files_swept(observer, team)
    os.chmod(team, 0)
    try:
        swept = [observer.sweep(), observer.sweep()]
    finally:
        os.chmod(team, 0o700)

    assert swept == [[], []]
    assert lines == [
        f"Marketing share: could not look at team/budget.xlsx, team/plan.docx ({os.strerror(errno.EACCES)}); "
        "nothing is recorded for them until it can, and none is taken for deleted"
    ]


def _not_the_folder(folder: WatchedFolder) -> str:
    return (
        f"Marketing share ({folder.root}) is not the folder it watched: a drive that went away can leave its empty "
        "mount point, or the folder was replaced. Nothing is recorded until it is back; if it was replaced for good, "
        f'run baton watch remove {SOURCE}, then baton watch add {SOURCE} "{folder.root}" --project {folder.project}'
    )


@pytest.mark.parametrize("look", ["hint", "sweep", "sweep after a restart"])
def test_another_folder_in_the_roots_place_records_nothing_and_says_how_to_recover(
    folder: WatchedFolder, tmp_path: Path, look: str
) -> None:
    """A drive's mount point stays as an empty folder when the drive goes (a disk image detached, a share unmounted),
    and a folder can be replaced: neither is a folder whose files were deleted. Here the root moves away and an empty
    folder takes its place, which the watcher tells the same way, by the root's device and inode."""
    lines: list[str] = []
    clock, data, root = Clock(), tmp_path / "data", Path(folder.root)
    observer = _observer(folder, data, clock, log=lines.append)
    _two_files_swept(observer, root)
    root.rename(tmp_path / "drive away")
    root.mkdir()
    if look == "sweep after a restart":
        observer.index.close()
        observer = _observer(folder, data, clock, log=lines.append)

    found = [observer.hinted([str(root / "plan.docx")]) if look == "hint" else observer.sweep() for _ in range(2)]

    assert (found, lines) == ([[], []], [_not_the_folder(folder)])


def test_the_folder_back_with_another_device_number_is_recorded_again(folder: WatchedFolder, tmp_path: Path) -> None:
    """A drive plugged in again, or a share mounted again, can get another device number: a file the index knows,
    still unchanged, shows it is the same folder."""
    observer = _observer(folder, tmp_path / "data", Clock())
    root = Path(folder.root)
    _two_files_swept(observer, root)
    saved = observer.index.root()
    assert saved is not None
    observer.index.set_root(saved[0] + 1, saved[1])
    (root / "plan.docx").write_bytes(EU_STUDY + b"second draft\n")

    found = observer.sweep()

    assert [_fields(item.observation, "event", "path") for item in found] == [("saved", "plan.docx")]
    assert observer.index.root() == saved


@pytest.mark.skipif(sys.platform == "win32", reason="Windows opens no folder: its look starts with a stat of the root")
def test_a_root_that_goes_away_as_the_sweep_opens_it_records_nothing(
    folder: WatchedFolder, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The drive leaves after the watcher saw the folder there and before the sweep opens it."""
    observer = _observer(folder, tmp_path / "data", Clock())
    root = Path(folder.root)
    _two_files_swept(observer, root)
    real_open = os.open

    def drive_leaves(path: Any, flags: int, *args: Any, **options: Any) -> int:
        if os.fspath(path) == folder.root and root.exists():
            root.rename(tmp_path / "drive away")
        return real_open(path, flags, *args, **options)

    monkeypatch.setattr(os, "open", drive_leaves)

    assert observer.sweep() == []


@pytest.mark.parametrize("look", ["hint", "sweep"])
def test_a_root_replaced_during_a_look_records_nothing(folder: WatchedFolder, tmp_path: Path, look: str) -> None:
    """What the look found belongs to a folder that is no longer at the root's path: the next look decides. The files
    are under 64 bytes, so no read of a file stops the look first."""
    root = Path(folder.root)
    replaced: list[str] = []

    def placeholder(facts: os.stat_result) -> bool:  # the look's first file, then the drive leaves
        if not replaced:
            replaced.append("root")
            root.rename(tmp_path / "drive away")
            root.mkdir()
        return False

    observer = _observer(folder, tmp_path / "data", Clock(), placeholder=placeholder)
    targets = [root / name for name in ("plan.docx", "budget.xlsx")]
    for target in targets:
        target.write_bytes(b"agenda: " + target.name.encode())

    found = observer.hinted([str(target) for target in targets]) if look == "hint" else observer.sweep()

    assert (found, replaced) == ([], ["root"])


def test_a_hint_inside_a_new_folder_records_every_file_in_it(folder: WatchedFolder, tmp_path: Path) -> None:
    """A folder moved in arrives as one hint for the folder itself."""
    moved = Path(folder.root) / "interviews"
    moved.mkdir()
    for name in ("ana.md", "ben.md"):
        (moved / name).write_bytes(EU_STUDY + name.encode())

    found = _recorded(_observer(folder, tmp_path / "data", Clock()), moved)

    assert sorted(_fields(o, "event", "path") for o in found) == [
        ("created", "interviews/ana.md"),
        ("created", "interviews/ben.md"),
    ]
