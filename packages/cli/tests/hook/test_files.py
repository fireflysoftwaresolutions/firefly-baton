"""The data directory and the private JSON files of the hook path (ADR 0022 point 8, C-DX-09)."""

from __future__ import annotations

import os
import stat
import sys
import threading
from pathlib import Path

import platformdirs
import pytest

from baton_cli.hook.files import FileLock, data_dir, ensure_private_dir, read_json, write_json


def test_the_override_names_the_data_directory(tmp_path: Path) -> None:
    assert data_dir({"BATON_DATA_DIR": str(tmp_path / "state")}) == tmp_path / "state"


def test_without_an_override_it_is_the_platform_user_state_directory() -> None:
    environment = {key: value for key, value in os.environ.items() if key != "BATON_DATA_DIR"}

    assert data_dir(environment) == Path(platformdirs.user_state_dir("firefly-baton", appauthor=False))


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits; Windows relies on the profile ACL")
def test_the_private_directory_is_user_only_even_when_it_existed(tmp_path: Path) -> None:
    target = tmp_path / "state"
    target.mkdir(mode=0o755)

    ensure_private_dir(target)

    assert stat.S_IMODE(target.stat().st_mode) == 0o700


def test_json_files_round_trip_and_a_missing_file_reads_as_none(tmp_path: Path) -> None:
    path = tmp_path / "a" / "state.json"

    assert read_json(path) is None
    write_json(path, {"seq": 3, "name": "Ana María"})

    assert read_json(path) == {"seq": 3, "name": "Ana María"}


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_json_files_are_written_user_only(tmp_path: Path) -> None:
    path = tmp_path / "state.json"

    write_json(path, {"a": 1})

    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_a_corrupt_or_non_object_file_reads_as_none(tmp_path: Path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    listing = tmp_path / "list.json"
    listing.write_text("[1, 2]", encoding="utf-8")

    assert read_json(broken) is None
    assert read_json(listing) is None


def test_the_lock_serializes_read_modify_write(tmp_path: Path) -> None:
    path = tmp_path / "counter.json"
    write_json(path, {"n": 0})

    def bump() -> None:
        for _ in range(25):
            with FileLock(tmp_path / "counter.lock"):
                current = read_json(path) or {}
                value = current["n"]
                assert isinstance(value, int)
                write_json(path, {"n": value + 1})

    threads = [threading.Thread(target=bump) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert read_json(path) == {"n": 100}


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX symbolic links")
def test_a_lock_file_planted_as_a_symlink_is_never_followed(tmp_path: Path) -> None:
    """A lock is never opened through a link: a link in the data directory cannot make baton create or open a file
    elsewhere (the rotation lock among them)."""
    target = tmp_path / "elsewhere" / "victim"
    target.parent.mkdir()
    lock = tmp_path / "data" / "rotation" / ".origin.lock"
    lock.parent.mkdir(parents=True)
    lock.symlink_to(target)

    with pytest.raises(OSError, match="symbolic link"), FileLock(lock, timeout=0.1):
        pass

    assert not target.exists()
