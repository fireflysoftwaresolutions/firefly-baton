"""Check a built server image: its contract documents, its console and live board, the licenses and notices it ships,
its health check, and a start of the whole application.

1. **Contracts (decision D108).** Every file of ``contracts/`` that ``deploy/docker/Dockerfile.dockerignore`` lets into
   the build is in ``/app/contracts`` with the same bytes, user 10001 (the user the image runs as) can read it and
   cannot change it, and the folder holds nothing else.
2. **Console (ADR 0018).** ``/app/console`` holds the built console's ``index.html``, and user 10001 can read every
   file of it and change none.
3. **Live board (contracts/mcp-app.md).** ``/app/mcp-app/index.html``, the file the server reads for the MCP App
   ``ui://baton/board`` when ``baton.mcp.board-html`` is unset, is there; user 10001 can read it and change nothing
   in the folder; and the file carries its license block with Lucide's license.
4. **Licenses and notices.** ``/app/LICENSE`` and ``/app/NOTICE`` are the repository's, read-only; the console's
   ``3rdpartylicenses.txt`` holds ``brand/icons/LICENSE`` (Lucide, whose icons the console's scripts draw); the
   server distribution declares ``License-File: LICENSE`` and holds the repository's license; ``NOTICE`` opens with
   the product and its copyright, quotes every ``NOTICE`` file an installed distribution ships in its metadata, and
   names every other notice file a distribution installs (pyfly's brand notices).
5. **No dbm modules.** CPython's ``_dbm`` (linked to Berkeley DB, libdb5.3, Sleepycat license) and ``_gdbm``
   (linked to GNU dbm, libgdbm6t64, GPL-3.0-or-later) are gone from ``lib-dynload`` and cannot be imported, and GNU
   dbm's library, which only ``_gdbm`` used, is not in the image.
6. **Migrations.** ``alembic history``, run in the image from ``/app`` as the deploy and upgrade guides run it from
   ``packages/server``, lists every revision of ``packages/server/migrations/versions`` and the same head.
7. **Health check and sampler.** The image declares a ``HEALTHCHECK``, and its environment sets
   ``OTEL_TRACES_SAMPLER=always_on``: the OpenTelemetry SDK's default sampler follows the caller's ``traceparent``,
   so a request whose sampled flag is off would not be traced.
8. **The application starts.** On PostgreSQL 17 (the digest-pinned image of ``deploy/compose/compose.yaml``, in
   Testcontainers), a database is installed as a deployment installs it (the end-to-end harness's
   ``BatonDatabase``) and migrated by the image itself: ``alembic upgrade head`` as ``baton_owner``, then
   ``alembic current`` must stand at the repository's head. The image then runs on the same Docker network with
   the test profile, connected as ``baton_app``. The check waits until Docker reports the container healthy and
   ``GET /v1/meta`` answers 200 for the firefly-baton service; then ``/`` and the console route ``/board`` must
   answer the image's ``index.html`` with the console's Content-Security-Policy.
9. **A claim through the image.** An organization is written into the database as the integration suite writes it
   (as ``baton_app``, each transaction journaled), with its source bound to its project and a device token of its
   person with the read and claims scopes. Through the started image that token starts a session in the project
   (``POST /v1/sessions``, 201), and the session claims ``reports/q4-refunds.md`` exclusively (``POST /v1/claims``):
   the claim must be granted. It removes the container.

Usage: uv run python -m tools.ci_image IMAGE (from the repository root, which holds the e2e harness and the
integration suite's helpers it reuses). It runs wherever Docker runs Linux containers: the image jobs of ci.yml and
release.yml on Linux, and the release check on macOS and on Windows in WSL 2 (docs/operations/release.md).
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, cast

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"
DOCKERIGNORE = ROOT / "deploy" / "docker" / "Dockerfile.dockerignore"
IMAGE_CONTRACTS = "/app/contracts"
IMAGE_CONSOLE = "/app/console"
CONSOLE_INDEX = "index.html"
CONSOLE_LICENSES = f"{IMAGE_CONSOLE}/3rdpartylicenses.txt"
# The live board's folder and file: the server's IMAGE_BOARD (baton_server.integration.mcp.settings).
IMAGE_BOARD_FOLDER = "/app/mcp-app"
IMAGE_BOARD = f"{IMAGE_BOARD_FOLDER}/{CONSOLE_INDEX}"
BOARD_LICENSES = 'id="third-party-licenses"'
# baton's own license and notice, beside the application in /app, the same bytes as the repository's.
NOTICE_FILES = ("LICENSE", "NOTICE")
LUCIDE_LICENSE = ROOT / "brand" / "icons" / "LICENSE"
NOTICE_HEADER = ("firefly baton", "Copyright 2026 Firefly Software Foundation")
# CPython's dbm modules, which the image leaves out because baton never imports dbm, and the library each links.
DBM_MODULES = {"_dbm": "Berkeley DB (libdb5.3)", "_gdbm": "GNU dbm (libgdbm6t64, GPL-3.0-or-later)"}
SERVER_DISTRIBUTION = "firefly-baton-server"
MIGRATIONS = ROOT / "packages" / "server" / "migrations" / "versions"
_REVISION = re.compile(r'(?m)^revision = "(?P<revision>[^"]+)"$')
_DOWN_REVISION = re.compile(r'(?m)^down_revision = "(?P<revision>[^"]+)"$')
# A line of `alembic history`: "0048 -> 0049 (head), client events replayed", "<base> -> 0001, the schema".
# A line of `alembic current`: "0049 (head)".
_CURRENT = re.compile(r"(?m)^(?P<revision>[^\s,]+) \(head\)")
_HISTORY = re.compile(r"(?m)^(?P<down>\S+) -> (?P<revision>[^\s,]+)(?P<head> \(head\))?")
# The root and a console route, which the server answers with index.html (the console routes in the browser).
CONSOLE_PAGES = ("/", "/board")
# What the console's index.html names as its style nonce; the server puts a fresh nonce in its place in each answer
# (baton_server.integration.console.site.NONCE_PLACEHOLDER).
NONCE_PLACEHOLDER = "BATON_CSP_NONCE"
_STYLE_NONCE = re.compile(r"style-src [^;]*'nonce-(?P<nonce>[A-Za-z0-9_-]+=*)'")
IMAGE_USER = "10001:10001"
SERVER_PORT = 8080
TRACES_SAMPLER = "OTEL_TRACES_SAMPLER=always_on"
CLAIM_PATTERN = "reports/q4-refunds.md"
# The source binding the MCP suite's organization gets (packages/server/tests/mcp/conftest.py): the source as a whole.
SOURCE_BINDING = (
    "INSERT INTO source_bindings (org_id, id, project_id, source_id, path_prefix, prefix_range) "
    "VALUES ($1, $2, $3, $4, '', '(,)')"
)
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


# Runs inside the image as user 10001: the text of each file named, the notice files every installed distribution
# holds (with the text of those in its metadata, which Apache-2.0 section 4(d) has a distribution carry), the server
# distribution's license, and what is left of CPython's dbm modules (DBM_MODULES) and of GNU dbm's library.
RELEASE_PROBE = """
import glob, importlib.metadata, importlib.util, json, os, sys
report = {"texts": {}, "notices": {}}
for path in sys.argv[2:]:
    try:
        with open(path, encoding="utf-8") as file:
            report["texts"][path] = {"text": file.read(), "writable": os.access(path, os.W_OK)}
    except OSError as error:
        report["texts"][path] = {"error": f"{type(error).__name__}: {error.strerror}"}
