"""The server process manager waits for readiness, stops the tree, and tells "not built" from "broken"."""

from __future__ import annotations

import signal
import sys
import time
from pathlib import Path

import pytest

from e2e.harness.errors import FeatureMissingError
from e2e.harness.server import BatonServer, ServerSettings

# A stand-in for `baton-server`: it serves GET /v1/meta on the port the settings give, as the real one will.
STAND_IN = """
import http.server, os
class Meta(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/v1/meta" else 404)
        self.end_headers()
    def log_message(self, *args):
        pass
print("serving with", os.environ["PYFLY_PROFILES_ACTIVE"], flush=True)
http.server.HTTPServer(("127.0.0.1", int(os.environ["PYFLY_SERVER_PORT"])), Meta).serve_forever()
"""


def settings() -> ServerSettings:
    return ServerSettings(
        database_url="postgresql+asyncpg://baton_app@127.0.0.1:1/baton", oidc_issuer="http://kc/realms/r"
    )


def test_starts_when_meta_answers_and_stops_the_process(tmp_path: Path) -> None:
    server = BatonServer(settings(), log=tmp_path / "server.log", command=[sys.executable, "-c", STAND_IN])
    with server:
        assert server.ready()
    assert (server.ready(), "serving with test" in (tmp_path / "server.log").read_text(encoding="utf-8")) == (
        False,
        True,
    )


def test_entering_a_started_server_is_refused_and_leaves_the_first_process_alone(tmp_path: Path) -> None:
    """``with BatonServer(...).start() as server`` would start a second process on the same port and log: it fails to
    bind, and the first outlives the test because the stop reaches only the second. The second start is refused."""
    server = BatonServer(settings(), log=tmp_path / "server.log", command=[sys.executable, "-c", STAND_IN])
    server.start(timeout=20)
    try:
        with pytest.raises(RuntimeError, match="already started"), server:
            pass
        assert server.ready()
    finally:
        server.stop()
    assert not server.ready()


def test_a_stopped_server_starts_again_as_a_restarted_replica(tmp_path: Path) -> None:
    server = BatonServer(settings(), log=tmp_path / "server.log", command=[sys.executable, "-c", STAND_IN])
    server.start(timeout=20)
    server.stop()
    with server:
        assert server.ready()
    assert not server.ready()


def test_a_missing_entry_point_means_the_server_is_not_built(tmp_path: Path) -> None:
    missing = "import sys; sys.stderr.write(\"ModuleNotFoundError: No module named 'baton_server.main'\"); sys.exit(1)"
    server = BatonServer(settings(), log=tmp_path / "server.log", command=[sys.executable, "-c", missing])
    with pytest.raises(FeatureMissingError, match="server entry point"):
        server.start(timeout=20)


def test_a_server_that_crashes_is_a_failure_not_a_missing_slice(tmp_path: Path) -> None:
    crash = "import sys; sys.stderr.write('database refused the connection'); sys.exit(3)"
    server = BatonServer(settings(), log=tmp_path / "server.log", command=[sys.executable, "-c", crash])
    with pytest.raises(RuntimeError, match="exited with 3"):
        server.start(timeout=20)
    assert server.stop() is None  # the failed start holds no process, so a retry is not refused as a second start


# The stand-in, deaf to the stop request: a replica that a kill takes down as a crash does, with no shutdown at all.
DEAF_STAND_IN = "import signal\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n" + STAND_IN


@pytest.mark.skipif(sys.platform == "win32", reason="a POSIX signal ends the process tree")
def test_a_killed_server_dies_at_once_without_its_shutdown(tmp_path: Path) -> None:
    server = BatonServer(settings(), log=tmp_path / "server.log", command=[sys.executable, "-c", DEAF_STAND_IN])
    server.start(timeout=20)
    started = time.monotonic()
    code = server.kill()
    assert time.monotonic() - started < 5.0  # no grace period: the stop request alone would wait 10 s
    assert code == -signal.SIGKILL
    assert not server.ready()
    assert server.stop() is None  # nothing left to stop


def test_the_settings_reach_the_server_under_pyflys_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYFLY_BATON_OIDC_CLIENT_SECRET", "the-developers-secret")
    environment = settings().environment()
    assert environment["PYFLY_PROFILES_ACTIVE"] == "test"
    assert (environment["PYFLY_BATON_OIDC_ISSUER"], "PYFLY_BATON_OIDC_CLIENT_SECRET" in environment) == (
        "http://kc/realms/r",
        False,
    )
    assert environment["PYFLY_BATON_PUBLIC_URL"] == f"http://127.0.0.1:{environment['PYFLY_SERVER_PORT']}"


def test_each_server_answers_health_on_a_free_management_port_of_its_own() -> None:
    """The server's default management port is 9090; two suites side by side would both bind it, so each server the
    harness starts takes a free port for its health checks, as it does for its public port."""
    first, second = settings().environment(), settings().environment()
    ports = {first["PYFLY_MANAGEMENT_SERVER_PORT"], second["PYFLY_MANAGEMENT_SERVER_PORT"]}
    assert len(ports) == 2
    assert "9090" not in ports
    assert first["PYFLY_MANAGEMENT_SERVER_PORT"] != first["PYFLY_SERVER_PORT"]


def test_a_checkpoint_directory_reaches_the_server_as_its_sink(tmp_path: Path) -> None:
    sink = tmp_path / "checkpoints"
    configured = ServerSettings(database_url="postgresql+asyncpg://baton_app@127.0.0.1:1/baton", checkpoint_sink=sink)
    environment = configured.environment()
    assert (environment["PYFLY_BATON_CHECKPOINT_SINK_KIND"], environment["PYFLY_BATON_CHECKPOINT_SINK_DIRECTORY"]) == (
        "directory",
        str(sink),
    )
    assert "PYFLY_BATON_CHECKPOINT_SINK_KIND" not in settings().environment()
