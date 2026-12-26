"""Start the native PostgreSQL 17 and Keycloak that the end-to-end suite uses on the macOS and Windows runners.

Those runners have no Linux containers (ADR 0022), so their job installs PostgreSQL 17 with a SHA-pinned setup action,
which leaves its connection service file in ``PGSERVICEFILE``, and Java 21 with ``actions/setup-java`` (D64). This
script then starts Keycloak from its distribution: the version of the image that ``deploy/compose/compose.yaml``
pins, downloaded from the Keycloak release and checked against the SHA-256 recorded in ``KEYCLOAK_SHA256``, in
development mode with health checks on, as the suites start the container. Keycloak keeps running after the script
ends, until the job ends.

Last, it appends what the suite reads to the environment file (GitHub's ``$GITHUB_ENV``): ``BATON_E2E_POSTGRES_URL``,
``BATON_E2E_KEYCLOAK_URL``, ``BATON_E2E_KEYCLOAK_ADMIN`` and ``BATON_E2E_KEYCLOAK_ADMIN_PASSWORD``, which is masked in
the job log. On Linux it does nothing: there the suites start both as Testcontainers.

Usage: uv run python tools/ci_native_services.py --env-file "$GITHUB_ENV" [--work DIR]
"""

from __future__ import annotations

import argparse
import configparser
import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, cast
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILE = ROOT / "deploy" / "compose" / "compose.yaml"
# The SHA-256 of each Keycloak distribution archive this script may start, from the release's published digest.
# When Dependabot moves the Keycloak image in compose.yaml, add the new version's digest here.
KEYCLOAK_SHA256: Mapping[str, str] = {
    "26.8.4": "2668ac3b86df262d3ee1356ab90610606d2648ef7f0cce7b718d62be52e9f9cd",
}
DOWNLOAD_URL = "https://github.com/keycloak/keycloak/releases/download/{version}/keycloak-{version}.tar.gz"
ADMIN = "admin"
DOWNLOAD_SECONDS = 300
STARTUP_SECONDS = 300.0
NATIVE_PLATFORMS = frozenset({"darwin", "win32"})
_KEYCLOAK_IMAGE = re.compile(r"quay\.io/keycloak/keycloak:(\d+\.\d+\.\d+)@sha256:")


class ServiceError(RuntimeError):
    """A native service could not be prepared; the message says what to do."""


@dataclass(frozen=True)
class Keycloak:
    url: str
    admin: str
    password: str


def keycloak_version(compose: str) -> str:
    """The Keycloak version of the digest-pinned image in the compose file's text."""
    found = _KEYCLOAK_IMAGE.search(compose)
    if found is None:
        raise ServiceError("deploy/compose/compose.yaml pins no quay.io/keycloak/keycloak:<version>@sha256 image")
    return found.group(1)


def expected_sha256(version: str) -> str:
    try:
        return KEYCLOAK_SHA256[version]
    except KeyError:
        raise ServiceError(
            f"Keycloak {version} has no recorded SHA-256: add the digest of keycloak-{version}.tar.gz from its "
            "release to KEYCLOAK_SHA256 in tools/ci_native_services.py"
        ) from None


def postgres_url(service_file: Path) -> str:
    """The superuser URL of the server the setup action started, from its connection service file."""
    parser = configparser.ConfigParser(interpolation=None)
    if not parser.read(service_file, encoding="utf-8") or not parser.sections():
        raise ServiceError(f"{service_file} is no PostgreSQL connection service file")
    service = parser[parser.sections()[0]]
    user = quote(service["user"], safe="")
    password = quote(service.get("password", ""), safe="")
    database = quote(service.get("dbname", "postgres"), safe="")
    return f"postgresql://{user}:{password}@{service.get('host', 'localhost')}:{service.get('port', '5432')}/{database}"


def verified_archive(archive: Path, sha256: str) -> Path:
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest != sha256:
        archive.unlink()
        raise ServiceError(f"{archive.name} has SHA-256 {digest}, expected {sha256}: the download was removed")
    return archive