for distribution in importlib.metadata.distributions():
    for file in distribution.files or ():
        if "NOTICE" in file.name and "__pycache__" not in file.parts:
            metadata = any(part.endswith(".dist-info") for part in file.parts)
            text = file.read_text(encoding="utf-8") if metadata else None
            report["notices"].setdefault(distribution.metadata["Name"], {})[file.as_posix()] = text
server = importlib.metadata.distribution(sys.argv[1])
report["server"] = {
    "license_files": server.metadata.get_all("License-File") or [],
    "license": server.read_text("licenses/LICENSE"),
}
folders = [path for path in sys.path if path.endswith("lib-dynload") and os.path.isdir(path)]
modules = __DBM_MODULES__
report["dbm_files"] = sorted(name for path in folders for name in os.listdir(path) if name.split(".")[0] in modules)
report["dbm_importable"] = sorted(module for module in modules if importlib.util.find_spec(module) is not None)
libraries = glob.glob("/lib/*/libgdbm*.so*") + glob.glob("/usr/lib/*/libgdbm*.so*")
report["gdbm_libraries"] = sorted({os.path.realpath(path) for path in libraries})
print(json.dumps(report, sort_keys=True))
""".replace("__DBM_MODULES__", repr(sorted(DBM_MODULES)))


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


def console_problems(found: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """What is wrong with the image's built console, one line per file, in path order."""
    problems: list[str] = []
    if CONSOLE_INDEX not in found:
        problems.append(f"{IMAGE_CONSOLE}/{CONSOLE_INDEX} is missing: the image serves no console")
    for path in sorted(found):
        entry = found[path]
        if "error" in entry:
            problems.append(f"{IMAGE_CONSOLE}/{path} cannot be read by user {IMAGE_USER}: {entry['error']}")
        elif entry.get("writable"):
            problems.append(f"{IMAGE_CONSOLE}/{path} can be changed by user {IMAGE_USER}")
    return problems


