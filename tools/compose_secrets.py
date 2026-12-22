"""Generate the secrets and settings of the local development stack into deploy/compose/.runtime/.

The stack (deploy/compose/compose.yaml) reads ``postgres.env`` and ``keycloak.env`` as environment files; Keycloak
imports the baton realm (deploy/keycloak/realm-baton.json) at its first start and fills the realm's placeholders
from ``keycloak.env``: the baton origin and the client secrets. ``server.env`` holds the matching settings of the
baton server you run yourself (``set -a; . deploy/compose/.runtime/server.env; set +a``), so the console's client
secret and the admin client's secret are the same on both sides.

The folder is ignored by git, so no secret is ever committed. Existing values are kept, because PostgreSQL and
Keycloak store what they were first started with; a value a file lacks is added (from the other files when one of
them has it, so both sides stay equal). ``--force`` replaces everything (remove the stack's volumes too:
``docker compose down -v``).

Usage: uv run python tools/compose_secrets.py [--force] [--public-url http://127.0.0.1:8000]
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "deploy/compose/.runtime"
# Keycloak publishes 127.0.0.1:8080, so the server of the development stack listens on 8000.
PUBLIC_URL = "http://127.0.0.1:8000"
KEYCLOAK_URL = "http://localhost:8080"
REALM = "baton"

# Values both sides must hold equal: each is generated once, under whichever name a file already has it.
SHARED = {
    "console": ("BATON_CONSOLE_CLIENT_SECRET", "PYFLY_BATON_OIDC_CLIENT_SECRET"),
    "resource": ("BATON_RESOURCE_CLIENT_SECRET", "PYFLY_BATON_KEYCLOAK_CLIENT_SECRET"),
}


def _password() -> str:
    return secrets.token_urlsafe(32)


def _origin(value: str) -> str:
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.path not in ("", "/") or parts.query:
        raise ValueError(f"{value!r} is not an origin such as http://127.0.0.1:8000")
    return value.rstrip("/")


def environment_files(
    password: Callable[[], str] = _password,
    *,
    public_url: str = PUBLIC_URL,
    existing: Mapping[str, Mapping[str, str]] | None = None,
) -> dict[str, dict[str, str]]:
    """The environment files of the stack: ``existing`` values kept, missing ones generated."""
    known = existing or {}
    held = {name: value for variables in known.values() for name, value in variables.items()}
    shared = {
        key: next((held[name] for name in names if held.get(name)), None) or password() for key, names in SHARED.items()
    }
    origin = _origin(public_url)
    port = str(urlsplit(origin).port or (443 if origin.startswith("https") else 80))
    wanted = {
        "postgres.env": {"POSTGRES_PASSWORD": password},
        "keycloak.env": {
            "KC_BOOTSTRAP_ADMIN_USERNAME": lambda: "admin",
            "KC_BOOTSTRAP_ADMIN_PASSWORD": password,
            "BATON_PUBLIC_URL": lambda: origin,
            "BATON_CONSOLE_CLIENT_SECRET": lambda: shared["console"],
            "BATON_RESOURCE_CLIENT_SECRET": lambda: shared["resource"],
        },
        "server.env": {
            "PYFLY_PROFILES_ACTIVE": lambda: "dev",
            "PYFLY_SERVER_PORT": lambda: port,
            "PYFLY_BATON_PUBLIC_URL": lambda: origin,
            "PYFLY_BATON_OIDC_ISSUER": lambda: f"{KEYCLOAK_URL}/realms/{REALM}",
            "PYFLY_BATON_OIDC_CLIENT_ID": lambda: "baton-console",
            "PYFLY_BATON_OIDC_CLIENT_SECRET": lambda: shared["console"],
            "PYFLY_BATON_KEYCLOAK_BASE_URL": lambda: KEYCLOAK_URL,
            "PYFLY_BATON_KEYCLOAK_REALM": lambda: REALM,
            "PYFLY_BATON_KEYCLOAK_CLIENT_ID": lambda: "baton-resource",
            "PYFLY_BATON_KEYCLOAK_CLIENT_SECRET": lambda: shared["resource"],
        },
    }
    files: dict[str, dict[str, str]] = {}
    for file_name, variables in wanted.items():
        current = known.get(file_name, {})
        files[file_name] = {name: current.get(name) or make() for name, make in variables.items()}
    return files


def read_environment(path: Path) -> dict[str, str]:
    variables: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.partition("=")
        if separator and name.strip() and not name.lstrip().startswith("#"):
            variables[name.strip()] = value
    return variables


def _write(path: Path, variables: Mapping[str, str]) -> None:
    text = "".join(f"{key}={value}\n" for key, value in variables.items())
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    path.chmod(0o600)


def write_secrets(
    directory: Path, force: bool = False, *, public_url: str = PUBLIC_URL
) -> tuple[list[Path], list[Path]]:
    """Write each environment file that is missing or lacks a value (all of them with ``force``); return (written,
    kept). A kept file is unchanged; a written one keeps the values it had."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    names = ("postgres.env", "keycloak.env", "server.env")
    existing = (
        {} if force else {name: read_environment(directory / name) for name in names if (directory / name).is_file()}
    )
    written: list[Path] = []
    kept: list[Path] = []
    for name, variables in environment_files(public_url=public_url, existing=existing).items():
        path = directory / name
        if existing.get(name) == variables:
            kept.append(path)
            continue
        _write(path, variables)
        written.append(path)
    return written, kept


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--force", action="store_true", help="replace existing secrets")
    parser.add_argument("--public-url", default=PUBLIC_URL, help=f"the baton server's origin (default {PUBLIC_URL})")
    arguments = parser.parse_args(argv)

    written, kept = write_secrets(RUNTIME, force=arguments.force, public_url=arguments.public_url)
    for path in written:
        print(f"wrote {path.relative_to(ROOT)}")
    for path in kept:
        print(f"kept {path.relative_to(ROOT)} (use --force to replace it)")
    print("PostgreSQL: postgresql://baton@127.0.0.1:5432/baton, password POSTGRES_PASSWORD in .runtime/postgres.env")
    print(f"Keycloak: {KEYCLOAK_URL}, user admin, password KC_BOOTSTRAP_ADMIN_PASSWORD in .runtime/keycloak.env")
    print(
        "baton server: prepare the database with uv run python tools/compose_database.py, then"
        " set -a; . deploy/compose/.runtime/server.env; . deploy/compose/.runtime/database.env; set +a"
        " and start it with PYFLY_SERVER_HOST=127.0.0.1 uv run baton-server"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