def download(version: str, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    archive = folder / f"keycloak-{version}.tar.gz"
    url = DOWNLOAD_URL.format(version=version)
    # A fixed https download URL built from the pinned Keycloak version.
    # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
    with urllib.request.urlopen(url, timeout=DOWNLOAD_SECONDS) as response:  # noqa: S310 - a fixed https URL
        archive.write_bytes(cast(IO[bytes], response).read())
    return verified_archive(archive, expected_sha256(version))


def extract(archive: Path, folder: Path, version: str) -> Path:
    # filter="data" refuses absolute paths, "..", links out of the folder and special files; the SHA-256 was checked.
    # nosemgrep: trailofbits.python.tarfile-extractall-traversal.tarfile-extractall-traversal
    with tarfile.open(archive) as bundle:
        bundle.extractall(folder, filter="data")
    home = folder / f"keycloak-{version}"
    if not home.is_dir():
        raise ServiceError(f"{archive.name} has no keycloak-{version}/ folder")
    return home


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


def start_command(home: Path, platform: str, http_port: int, management_port: int) -> list[str]:
    """Keycloak in development mode on loopback ports, as ``start-dev`` runs in the container."""
    options = [
        "start-dev",
        f"--http-port={http_port}",
        f"--http-management-port={management_port}",
        "--health-enabled=true",
    ]
    if platform == "win32":
        return ["cmd.exe", "/c", str(home / "bin" / "kc.bat"), *options]
    return [str(home / "bin" / "kc.sh"), *options]


def is_ready(answer: bytes) -> bool:
    """Whether Keycloak's readiness answer says UP."""
    try:
        document: Any = json.loads(answer)
    except ValueError:
        return False
    return isinstance(document, dict) and cast(dict[str, Any], document).get("status") == "UP"


def _probe(url: str) -> bytes | None:
    try:
        # The loopback URL of the Keycloak this tool started.
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310 - a loopback http URL
            return cast(IO[bytes], response).read()
    except (urllib.error.URLError, OSError):
        return None


def _detached() -> dict[str, Any]:
    """Popen options that keep Keycloak running after this script, and its step, end."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS}
    return {"start_new_session": True}


def start_keycloak(home: Path, platform: str, log: Path) -> Keycloak:
    http_port, management_port = free_port(), free_port()
    password = secrets.token_urlsafe(24)
    environment = {
        **os.environ,
        "KC_BOOTSTRAP_ADMIN_USERNAME": ADMIN,
        "KC_BOOTSTRAP_ADMIN_PASSWORD": password,
    }
    output = log.open("wb")
    process = subprocess.Popen(
        start_command(home, platform, http_port, management_port),
        cwd=home,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=output,
        stderr=subprocess.STDOUT,
        **_detached(),
    )
    readiness = f"http://127.0.0.1:{management_port}/health/ready"
    deadline = time.monotonic() + STARTUP_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise ServiceError(f"Keycloak exited with {process.returncode} before it was ready; see {log}")
        answer = _probe(readiness)
        if answer is not None and is_ready(answer):
            return Keycloak(f"http://127.0.0.1:{http_port}", ADMIN, password)
        time.sleep(1)
    process.kill()
    raise ServiceError(f"Keycloak was not ready within {STARTUP_SECONDS:g} s; see {log}")


def environment_lines(postgres: str, keycloak: Keycloak) -> list[str]:
    return [
        f"BATON_E2E_POSTGRES_URL={postgres}",
        f"BATON_E2E_KEYCLOAK_URL={keycloak.url}",
        f"BATON_E2E_KEYCLOAK_ADMIN={keycloak.admin}",
        f"BATON_E2E_KEYCLOAK_ADMIN_PASSWORD={keycloak.password}",
    ]


def prepare(
    platform: str,
    environment: Mapping[str, str],
    work: Path,
    *,
    start: Callable[[Path, str, Path], Keycloak] = start_keycloak,
    fetch: Callable[[str, Path], Path] = download,
) -> list[str] | None:
    """The environment lines for the suite, or None where the suites use Testcontainers."""
    if platform not in NATIVE_PLATFORMS:
        return None
    service_file = environment.get("PGSERVICEFILE")
    if not service_file:
        raise ServiceError("PGSERVICEFILE is not set: the PostgreSQL 17 setup step must run first")
    postgres = postgres_url(Path(service_file))
    version = keycloak_version(COMPOSE_FILE.read_text(encoding="utf-8"))
    home = extract(fetch(version, work / "downloads"), work, version)
    keycloak = start(home, platform, work / "keycloak.log")
    print(f"::add-mask::{keycloak.password}")
    print(f"Keycloak {version} is ready at {keycloak.url}; PostgreSQL from {service_file}")
    return environment_lines(postgres, keycloak)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Start the native services of the end-to-end suite.")
    parser.add_argument("--env-file", type=Path, required=True, help="where to append NAME=value lines")
    parser.add_argument("--work", type=Path, default=None, help="Keycloak's folder (default: $RUNNER_TEMP/keycloak)")
    arguments = parser.parse_args(argv)
    work: Path = arguments.work or Path(os.environ.get("RUNNER_TEMP", ROOT / ".runtime")) / "keycloak"
    try:
        lines = prepare(sys.platform, os.environ, work)
    except ServiceError as error:
        print(error, file=sys.stderr)
        return 1
    if lines is None:
        print("Linux: the suites start PostgreSQL 17 and Keycloak as Testcontainers")
        return 0
    with arguments.env_file.open("a", encoding="utf-8") as env_file:
        env_file.writelines(f"{line}\n" for line in lines)
    return 0


if __name__ == "__main__":
    sys.exit(main())
