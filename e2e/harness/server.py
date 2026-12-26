"""The baton server started from source, as every CI runner starts it (ADR 0022, decision 12: ``uv run baton-server``).

Settings go through the environment with pyfly's binding (Backend engineer): ``PYFLY_DATA_RELATIONAL_URL``,
``PYFLY_SERVER_HOST``, ``PYFLY_SERVER_PORT``, ``PYFLY_PROFILES_ACTIVE=test``, and baton's own keys under
``PYFLY_BATON_*`` (public origin, OIDC client, trusted proxies). The deployment's organization is created by the
server-side ``baton-server bootstrap`` command; the bootstrap subject's first console sign-in makes it the admin.

Several processes on one database are replicas of one deployment (abuse case AB-14). The log of each process is kept
for the log scan of abuse case AB-61.
"""

from __future__ import annotations

import os
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Self

import httpx

from e2e.harness import processes
from e2e.harness.errors import FeatureMissingError
from e2e.harness.paths import REPO_ROOT

STARTUP_SECONDS = 90.0
COMMAND_SECONDS = 120.0
# The developer's own settings never reach the server under test.
_PRIVATE_PREFIXES = ("PYFLY_", "BATON_")
_NOT_BUILT = ("No module named 'baton_server", "No such command", "invalid choice")


def base_environment() -> dict[str, str]:
    """The current environment without any ``PYFLY_*`` or ``BATON_*`` setting, and with UTF-8 standard streams."""
    environment = {key: value for key, value in os.environ.items() if not key.startswith(_PRIVATE_PREFIXES)}
    environment["PYTHONUTF8"] = "1"
    return environment


@dataclass(frozen=True)
class ServerSettings:
    database_url: str
    port: int = field(default_factory=processes.free_port)
    # The actuator's own port: the server's default (9090) would be shared by every suite running on the machine.
    management_port: int = field(default_factory=processes.free_port)
    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: str | None = None
    trusted_proxies: str = "127.0.0.1"
    # Where journal checkpoints are archived outside the database (``baton.checkpoint-sink``); without one the server
    # verifies no chain (``sink_unreadable``).
    checkpoint_sink: Path | None = None
    extra: Mapping[str, str] = field(default_factory=dict[str, str])

    @property
    def public_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def environment(self) -> dict[str, str]:
        environment = base_environment()
        environment.update(
            {
                "PYFLY_PROFILES_ACTIVE": "test",
                "PYFLY_DATA_RELATIONAL_URL": self.database_url,
                "PYFLY_SERVER_HOST": "127.0.0.1",
                "PYFLY_SERVER_PORT": str(self.port),
                "PYFLY_MANAGEMENT_SERVER_PORT": str(self.management_port),
                "PYFLY_BATON_PUBLIC_URL": self.public_url,
                "PYFLY_BATON_TRUSTED_PROXIES": self.trusted_proxies,
            }
        )
        if self.oidc_issuer is not None:
            environment["PYFLY_BATON_OIDC_ISSUER"] = self.oidc_issuer
        if self.oidc_client_id is not None:
            environment["PYFLY_BATON_OIDC_CLIENT_ID"] = self.oidc_client_id
        if self.oidc_client_secret is not None:
            environment["PYFLY_BATON_OIDC_CLIENT_SECRET"] = self.oidc_client_secret
        if self.checkpoint_sink is not None:
            environment["PYFLY_BATON_CHECKPOINT_SINK_KIND"] = "directory"
            environment["PYFLY_BATON_CHECKPOINT_SINK_DIRECTORY"] = str(self.checkpoint_sink)
        environment.update(self.extra)
        return environment


def _raise_if_not_built(output: str, what: str) -> None:
    if any(marker in output for marker in _NOT_BUILT):
        raise FeatureMissingError(f"{what} is not built yet")


