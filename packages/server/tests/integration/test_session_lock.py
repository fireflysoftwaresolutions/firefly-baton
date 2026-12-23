"""One pytest session at a time on a test server (packages/server/tests/conftest.py): a second session on the server
this session holds stops at once with the lock's message, before its first test runs and before any password of
the server's login roles changes."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from packages.server.tests.integration.conftest import NATIVE_URL_VARIABLE, REPO_ROOT, Cluster

SECOND_SESSION = """from packages.server.tests.integration.conftest import cluster  # noqa: F401


def test_reaches_the_server(cluster):
    raise AssertionError("the second session reached the server")
"""


def test_a_second_session_on_this_sessions_server_stops_before_its_first_test(cluster: Cluster, tmp_path: Path) -> None:
    second = tmp_path / "test_second_session.py"
    second.write_text(SECOND_SESSION, encoding="utf-8")

    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "packages.server.tests.conftest", "-p", "no:cacheprovider", str(second)],
        cwd=REPO_ROOT,
        env={**os.environ, NATIVE_URL_VARIABLE: cluster.dsn("postgres")},  # this session's server, as a shared one
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    output = completed.stdout + completed.stderr
    assert completed.returncode == pytest.ExitCode.USAGE_ERROR, output
    assert f"Another pytest session holds the test server {cluster.host}:{cluster.port}" in output
    assert "the second session reached the server" not in output
