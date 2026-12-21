"""Check a built server image: its contract documents, its health check, and a start of the whole application.

1. **Contracts (decision D108).** Every file of ``contracts/`` that ``deploy/docker/Dockerfile.dockerignore`` lets into
   the build is in ``/app/contracts`` with the same bytes, user 10001 (the user the image runs as) can read it and
   cannot change it, and the folder holds nothing else.
2. **Health check.** The image declares a ``HEALTHCHECK``.
3. **The application starts.** On PostgreSQL 17 (the digest-pinned image of ``deploy/compose/compose.yaml``, in
   Testcontainers), a database is installed and migrated as a deployment prepares it (the end-to-end harness's
   ``BatonDatabase``); the image then runs on the same Docker network with the test profile, connected as
   ``baton_app``. The check waits until Docker reports the container healthy and ``GET /v1/meta`` answers 200 for
   the firefly-baton service, then removes the container.

Usage: uv run python -m tools.ci_image IMAGE (from the repository root, which holds the e2e harness it reuses)
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, cast

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"
DOCKERIGNORE = ROOT / "deploy" / "docker" / "Dockerfile.dockerignore"
IMAGE_CONTRACTS = "/app/contracts"
IMAGE_USER = "10001:10001"
SERVER_PORT = 8080
STARTUP_SECONDS = 180.0
DATABASE_ALIAS = "postgres"

# Runs inside the image as user 10001: every file under the folder with its SHA-256, or the error that kept it from
# being read, and whether the user could write it.
PROBE = """
import hashlib, json, os, sys
root = sys.argv[1]
found = {}
for folder, _, names in os.walk(root):
    for name in names:
        path = os.path.join(folder, name)
        relative = os.path.relpath(path, root).replace(os.sep, "/")
        try:
            with open(path, "rb") as file:
                digest = hashlib.sha256(file.read()).hexdigest()
            found[relative] = {"sha256": digest, "writable": os.access(path, os.W_OK)}
        except OSError as error:
            found[relative] = {"error": f"{type(error).__name__}: {error.strerror}"}
print(json.dumps(found, sort_keys=True))
"""


class ImageCheckError(RuntimeError):
    """The image failed a check; the message says which and why."""


def allowed_contract_patterns(dockerignore: str) -> list[str]:
    """The ``contracts/`` paths a ``*``-first dockerignore lets in: ``!contracts/…`` lines, folders ending in ``/``."""
    patterns: list[str] = []
    for raw in dockerignore.splitlines():
        line = raw.strip()
        if line.startswith("!contracts/"):
            patterns.append(line[len("!contracts/") :])
    return patterns


def expected_contracts(contracts: Path, patterns: Sequence[str]) -> dict[str, str]:
    """The SHA-256 of every file under ``contracts`` that one of ``patterns`` lets into the image."""
    expected: dict[str, str] = {}
    for file in sorted(contracts.rglob("*")):
        if not file.is_file():
            continue
        relative = file.relative_to(contracts).as_posix()
        if "__pycache__" in relative.split("/"):
            continue
        if any(
            relative.startswith(pattern) if pattern.endswith("/") else fnmatch.fnmatchcase(relative, pattern)
            for pattern in patterns
        ):
            expected[relative] = hashlib.sha256(file.read_bytes()).hexdigest()
    return expected


def contract_problems(expected: Mapping[str, str], found: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """What is wrong with the image's contract documents, one line per file, in path order."""
    problems: list[str] = []
    for path in sorted(expected.keys() | found.keys()):
        if path not in found:
            problems.append(f"{IMAGE_CONTRACTS}/{path} is missing")
            continue
        entry = found[path]
        if path not in expected:
            problems.append(f"{IMAGE_CONTRACTS}/{path} is in the image but not in contracts/")
        elif "error" in entry:
            problems.append(f"{IMAGE_CONTRACTS}/{path} cannot be read by user {IMAGE_USER}: {entry['error']}")
        elif entry.get("sha256") != expected[path]:
            problems.append(f"{IMAGE_CONTRACTS}/{path} differs from contracts/{path}")
        elif entry.get("writable"):
            problems.append(f"{IMAGE_CONTRACTS}/{path} can be changed by user {IMAGE_USER}")
    return problems


@dataclass(frozen=True)
class Health:
    running: bool
    status: str
    exit_code: int

    @classmethod
    def from_state(cls, state: Mapping[str, Any]) -> Health:
        """From ``docker inspect``'s ``.State``; ``status`` is ``none`` when the image declares no health check."""
        health = state.get("Health")
        status = cast(Mapping[str, Any], health).get("Status", "none") if isinstance(health, Mapping) else "none"
        return cls(bool(state.get("Running")), str(status), int(state.get("ExitCode", 0)))

    def settled(self) -> bool:
        return not self.running or self.status in {"healthy", "unhealthy"}


def _docker(*arguments: str, env: Mapping[str, str] | None = None, check: bool = True) -> str:
    completed = subprocess.run(
        ["docker", *arguments], capture_output=True, text=True, env=dict(env) if env else None, check=False
    )
    if check and completed.returncode != 0:
        raise ImageCheckError(f"docker {arguments[0]} failed: {completed.stderr.strip()}")
    return completed.stdout


