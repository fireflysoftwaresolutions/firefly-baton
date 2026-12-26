"""Subprocesses the way the hosts and the CI runners start them: bounded in time, killed as a tree, logged to files."""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import IO, Self

IS_WINDOWS = sys.platform == "win32"
# How long a killed run may take to hand back its output: a process that escaped the tree kill keeps the pipes open,
# and the run's timeout must still hold.
KILL_GRACE_SECONDS = 2.0


def free_port() -> int:
    """A TCP port on 127.0.0.1 that nothing listens on right now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


def uv() -> str:
    """The uv executable that runs this workspace (ADR 0022: CI starts the server with ``uv run baton-server``)."""
    found = shutil.which("uv")
    if found is None:
        raise RuntimeError("uv is not on PATH: the end-to-end suite starts the server and the CLI through uv")
    return found


if sys.platform == "win32":
    # A process group of its own, so a timeout kills the whole tree, as Codex does with a hook that runs too long.
    _CREATION_FLAGS = subprocess.CREATE_NEW_PROCESS_GROUP
else:
    _CREATION_FLAGS = 0


def _kill_tree(process: subprocess.Popen[bytes], *, graceful: bool) -> None:
    if process.poll() is not None:
        return
    if sys.platform == "win32":
        if graceful:
            process.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, check=False)
        return
    try:
        os.killpg(process.pid, signal.SIGTERM if graceful else signal.SIGKILL)
    except ProcessLookupError:
        return


@dataclass(frozen=True)
class Completed:
    """What a bounded run produced."""

    argv: tuple[str, ...]
    returncode: int | None
    stdout: bytes
    stderr: bytes
    seconds: float
    timed_out: bool

    @property
    def stdout_text(self) -> str:
        return self.stdout.decode("utf-8", errors="replace")

    @property
    def stderr_text(self) -> str:
        return self.stderr.decode("utf-8", errors="replace")


def run(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    timeout: float,
    stdin: bytes = b"",
) -> Completed:
    """Run ``argv`` with ``stdin`` as bytes; on timeout kill its process tree and report ``timed_out``."""
    started = time.monotonic()
    process = subprocess.Popen(
        list(argv),
        cwd=cwd,
        env=dict(env),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=_CREATION_FLAGS,
        start_new_session=not IS_WINDOWS,
    )
    try:
        stdout, stderr = process.communicate(stdin, timeout=timeout)
        return Completed(tuple(argv), process.returncode, stdout, stderr, time.monotonic() - started, timed_out=False)
    except subprocess.TimeoutExpired:
        _kill_tree(process, graceful=False)
        try:
            stdout, stderr = process.communicate(timeout=KILL_GRACE_SECONDS)
        except subprocess.TimeoutExpired as escaped:
            # A process that left the tree (a new session) still holds the pipes: keep what was written, stop reading.
            stdout, stderr = escaped.stdout or b"", escaped.stderr or b""
            for pipe in (process.stdout, process.stderr):
                if pipe is not None:
                    pipe.close()
            process.wait(timeout=KILL_GRACE_SECONDS)
        return Completed(tuple(argv), None, stdout, stderr, time.monotonic() - started, timed_out=True)


class Background:
    """A long-running process (the server, a heartbeat) whose output goes to a log file, stopped as a tree."""

    def __init__(self, argv: Sequence[str], *, cwd: Path, env: Mapping[str, str], log: Path) -> None:
        self.argv = tuple(argv)
        self.log = log
        log.parent.mkdir(parents=True, exist_ok=True)
        self._log_file: IO[bytes] = log.open("wb")
        self.process = subprocess.Popen(
            list(argv),
            cwd=cwd,
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=self._log_file,
            stderr=subprocess.STDOUT,
            creationflags=_CREATION_FLAGS,
            start_new_session=not IS_WINDOWS,
        )

    def running(self) -> bool:
        return self.process.poll() is None

    def output(self) -> str:
        self._log_file.flush()
        return self.log.read_text(encoding="utf-8", errors="replace")

    def stop(self, *, grace: float = 10.0) -> int | None:
        """Ask the tree to stop, then kill it after ``grace`` seconds; returns the exit code."""
        if self.running():
            _kill_tree(self.process, graceful=True)
            try:
                self.process.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                _kill_tree(self.process, graceful=False)
                self.process.wait(timeout=grace)
        self._log_file.close()
        return self.process.returncode

    def kill(self, *, grace: float = 10.0) -> int | None:
        """Kill the tree at once, with no stop request first: the process dies as a crash takes it, mid-request."""
        _kill_tree(self.process, graceful=False)
        self.process.wait(timeout=grace)
        self._log_file.close()
        return self.process.returncode

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self.stop()