def board_problems(found: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """What is wrong with the image's live board folder, one line per file, in path order."""
    problems: list[str] = []
    if CONSOLE_INDEX not in found:
        problems.append(f"{IMAGE_BOARD} is missing: the MCP App ui://baton/board answers that it is not installed")
    for path in sorted(found):
        entry = found[path]
        if "error" in entry:
            problems.append(f"{IMAGE_BOARD_FOLDER}/{path} cannot be read by user {IMAGE_USER}: {entry['error']}")
        elif entry.get("writable"):
            problems.append(f"{IMAGE_BOARD_FOLDER}/{path} can be changed by user {IMAGE_USER}")
    return problems


def _words(text: str) -> str:
    """``text`` with every run of whitespace made one space, to compare notices whatever their line breaks."""
    return " ".join(text.split())


def text_problems(path: str, entry: Mapping[str, Any] | None, expected: str | None = None) -> list[str]:
    """What is wrong with a file the image ships: missing, unreadable, writable, or not ``expected`` (when given)."""
    if entry is None:
        return [f"{path} is missing"]
    if "error" in entry:
        return [f"{path} cannot be read by user {IMAGE_USER}: {entry['error']}"]
    problems: list[str] = []
    if expected is not None and entry.get("text") != expected:
        problems.append(f"{path} differs from the repository's {Path(path).name}")
    if entry.get("writable"):
        problems.append(f"{path} can be changed by user {IMAGE_USER}")
    return problems


def license_list_problems(path: str, text: str, lucide: str, *, block: str | None = None) -> list[str]:
    """What a shipped license list lacks: Lucide's license text and, for the board, its license block."""
    problems: list[str] = []
    if block is not None and block not in text:
        problems.append(f"{path} has no license block ({block})")
    if _words(lucide) not in _words(text):
        problems.append(f"{path} does not hold Lucide's license (brand/icons/LICENSE)")
    return problems


def notice_problems(notice: str, notices: Mapping[str, Mapping[str, str | None]]) -> list[str]:
    """What baton's NOTICE lacks: its header, the text of each distribution's metadata NOTICE, the other notices' names.

    ``notices`` maps each installed distribution to its notice files: the text of those in its ``.dist-info`` (they
    must be quoted), ``None`` for the others (their path must be named, with the distribution).
    """
    lines = [line.strip() for line in notice.splitlines() if line.strip()]
    problems: list[str] = []
    if lines[: len(NOTICE_HEADER)] != list(NOTICE_HEADER):
        problems.append(f"NOTICE does not open with {' / '.join(NOTICE_HEADER)!r}")
    words = _words(notice)
    for name in sorted(notices):
        for path, text in sorted(notices[name].items()):
            if text is not None and _words(text) not in words:
                problems.append(f"NOTICE does not quote {name}'s {path}")
            elif text is None and (name not in notice or path not in notice):
                problems.append(f"NOTICE does not name {name}'s notice file {path}")
    return problems


def server_license_problems(server: Mapping[str, Any], license_text: str) -> list[str]:
    """What is wrong with the license of the installed server distribution."""
    problems: list[str] = []
    if "LICENSE" not in server.get("license_files", []):
        problems.append(f"{SERVER_DISTRIBUTION} declares no License-File: LICENSE (its pyproject.toml license-files)")
    if server.get("license") != license_text:
        problems.append(f"{SERVER_DISTRIBUTION} does not hold the repository's LICENSE in its .dist-info/licenses")
    return problems


def repository_revisions(versions: Path) -> tuple[set[str], set[str]]:
    """The revisions of the migration files in ``versions``, and their heads (the revisions no other one follows)."""
    revisions: set[str] = set()
    followed: set[str] = set()
    for path in sorted(versions.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        found = _REVISION.search(text)
        if found is not None:
            revisions.add(found.group("revision"))
        down = _DOWN_REVISION.search(text)
        if down is not None:
            followed.add(down.group("revision"))
    return revisions, revisions - followed


def migration_problems(revisions: set[str], heads: set[str], history: str) -> list[str]:
    """What the image's ``alembic history`` lacks against the repository's migrations: a revision, or the head."""
    found = {match.group("revision") for match in _HISTORY.finditer(history)}
    found_heads = {match.group("revision") for match in _HISTORY.finditer(history) if match.group("head")}
    problems = [f"the image's migrations lack revision {revision}" for revision in sorted(revisions - found)]
    extra = sorted(found - revisions)
    problems += [f"the image's migrations hold revision {revision}, which the repository has not" for revision in extra]
    if not problems and found_heads != heads:
        problems.append(f"the image's migration head is {sorted(found_heads)}, the repository's {sorted(heads)}")
    return problems


def dbm_problems(files: Sequence[str], importable: Sequence[str], libraries: Sequence[str]) -> list[str]:
    """CPython's dbm modules must be gone: no ``_dbm`` or ``_gdbm`` file in lib-dynload, no import of either, and no
    file of GNU dbm's library, which only ``_gdbm`` used."""
    problems = [
        f"lib-dynload/{name} is in the image: it links {DBM_MODULES.get(name.split('.')[0], 'a dbm library')}"
        for name in files
    ]
    problems += [f"{module} can be imported in the image" for module in importable]
    problems += [
        f"{path} is in the image: GNU dbm (GPL-3.0-or-later), which only _gdbm used; purge libgdbm6t64"
        for path in libraries
    ]
    return problems


def page_problems(path: str, status: int, headers: Mapping[str, str], body: bytes, index_sha256: str) -> list[str]:
    """What is wrong with the answer to a console page: it must be the image's index.html under the console's policy,
    with the style nonce of its ``Content-Security-Policy-Report-Only`` header in place of ``NONCE_PLACEHOLDER``."""
    if status != 200:
        return [f"GET {path} answered {status}, not the console's {CONSOLE_INDEX}"]
    problems: list[str] = []
    lowered = {name.lower(): value for name, value in headers.items()}
    nonce = _STYLE_NONCE.search(lowered.get("content-security-policy-report-only", ""))
    if nonce is not None:
        if nonce.group("nonce").encode() not in body:
            trial = "Content-Security-Policy-Report-Only"
            problems.append(f"GET {path} does not carry the style nonce of its {trial} header")
        body = body.replace(nonce.group("nonce").encode(), NONCE_PLACEHOLDER.encode())
    if not problems and hashlib.sha256(body).hexdigest() != index_sha256:
        problems.append(f"GET {path} did not answer {IMAGE_CONSOLE}/{CONSOLE_INDEX}")
    policy = lowered.get("content-security-policy", "")
    if "script-src 'self'" not in policy or "frame-ancestors 'none'" not in policy:
        problems.append(f"GET {path} has no console Content-Security-Policy: {policy!r}")
    return problems


def _files(image: str, folder: str) -> dict[str, dict[str, Any]]:
    """Every file under ``folder`` in the image, as user 10001 finds it (the probe's answer)."""
    output = _docker(
        "run", "--rm", "--network", "none", "--user", IMAGE_USER, "--entrypoint", "python", image,
        "-c", PROBE, folder,
    )  # fmt: skip
    return cast(dict[str, dict[str, Any]], json.loads(output))


def check_contracts(image: str) -> list[str]:
    patterns = allowed_contract_patterns(DOCKERIGNORE.read_text(encoding="utf-8"))
    found = _files(image, IMAGE_CONTRACTS)
    problems = contract_problems(expected_contracts(CONTRACTS, patterns), found)
    if not problems:
        print(f"contracts: {len(found)} documents in {IMAGE_CONTRACTS}, readable and read-only for user {IMAGE_USER}")
    return problems


def check_console(image: str) -> tuple[list[str], str]:
    """The problems of the image's console and the SHA-256 of its index.html (empty when it has none)."""
    found = _files(image, IMAGE_CONSOLE)
    problems = console_problems(found)
    if not problems:
        print(f"console: {len(found)} files in {IMAGE_CONSOLE}, readable and read-only for user {IMAGE_USER}")
    return problems, str(found.get(CONSOLE_INDEX, {}).get("sha256", ""))


def check_board(image: str) -> list[str]:
    found = _files(image, IMAGE_BOARD_FOLDER)
    problems = board_problems(found)
    if not problems:
        print(f"live board: {IMAGE_BOARD}, readable and read-only for user {IMAGE_USER}")
    return problems


def check_licenses(image: str) -> list[str]:
    """The licenses and notices the image ships (RELEASE_PROBE), against the repository's files."""
    paths = [f"/app/{name}" for name in NOTICE_FILES] + [CONSOLE_LICENSES, IMAGE_BOARD]
    output = _docker(
        "run", "--rm", "--network", "none", "--user", IMAGE_USER, "--entrypoint", "python", image,
        "-c", RELEASE_PROBE, SERVER_DISTRIBUTION, *paths,
    )  # fmt: skip
    report = cast(dict[str, Any], json.loads(output))
    texts = cast(dict[str, dict[str, Any]], report["texts"])
    repository = {name: (ROOT / name).read_text(encoding="utf-8") for name in NOTICE_FILES}
    lucide = LUCIDE_LICENSE.read_text(encoding="utf-8")
    problems = [
        problem
        for name in NOTICE_FILES
        for problem in text_problems(f"/app/{name}", texts.get(f"/app/{name}"), repository[name])
    ]
    for path, block in ((CONSOLE_LICENSES, None), (IMAGE_BOARD, BOARD_LICENSES)):
        found = text_problems(path, texts.get(path))
        problems += found or license_list_problems(path, str(texts[path]["text"]), lucide, block=block)
    problems += notice_problems(repository["NOTICE"], cast(dict[str, dict[str, str | None]], report["notices"]))
    problems += server_license_problems(cast(dict[str, Any], report["server"]), repository["LICENSE"])
    problems += dbm_problems(
        cast(list[str], report["dbm_files"]),
        cast(list[str], report["dbm_importable"]),
        cast(list[str], report["gdbm_libraries"]),
    )
    if not problems:
        quoted = sorted(report["notices"])
        print(f"licenses: /app/LICENSE, /app/NOTICE (notices of {', '.join(quoted)}), Lucide in the console and board")
        print(f"licenses: {SERVER_DISTRIBUTION} carries LICENSE; no _dbm or _gdbm module and no GNU dbm in the image")
    return problems


def check_migrations(image: str) -> list[str]:
    """``alembic history`` in the image, from its working directory, against the repository's migration files."""
    command = ["docker", "run", "--rm", "--network", "none", "--user", IMAGE_USER, "--entrypoint", "alembic", image]
    completed = subprocess.run([*command, "history"], capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        said = (completed.stderr.strip() or completed.stdout.strip())[-400:]
        return [f"alembic history fails in the image from /app (exit {completed.returncode}): {said}"]
    history = completed.stdout
    revisions, heads = repository_revisions(MIGRATIONS)
    problems = migration_problems(revisions, heads, history)
    if not problems:
        print(f"migrations: alembic in the image finds {len(revisions)} revisions, head {', '.join(sorted(heads))}")
    return problems


def sampler_problems(environment: Sequence[str]) -> list[str]:
    """What is wrong with the image's environment (``KEY=value`` entries) for tracing: every request is traced."""
    if TRACES_SAMPLER not in environment:
        return [f"the image does not set {TRACES_SAMPLER}: a caller's traceparent could switch its tracing off"]
    return []


def check_sampler(image: str) -> list[str]:
    environment = json.loads(_docker("image", "inspect", "--format", "{{json .Config.Env}}", image))
    problems = sampler_problems(cast(list[str], environment) if isinstance(environment, list) else [])
    if not problems:
        print(f"tracing: the image sets {TRACES_SAMPLER}")
    return problems


def check_healthcheck(image: str) -> list[str]:
    declared = json.loads(_docker("image", "inspect", "--format", "{{json .Config.Healthcheck}}", image))
    if not isinstance(declared, dict) or not cast(dict[str, Any], declared).get("Test"):
        return ["the image declares no HEALTHCHECK"]
    print(f"health check: {' '.join(cast(list[str], cast(dict[str, Any], declared)['Test']))[:120]}")
    return []


@dataclass(frozen=True)
class Installed:
    """A database installed as a deployment installs it, not migrated yet, on a docker network as ``postgres:5432``."""

    network: str
    owner_url: str  # what the migrations run as: baton_owner
    app_url: str  # what the server connects with: baton_app
    seed: Callable[[], Seeded]  # writes the organization the claim is made in, from this host


@contextmanager
def _installed_database() -> Generator[Installed]:
    """A PostgreSQL 17 container on a new docker network, with baton's database installed (deploy/postgres)."""
    from testcontainers.community.postgres import PostgresContainer
    from testcontainers.core.network import Network

    from e2e.harness.paths import compose_image
    from e2e.harness.postgres import BatonDatabase, Database, PostgresEndpoint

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
        with container:
            endpoint = PostgresEndpoint(
                host=container.get_container_host_ip(),
                port=int(container.get_exposed_port(5432)),
                superuser="postgres",
                password=container.password,
                admin_database="postgres",
            )
            database = BatonDatabase(endpoint, Database.create(endpoint).name)
            database.install()
            inside = PostgresEndpoint(DATABASE_ALIAS, 5432, "postgres", container.password, "postgres")
            yield Installed(
                network=network.name,
                owner_url=inside.dsn(
                    database=database.name, user="baton_owner", password=database.owner_password, driver="asyncpg"
                ),
                app_url=inside.dsn(
                    database=database.name, user="baton_app", password=database.app_password, driver="asyncpg"
                ),
                seed=lambda: _seeded(endpoint, database.name, database.app_password),
            )


@dataclass(frozen=True)
class Seeded:
    """What the claim is made with: a device token of the organization's person, its project and its source."""

    device_token: str
    project: str
    source: str


def _seeded(endpoint: Any, name: str, app_password: str) -> Seeded:
    """An organization written as the integration suite writes one, as ``baton_app`` through the database's port on
    this host: its person Ana (an admin), a team, a project and a source, the source bound to the project as a whole,
    and a device token of Ana's with the read and claims scopes, stored by the server's own token repository."""
    import asyncio

    from baton_protocol.ids import encode
    from baton_server.shared.kernel.principal import Scope
    from packages.server.tests.integration.conftest import BatonDatabase, Cluster, create_organization
    from packages.server.tests.integration.test_shutdown import device_token

    # The suite's cluster gives every login role one password; only baton_app is used here.
    cluster = Cluster(endpoint.host, endpoint.port, endpoint.superuser, endpoint.password, app_password)
    database = BatonDatabase(cluster, name)

    async def seed() -> Seeded:
        org = await create_organization(database)
        async with database.transaction("baton_app", org.id) as connection:
            await cast(Any, connection).execute(SOURCE_BINDING, org.id, uuid.uuid4(), org.project_id, org.source_id)
        token = await device_token(database, org, frozenset({Scope.READ, Scope.CLAIMS}))
        return Seeded(token, encode("prj", org.project_id), encode("src", org.source_id))

    return asyncio.run(seed())


def _page(url: str) -> tuple[int, dict[str, str], bytes]:
    """A browser's ``GET`` of ``url``: its status, headers and body, error answers included."""
    request = urllib.request.Request(url, headers={"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"})  # noqa: S310
    try:
        # The loopback URL of the server this tool started.
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310 - a loopback http URL
            return response.status, dict(response.headers.items()), cast(IO[bytes], response).read()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers.items()), error.read()
    except (urllib.error.URLError, OSError) as error:
        return 0, {}, str(error).encode()


def _meta(url: str) -> Mapping[str, Any] | None:
    try:
        # The loopback URL of the server this tool started.
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310 - a loopback http URL
            if response.status != 200:
                return None
            return cast(Mapping[str, Any], json.loads(cast(IO[bytes], response).read()))
    except (urllib.error.URLError, OSError, ValueError):
        return None


def _refusal(answer: Mapping[str, Any]) -> str:
    """The problem type and title of a refusal, never its other members."""
    return " ".join(str(answer[key]) for key in ("type", "title") if isinstance(answer.get(key), str)) or "no problem"


def session_problems(status: int, answer: Mapping[str, Any]) -> list[str]:
    """What is wrong with the answer to the session start through the image: 201 with a session token."""
    issued = answer.get("session_token")
    token = cast(Mapping[str, Any], issued).get("token") if isinstance(issued, Mapping) else None
    if status != 201 or not isinstance(token, str) or not token:
        return [f"POST /v1/sessions through the image answered {status} ({_refusal(answer)}), not a session token"]
    return []


def claim_problems(status: int, answer: Mapping[str, Any]) -> list[str]:
    """What is wrong with the answer to the claim through the image: 200 with the claim granted."""
    if status != 200 or answer.get("outcome") != "granted":
        said = answer.get("outcome") if isinstance(answer.get("outcome"), str) else _refusal(answer)
        return [f"POST /v1/claims through the image answered {status} ({said}), not a granted claim"]
    return []


def _post(url: str, token: str, body: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
    """A JSON ``POST`` with ``token`` as its bearer and a new idempotency key: the status and the JSON answer."""
    request = urllib.request.Request(  # noqa: S310 - the loopback http URL of the server this tool started
        url,
        data=json.dumps(body).encode(),
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Idempotency-Key": uuid.uuid4().hex,
        },
    )
    try:
        # The loopback URL of the server this tool started.
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 - a loopback http URL
            status, raw = response.status, cast(IO[bytes], response).read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    try:
        answer = json.loads(raw)
    except ValueError:
        answer = {}
    return status, cast(dict[str, Any], answer) if isinstance(answer, dict) else {}


def _claim_through(container: str, database: Installed) -> list[str]:
    """A session started and a claim made through the started image by a device token of a seeded organization."""
    address = _docker("port", container, f"{SERVER_PORT}/tcp").splitlines()[0].strip()
    seeded = database.seed()
    start = {"host_kind": "claude-code", "host_session_id": uuid.uuid4().hex, "project": seeded.project}
    status, session = _post(f"http://{address}/v1/sessions", seeded.device_token, start)
    problems = session_problems(status, session)
    if problems:
        return problems
    resource = {"kind": "path", "source": seeded.source, "patterns": [CLAIM_PATTERN]}
    claim = {"resource": resource, "mode": "exclusive", "reason": "the image check claims a report"}
    status, outcome = _post(f"http://{address}/v1/claims", str(session["session_token"]["token"]), claim)
    problems = claim_problems(status, outcome)
    if not problems:
        print(f"claim: a session started through the image claimed {CLAIM_PATTERN} exclusively: {outcome['outcome']}")
    return problems


def current_problems(current: str, heads: set[str]) -> list[str]:
    """What ``alembic current`` says wrong after the image migrated the database: it must stand at the head."""
    found = {match.group("revision") for match in _CURRENT.finditer(current)}
    if found != heads:
        return [f"after the image's alembic upgrade head the database is at {sorted(found)}, not {sorted(heads)}"]
    return []


def _migrate_with_image(image: str, database: Installed) -> list[str]:
    """Run the image's ``alembic upgrade head``, then ``alembic current``, as baton_owner, as docs/operations does."""
    environment = {**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.owner_url}
    command = ["docker", "run", "--rm", "--network", database.network, "--env", "PYFLY_DATA_RELATIONAL_URL"]
    command += ["--entrypoint", "alembic", image]
    said = ""
    for arguments in (["upgrade", "head"], ["current"]):
        completed = subprocess.run(
            [*command, *arguments], capture_output=True, text=True, env=environment, check=False, timeout=600
        )
        if completed.returncode != 0:
            tail = (completed.stderr.strip() or completed.stdout.strip())[-600:]
            failed = f"alembic {' '.join(arguments)} in the image failed as baton_owner (exit {completed.returncode})"
            return [f"{failed}:\n{tail}"]
        said = completed.stdout + completed.stderr
    _, heads = repository_revisions(MIGRATIONS)
    problems = current_problems(said, heads)
    if not problems:
        print(f"migrations: the image's alembic migrated PostgreSQL 17 as baton_owner to {', '.join(sorted(heads))}")
    return problems


def check_application(image: str, index_sha256: str) -> list[str]:
    with _installed_database() as database:
        problems = _migrate_with_image(image, database)
        if problems:
            return problems
        environment = {
            **os.environ,
            "PYFLY_PROFILES_ACTIVE": "test",
            "PYFLY_DATA_RELATIONAL_URL": database.app_url,
            "PYFLY_BATON_PUBLIC_URL": f"http://127.0.0.1:{SERVER_PORT}",
        }
        container = _docker(
            "run", "--detach", "--network", database.network, "--publish", f"127.0.0.1::{SERVER_PORT}",
            "--env", "PYFLY_PROFILES_ACTIVE", "--env", "PYFLY_DATA_RELATIONAL_URL", "--env", "PYFLY_BATON_PUBLIC_URL",
            image,
            env=environment,
        ).strip()  # fmt: skip
        try:
            return _wait_until_served(container, index_sha256) or _claim_through(container, database)
        finally:
            _docker("rm", "--force", "--volumes", container, check=False)


def _wait_until_served(container: str, index_sha256: str) -> list[str]:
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
    problems = [
        problem
        for path in CONSOLE_PAGES
        for problem in page_problems(path, *_page(f"http://{address}{path}"), index_sha256)
    ]
    if not problems:
        print(f"console: {' and '.join(CONSOLE_PAGES)} answer {IMAGE_CONSOLE}/{CONSOLE_INDEX} with its policy")
    return problems


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    image = arguments[0]
    try:
        console, index_sha256 = check_console(image)
        problems = check_contracts(image) + console + check_board(image) + check_licenses(image)
        problems += check_migrations(image) + check_healthcheck(image) + check_sampler(image)
        if not problems:
            problems = check_application(image, index_sha256)
    except ImageCheckError as error:
        problems = [str(error)]
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
