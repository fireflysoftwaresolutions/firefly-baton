"""Which folders the watcher watches natively and which by the sweep (ADR 0039 decision 7, OQ-56)."""

from __future__ import annotations

from pathlib import Path

from baton_cli.watch.limits import SYSCTL, decide, network_type


def _proc(root: Path, *, limit: int, in_use: list[int]) -> Path:
    """A /proc with the inotify limit and processes of this user holding watches."""
    (root / "sys" / "fs" / "inotify").mkdir(parents=True)
    (root / "sys" / "fs" / "inotify" / "max_user_watches").write_text(f"{limit}\n", encoding="utf-8")
    for pid, watches in enumerate(in_use, start=100):
        fdinfo = root / str(pid) / "fdinfo"
        fdinfo.mkdir(parents=True)
        lines = [f"inotify wd:{n} ino:1 sdev:1 mask:fce ignored_mask:0" for n in range(watches)]
        (fdinfo / "7").write_text("pos:\t0\nflags:\t02004000\n" + "\n".join(lines) + "\n", encoding="utf-8")
    return root


def _tree(root: Path, directories: int) -> Path:
    for n in range(directories):
        (root / f"client-{n:03d}").mkdir(parents=True)
    return root


def test_a_folder_that_needs_more_than_80_percent_of_the_free_watches_is_swept(tmp_path: Path) -> None:
    folder = _tree(tmp_path / "Shared", 90)  # 91 watches with the folder itself
    proc = _proc(tmp_path / "proc", limit=200, in_use=[50, 40])  # 110 free; 80% is 88

    mode = decide(str(folder), platform="linux", proc=proc, mounts="")

    assert (mode.mode, mode.directories, mode.limit, mode.in_use) == ("polling", 91, 200, 90)
    assert "91 directories" in (mode.reason or "")
    assert SYSCTL == "sysctl fs.inotify.max_user_watches=524288"


def test_a_folder_within_the_free_watches_is_watched_natively(tmp_path: Path) -> None:
    folder = _tree(tmp_path / "Shared", 10)

    mode = decide(str(folder), platform="linux", proc=_proc(tmp_path / "proc", limit=200, in_use=[50]), mounts="")

    assert (mode.mode, mode.reason) == ("native", None)


def test_a_network_share_is_always_swept(tmp_path: Path) -> None:
    folder = tmp_path / "mnt" / "finance"
    folder.mkdir(parents=True)
    mounts = f"/dev/sda1 / ext4 rw 0 0\n//nas/finance {tmp_path / 'mnt' / 'finance'} cifs rw 0 0\n"

    mode = decide(str(folder), platform="linux", proc=_proc(tmp_path / "proc", limit=8192, in_use=[]), mounts=mounts)

    assert (mode.mode, mode.reason) == ("polling", "a network share (cifs)")


def test_macos_names_its_network_shares_from_mount() -> None:
    mounts = "/dev/disk3s1s1 on / (apfs, sealed, local, read-only)\n//ana@nas/team on /Volumes/team (smbfs, nodev)\n"

    assert network_type("/Volumes/team/Q4/report.docx", platform="darwin", mounts=mounts) == "smbfs"
    assert network_type("/Users/ana/Documents", platform="darwin", mounts=mounts) is None


def test_windows_names_a_unc_folder_a_network_share() -> None:
    assert network_type("\\\\nas\\finance\\Q4", platform="win32", mounts="") == "unc"
