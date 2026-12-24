"""The agent host's process, which a session's heartbeat follows (UC-6, ADR 0022 point 11).

The session-start hook finds the host while its launchers still run: on Windows ``cmd.exe`` and ``baton.exe`` end
right after the hook, and Windows never reparents, so a heartbeat that looked for the host itself could find only a
launcher that is already gone. The heartbeat then watches that host. On Windows, which reuses process ids, the watch
holds a handle to the host from the heartbeat's start, so a later process given the same id never passes for it; and
the hook hands the heartbeat its own start, so a process given the id between the two does not either.

Only the standard library: the hook imports this module (contracts/hooks.md, the light start path).
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

_PASS_THROUGH = frozenset(
    {
        "sh",
        "bash",
        "zsh",
        "dash",
        "fish",
        "ksh",
        "tcsh",
        "pwsh",
        "powershell",
        "cmd",
        "conhost",
        "baton",
        "python",
        "python3",
        "uv",
        "uvx",
        "env",
    }
)
_SYNCHRONIZE = 0x00100000
_QUERY_LIMITED_INFORMATION = 0x1000
_WAIT_TIMEOUT = 0x102


def find_host(parent: int, info: Callable[[int], tuple[int, str] | None]) -> int:
    """The agent host's process: walk up past shells, launchers and Python from the hook's parent."""
    pid = parent
    for _ in range(8):
        found = info(pid)
        if found is None:
            return pid
        ppid, name = found
        base = Path(name).name.lower().removesuffix(".exe")
        if base not in _PASS_THROUGH and not base.startswith("python"):
            return pid
        if ppid <= 1:
            return pid
        pid = ppid
    return pid


def process_info(pid: int) -> tuple[int, str] | None:
    """``(parent pid, program name)`` of a process, or None when it is gone."""
    if sys.platform.startswith("linux"):
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        name = stat[stat.index("(") + 1 : stat.rindex(")")]
        return int(stat[stat.rindex(")") + 2 :].split()[1]), name
    if sys.platform == "win32":
        return _windows_process_info(pid)
    import subprocess

    command = ["ps", "-o", "ppid=,comm=", "-p", str(pid)]
    found = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603 (fixed arguments)
    fields = found.stdout.strip().split(None, 1)
    return (int(fields[0]), fields[1]) if len(fields) == 2 else None


def own_start() -> int | None:
    """This process's creation time as Windows counts it (100-nanosecond units), or None elsewhere: the hook hands
    it to the heartbeat, since the host it found started before the hook did."""
    if sys.platform != "win32":
        return None
    kernel = _kernel32()
    return _created(kernel, kernel.GetCurrentProcess())


class HostWatch:
    """Whether the host still runs. On Windows the watch opens a handle to the host when it starts and asks that
    handle, never the id again; a process created after the hook that found the host (``hook_started``), or after
    this one, is not the host, so an id Windows reused before the watch began is refused too."""

    def __init__(self, pid: int, *, hook_started: int | None = None) -> None:
        self.pid = pid
        self._handle = _open_host(pid, hook_started) if sys.platform == "win32" else None

    def alive(self) -> bool:
        if sys.platform == "win32":
            return self._handle is not None and bool(_kernel32().WaitForSingleObject(self._handle, 0) == _WAIT_TIMEOUT)
        from baton_cli.hook.entry import process_alive

        return process_alive(self.pid)


def _kernel32() -> Any:
    """kernel32 with the signatures this module calls, so 64-bit handles are never cut to 32 bits."""
    if sys.platform != "win32":
        raise OSError("kernel32 exists on Windows only")
    import ctypes
    from ctypes import wintypes

    kernel: Any = ctypes.WinDLL("kernel32", use_last_error=True)
    times = ctypes.POINTER(wintypes.FILETIME)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetCurrentProcess.argtypes = ()
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, times, times, times, times)
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    return kernel


def _open_host(pid: int, hook_started: int | None) -> int | None:
    """A handle to ``pid`` kept for the watch's life, or None when it is gone or started after the hook or this
    process."""
    if sys.platform != "win32":
        return None
    kernel = _kernel32()
    handle = kernel.OpenProcess(_SYNCHRONIZE | _QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    host, own = _created(kernel, handle), _created(kernel, kernel.GetCurrentProcess())
    if host is None or own is None or host > own or (hook_started is not None and host > hook_started):
        kernel.CloseHandle(handle)
        return None
    return int(handle)


def _created(kernel: Any, handle: int) -> int | None:
    """A process's creation time in 100-nanosecond units, or None when Windows does not say."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    created, ended, in_kernel, in_user = (wintypes.FILETIME() for _ in range(4))
    if not kernel.GetProcessTimes(
        handle, ctypes.byref(created), ctypes.byref(ended), ctypes.byref(in_kernel), ctypes.byref(in_user)
    ):
        return None
    return (created.dwHighDateTime << 32) | created.dwLowDateTime


def _windows_process_info(pid: int) -> tuple[int, str] | None:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = (
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        )

    kernel: Any = ctypes.windll.kernel32
    snapshot = kernel.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if snapshot in (-1, 0):
        return None
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        ok = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            if entry.th32ProcessID == pid:
                return int(entry.th32ParentProcessID), str(entry.szExeFile)
            ok = kernel.Process32NextW(snapshot, ctypes.byref(entry))
        return None
    finally:
        kernel.CloseHandle(snapshot)