class BatonServer:
    """One server process. ``command`` replaces ``uv run baton-server`` only in the harness's own tests."""

    def __init__(self, settings: ServerSettings, *, log: Path, command: Sequence[str] | None = None) -> None:
        self.settings = settings
        self.log = log
        self.command = tuple(command) if command else (processes.uv(), "run", "--frozen", "--no-sync", "baton-server")
        self._process: processes.Background | None = None

    @property
    def url(self) -> str:
        return self.settings.public_url

    def start(self, *, timeout: float = STARTUP_SECONDS) -> Self:
        """Start the process and wait until it answers. Refused while this server holds a process: a second one on
        the same port and log fails to bind, the first answers its readiness check, and ``stop`` reaches only the
        second, so the first outlives the test. Enter the server with ``with`` or call ``start`` and ``stop``, never
        both; ``stop`` first to start it again."""
        if self._process is not None:
            raise RuntimeError(
                f"baton-server is already started on {self.url}; enter BatonServer with `with` or call start() and "
                "stop(), never both, and stop() it before starting it again"
            )
        process = processes.Background(self.command, cwd=REPO_ROOT, env=self.settings.environment(), log=self.log)
        self._process = process
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not process.running():
                output = process.output()
                self._release(process)
                _raise_if_not_built(output, "the server entry point (baton_server.main)")
                raise RuntimeError(
                    f"baton-server exited with {process.process.returncode} before it was ready; {self.log}"
                )
            if self.ready():
                return self
            time.sleep(0.2)
        self._release(process)
        raise RuntimeError(f"baton-server was not ready within {timeout:g} s; see {self.log}")

    def _release(self, process: processes.Background) -> None:
        """Stop a process that never became ready and hold none, so the server can be started again."""
        process.stop()
        self._process = None

    def ready(self) -> bool:
        try:
            return httpx.get(f"{self.url}/v1/meta", timeout=2).status_code == 200
        except httpx.HTTPError:
            return False

    def stop(self) -> int | None:
        if self._process is None:
            return None
        code = self._process.stop()
        self._process = None
        return code

    def kill(self) -> int | None:
        """Kill the process at once, as a crashed replica dies: no shutdown, its open transactions left to the
        database to roll back."""
        if self._process is None:
            return None
        code = self._process.kill()
        self._process = None
        return code

    def output(self) -> str:
        return self._process.output() if self._process is not None else self.log.read_text(encoding="utf-8")

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self.stop()


def run_job(settings: ServerSettings, name: str, *, command: Sequence[str] | None = None) -> processes.Completed:
    """``baton-server job run <name>``: one scheduled job once, as the scheduler runs it, on the deployment's database
    (``baton-server job ls`` lists the names). A scenario runs an hourly or daily job now instead of waiting for it."""
    argv = [*(command or (processes.uv(), "run", "--frozen", "--no-sync", "baton-server")), "job", "run", name]
    completed = processes.run(argv, cwd=REPO_ROOT, env=settings.environment(), timeout=COMMAND_SECONDS)
    output = completed.stdout_text + completed.stderr_text
    _raise_if_not_built(output, f"baton-server job run {name}")
    if completed.timed_out or completed.returncode != 0:
        raise RuntimeError(f"baton-server job run {name} failed (exit {completed.returncode}): {output[-2000:]}")
    return completed


def bootstrap(
    settings: ServerSettings,
    *,
    slug: str,
    name: str,
    admin_issuer: str,
    admin_subject: str,
    allow_additional: bool = False,
    command: Sequence[str] | None = None,
) -> processes.Completed:
    """``baton-server bootstrap``: the organization, its default team and the single-use admin binding."""
    argv = [*(command or (processes.uv(), "run", "--frozen", "--no-sync", "baton-server")), "bootstrap"]
    argv += ["--slug", slug, "--name", name, "--admin-issuer", admin_issuer, "--admin-subject", admin_subject]
    if allow_additional:
        argv.append("--allow-additional")
    completed = processes.run(argv, cwd=REPO_ROOT, env=settings.environment(), timeout=COMMAND_SECONDS)
    output = completed.stdout_text + completed.stderr_text
    _raise_if_not_built(output, "baton-server bootstrap")
    if completed.timed_out or completed.returncode != 0:
        raise RuntimeError(f"baton-server bootstrap failed (exit {completed.returncode}): {output[-2000:]}")
    return completed
