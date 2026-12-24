"""``baton heartbeat``: the detached process that keeps a host session's leases alive (UC-6, ADR 0022 point 11).

Started by the session-start hook. Every 30 seconds it renews the session (``POST …/heartbeat``, 5-second budget,
retried at the next interval), says whether hooks ran since the last beat, and sends the outage buffer when there
is one. It stops when the host process ends (a crash or a closed window: the leases then expire), when the session
ends, or when the server no longer knows the session or the token.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from baton_cli.context import Context
from baton_cli.hook.entry import problem_slug
from baton_cli.hook.files import read_json
from baton_cli.hook.origin import environment_token
from baton_cli.hook.secrets import device_item, read_secret, session_item
from baton_cli.hook.transport import Unreachable, call

INTERVAL = 30.0
BUDGET = 5.0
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


def main(context: Context, *, cache: str, parent: int) -> int:
    cache_file = Path(cache)
    host = find_host(parent, process_info)
    cache_file.with_suffix(".pid").write_text(f"{os.getpid()}\n", encoding="utf-8")
    try:
        return run(cache_file, host, context.environment, replay=lambda origin: replay_if_buffered(context, origin))
    finally:
        cache_file.with_suffix(".pid").unlink(missing_ok=True)


def run(
    cache_file: Path,
    host: int,
    environment: dict[str, str],
    *,
    alive: Callable[[int], bool] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    replay: Callable[[str], None] | None = None,
    beats: int | None = None,
) -> int:
    """Beat until the host or the session ends; ``beats`` bounds the loop in tests."""
    from baton_cli.hook.entry import process_alive

    is_alive = alive or process_alive
    seen = -1
    count = 0
    while beats is None or count < beats:
        count += 1
        data = read_json(cache_file) or {}
        session, origin = data.get("session"), data.get("origin")
        if data.get("ended") or not isinstance(session, str) or not isinstance(origin, str) or not is_alive(host):
            return 0
        token = environment_token(environment) or read_secret(session_item(origin, session), environment)
        token = token or read_secret(device_item(origin), environment)
        if not token:
            return 0
        seq = data.get("seq") if isinstance(data.get("seq"), int) else 0
        repo = cast(dict[str, Any], data.get("repo") or {})
        body: dict[str, object] = {"activity": seq != seen and seen >= 0}
        if isinstance(repo.get("branch"), str):
            body["branch"] = repo["branch"]
        seen = cast(int, seq)
        try:
            answer = call(
                "POST",
                origin,
                f"/v1/sessions/{session}/heartbeat",
                token=token,
                environment=environment,
                body=body,
                budget=BUDGET,
                connect=1.0,
            )
        except Unreachable:
            answer = None
        if answer is not None and answer.status == 409 and problem_slug(answer) == "session-ended":
            _record_server_end(cache_file, session)  # the next hook starts a new session (ADR 0037 decision 3)
            return 0
        if answer is not None and answer.status in (401, 403, 404):
            return 0  # the session ended on the server, or the token was revoked
        if answer is not None and answer.status in (200, 204) and replay is not None:
            replay(origin)
        sleep(INTERVAL)
    return 0


def _record_server_end(cache_file: Path, session: str) -> None:
    """Keep in the session cache that the server ended ``session``, under the cache's lock."""
    from baton_cli.hook.cache import SessionCache

    cache = SessionCache(cache_file, read_json(cache_file) or {})
    cache.update(lambda data: data.update(server_ended=session) if data.get("session") == session else None)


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
    command = ["ps", "-o", "ppid=,comm=", "-p", str(pid)]
    found = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603 (fixed arguments)
    fields = found.stdout.strip().split(None, 1)
    return (int(fields[0]), fields[1]) if len(fields) == 2 else None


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

    kernel: Any = ctypes.windll.kernel32  # type: ignore[attr-defined]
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


def replay_if_buffered(context: Context, origin: str) -> None:
    """Send the outage buffer when it holds events; quietly, since nobody reads a detached process's output."""
    import io

    from baton_cli.hook.buffer import OutageBuffer
    from baton_cli.hook.origin import load_logins
    from baton_cli.replay import main as replay

    login = load_logins(context.data)[1].get(origin)
    organization = login.organization_id if login else ("environment" if environment_token(context.environment) else "")
    if organization and OutageBuffer(context.data, organization).pending(now=time.time()):
        quiet = Context(context.environment, out=io.StringIO(), err=io.StringIO())
        replay(quiet, origin=origin)
