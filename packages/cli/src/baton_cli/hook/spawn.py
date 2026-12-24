"""Start a background baton process that outlives the hook (ADR 0022 point 11).

The heartbeat and the replay run detached: a new session on POSIX; on Windows ``DETACHED_PROCESS`` and
``CREATE_NEW_PROCESS_GROUP``, plus ``CREATE_BREAKAWAY_FROM_JOB`` because Codex kills a hook's process tree on
timeout. When the job refuses breakaway, the process starts inside the job and the session falls back to
call-based liveness, which ``baton doctor`` reports.
"""

from __future__ import annotations

import os
import sys

_DETACHED_PROCESS = 0x00000008
_CREATE_NEW_PROCESS_GROUP = 0x00000200
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000
_CREATE_NO_WINDOW = 0x08000000


def baton_command(*arguments: str) -> list[str]:
    """The command that runs ``baton <arguments>`` with this installation's own interpreter."""
    return [sys.executable, "-m", "baton_cli", *arguments]


def spawn_detached(command: list[str], *, environment: dict[str, str] | None = None) -> tuple[int, bool] | None:
    """Start ``command`` detached; return ``(pid, broke_away)``, or None when it could not start."""
    import subprocess  # only when a hook starts the heartbeat or a replay

    common: dict[str, object] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        "env": environment,
        "cwd": os.path.expanduser("~"),
    }
    if sys.platform == "win32":
        base = _DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP | _CREATE_NO_WINDOW
        try:
            process = subprocess.Popen(command, creationflags=base | _CREATE_BREAKAWAY_FROM_JOB, **common)  # type: ignore[call-overload]  # noqa: S603
            return process.pid, True
        except OSError:
            try:
                process = subprocess.Popen(command, creationflags=base, **common)  # type: ignore[call-overload]  # noqa: S603
                return process.pid, False
            except OSError:
                return None
    try:
        process = subprocess.Popen(command, start_new_session=True, **common)  # type: ignore[call-overload]  # noqa: S603
    except OSError:
        return None
    return process.pid, True
