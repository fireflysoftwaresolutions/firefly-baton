"""A bounded run stays bounded: its timeout holds even when a process it started escaped the killed tree."""

from __future__ import annotations

import contextlib
import os
import signal
import sys
from pathlib import Path

import pytest

from e2e.harness import processes

# A child that starts a grandchild in a session of its own (out of reach of the tree kill) which inherits the
# child's stdout, prints the grandchild's pid, and then outlives any timeout. A git hook or a host hook that leaves
# such a process behind kept the harness's run waiting for the pipe to close, past the run's own timeout.
_ESCAPING_CHILD = """
import subprocess, sys, time
grandchild = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True
)
print(grandchild.pid, flush=True)
time.sleep(60)
"""


@pytest.mark.skipif(processes.IS_WINDOWS, reason="a new POSIX session is how the grandchild escapes the tree kill")
def test_a_timeout_holds_when_a_grandchild_keeps_the_pipes_open(tmp_path: Path) -> None:
    completed = processes.run([sys.executable, "-c", _ESCAPING_CHILD], cwd=tmp_path, env=dict(os.environ), timeout=1.0)
    grandchild = int(completed.stdout_text.split()[0])
    with contextlib.suppress(ProcessLookupError):  # it ends on its own after 60 s
        os.kill(grandchild, signal.SIGKILL)

    assert completed.timed_out
    assert completed.seconds < 10.0  # the 1 s timeout and the kill, not the grandchild's 60 s
