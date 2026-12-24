"""Native watching or the sweep, per folder (ADR 0039 decision 7, OQ-56).

Supported: folders of up to 50,000 directories and 500,000 files per device. A network share (NFS, SMB, AFP,
WebDAV) is always watched by the 5-minute sweep: its change events are unreliable and polling it natively costs about
ten times the CPU. On Linux, inotify needs one watch per directory and counts them against
``fs.inotify.max_user_watches``; before watching, the watcher counts the folder's directories and the watches this
user already holds (``/proc/<pid>/fdinfo``), and a folder that needs more than 80% of what is free is swept
instead. ``baton doctor`` then names the limit, the count, and the command an administrator runs.
"""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

SHARE_OF_FREE = 0.8
SUPPORTED_DIRECTORIES = 50_000
SUPPORTED_FILES = 500_000
SYSCTL = "sysctl fs.inotify.max_user_watches=524288"
PERSIST = "and keep it in /etc/sysctl.d/"
NETWORK_TYPES = frozenset(
    {"nfs", "nfs4", "cifs", "smb3", "smbfs", "afpfs", "webdav", "fuse.sshfs", "9p", "afs", "ceph", "glusterfs"}
)
DRIVE_REMOTE = 4


@dataclass(frozen=True, slots=True)
class Mode:
    mode: Literal["native", "polling"]
    reason: str | None = None
    directories: int | None = None
    limit: int | None = None
    in_use: int | None = None


def decide(root: str, *, platform: str = sys.platform, proc: Path = Path("/proc"), mounts: str | None = None) -> Mode:
    """How to watch the folder at ``root`` on this device."""
    share = network_type(root, platform=platform, mounts=mounts)
    if share is not None:
        return Mode("polling", f"a network share ({share})")
    if not platform.startswith("linux"):
        return Mode("native")
    directories = count_directories(root)
    limit = _read_int(proc / "sys" / "fs" / "inotify" / "max_user_watches")
    if limit is None:
        return Mode("native", directories=directories)
    in_use = watches_in_use(proc)
    free = max(limit - in_use, 0)
    if directories > SHARE_OF_FREE * free:
        reason = (
            f"{directories} directories need more than 80% of the {free} free inotify watches "
            f"(fs.inotify.max_user_watches is {limit}, {in_use} in use)"
        )
        return Mode("polling", reason, directories, limit, in_use)
    return Mode("native", None, directories, limit, in_use)


def count_directories(root: str) -> int:
    """The directories inotify would watch: the folder and every directory under it, links not followed."""
    count = 1
    stack = [root]
    while stack:
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    count += 1
                    stack.append(entry.path)
            except OSError:
                continue
    return count


def watches_in_use(proc: Path) -> int:
    """The inotify watches this user's processes hold, from the ``fdinfo`` files the system lets this user read."""
    total = 0
    try:
        processes = [entry for entry in proc.iterdir() if entry.name.isdigit()]
    except OSError:
        return 0
    for process in processes:
        try:
            descriptors = list((process / "fdinfo").iterdir())
        except OSError:
            continue
        for descriptor in descriptors:
            try:
                text = descriptor.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            total += sum(1 for line in text.splitlines() if line.startswith("inotify wd:"))
    return total


def network_type(root: str, *, platform: str = sys.platform, mounts: str | None = None) -> str | None:
    """The file system type when ``root`` is on a network share, else None."""
    if platform == "win32":
        if root.startswith(("\\\\", "//")):
            return "unc"
        return "remote drive" if _windows_remote_drive(root) else None
    text = mounts if mounts is not None else _mounts(platform)
    best: tuple[int, str] | None = None
    for point, kind in _mount_points(text, platform):
        inside = root == point or root.startswith(point.rstrip("/") + "/")
        if inside and (best is None or len(point) > best[0]):
            best = (len(point), kind)
    if best is None or best[1] not in NETWORK_TYPES:
        return None
    return best[1]


def _mount_points(text: str, platform: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for line in text.splitlines():
        if platform == "darwin":
            # //ana@nas/team on /Volumes/team (smbfs, nodev, nosuid, mounted by ana)
            head, separator, options = line.rpartition(" (")
            _, on, point = head.partition(" on ")
            if separator and on:
                found.append((point, options.split(",", 1)[0].strip(" )")))
        else:
            # //nas/finance /mnt/finance cifs rw 0 0 (/proc/self/mounts; spaces are written as \040)
            fields = line.split()
            if len(fields) >= 3:
                found.append((fields[1].replace("\\040", " "), fields[2]))
    return found


def _mounts(platform: str) -> str:
    if platform.startswith("linux"):
        try:
            return Path("/proc/self/mounts").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
    if platform == "darwin":
        listed = subprocess.run(["/sbin/mount"], capture_output=True, text=True, check=False)
        return listed.stdout
    return ""


def _windows_remote_drive(root: str) -> bool:
    if sys.platform != "win32":
        return False
    import ctypes

    drive = os.path.splitdrive(root)[0]
    if not drive:
        return False
    kernel = ctypes.windll.kernel32  # type: ignore[attr-defined]
    return int(kernel.GetDriveTypeW(drive + "\\")) == DRIVE_REMOTE


def _read_int(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