def check_contracts(image: str) -> list[str]:
    patterns = allowed_contract_patterns(DOCKERIGNORE.read_text(encoding="utf-8"))
    output = _docker(
        "run", "--rm", "--network", "none", "--user", IMAGE_USER, "--entrypoint", "python", image,
        "-c", PROBE, IMAGE_CONTRACTS,
    )  # fmt: skip
    found = cast(dict[str, dict[str, Any]], json.loads(output))
    problems = contract_problems(expected_contracts(CONTRACTS, patterns), found)
    if not problems:
        print(f"contracts: {len(found)} documents in {IMAGE_CONTRACTS}, readable and read-only for user {IMAGE_USER}")
    return problems


def check_healthcheck(image: str) -> list[str]:
    declared = json.loads(_docker("image", "inspect", "--format", "{{json .Config.Healthcheck}}", image))
    if not isinstance(declared, dict) or not cast(dict[str, Any], declared).get("Test"):
        return ["the image declares no HEALTHCHECK"]
    print(f"health check: {' '.join(cast(list[str], cast(dict[str, Any], declared)['Test']))[:120]}")
    return []


@contextmanager
def _prepared_database() -> Generator[tuple[str, str]]:
    """A docker network and the application URL of a migrated database on it, reachable as ``postgres:5432``."""
    from testcontainers.community.postgres import PostgresContainer
    from testcontainers.core.network import Network

    from e2e.harness.paths import compose_image
    from e2e.harness.postgres import BatonDatabase, PostgresEndpoint
    from e2e.harness.server import base_environment

    with Network() as network:
        container = PostgresContainer(
            compose_image("postgres"),
            username="postgres",
            password=secrets.token_hex(16),
            dbname="postgres",
            driver=None,
        )
        container.with_env("POSTGRES_INITDB_ARGS", "--encoding=UTF8 --locale=C.UTF-8")
        container.with_network(network).with_network_aliases(DATABASE_ALIAS)
        with container, tempfile.TemporaryDirectory(prefix="baton-image-") as logs:
            endpoint = PostgresEndpoint(
                host=container.get_container_host_ip(),
                port=int(container.get_exposed_port(5432)),
                superuser="postgres",
                password=container.password,
                admin_database="postgres",
            )
            database = BatonDatabase.prepare(
                endpoint, environment=base_environment(), log=Path(logs) / "migrations.log"
            )
            inside = PostgresEndpoint(DATABASE_ALIAS, 5432, "postgres", container.password, "postgres")
            url = inside.dsn(database=database.name, user="baton_app", password=database.app_password, driver="asyncpg")
            yield network.name, url


def _meta(url: str) -> Mapping[str, Any] | None:
    try:
        with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310 - a loopback http URL
            if response.status != 200:
                return None
            return cast(Mapping[str, Any], json.loads(cast(IO[bytes], response).read()))
    except (urllib.error.URLError, OSError, ValueError):
        return None


def check_application(image: str) -> list[str]:
    with _prepared_database() as (network, database_url):
        environment = {
            **os.environ,
            "PYFLY_PROFILES_ACTIVE": "test",
            "PYFLY_DATA_RELATIONAL_URL": database_url,
            "PYFLY_BATON_PUBLIC_URL": f"http://127.0.0.1:{SERVER_PORT}",
        }
        container = _docker(
            "run", "--detach", "--network", network, "--publish", f"127.0.0.1::{SERVER_PORT}",
            "--env", "PYFLY_PROFILES_ACTIVE", "--env", "PYFLY_DATA_RELATIONAL_URL", "--env", "PYFLY_BATON_PUBLIC_URL",
            image,
            env=environment,
        ).strip()  # fmt: skip
        try:
            return _wait_until_served(container)
        finally:
            _docker("rm", "--force", "--volumes", container, check=False)


def _wait_until_served(container: str) -> list[str]:
    deadline = time.monotonic() + STARTUP_SECONDS
    health = Health(running=True, status="starting", exit_code=0)
    while time.monotonic() < deadline:
        health = Health.from_state(json.loads(_docker("inspect", "--format", "{{json .State}}", container)))
        if health.settled():
            break
        time.sleep(1)
    if health.status != "healthy":
        logs = _docker("logs", "--tail", "60", container, check=False)
        state = "exited with " + str(health.exit_code) if not health.running else f"is {health.status}"
        return [f"the application container {state} after starting on PostgreSQL 17 (test profile):\n{logs}"]
    address = _docker("port", container, f"{SERVER_PORT}/tcp").splitlines()[0].strip()
    meta = _meta(f"http://{address}/v1/meta")
    if meta is None or meta.get("service") != "firefly-baton":
        return [f"GET /v1/meta on the healthy container did not answer the firefly-baton service: {meta!r}"]
    print(f"application: healthy on PostgreSQL 17 with the test profile; GET /v1/meta answers {meta['service']}")
    return []


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    image = arguments[0]
    try:
        problems = check_contracts(image) + check_healthcheck(image)
        if not problems:
            problems = check_application(image)
    except ImageCheckError as error:
        problems = [str(error)]
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
