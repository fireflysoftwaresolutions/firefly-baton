"""Generate the secrets of the local development stack into deploy/compose/.runtime/.

The stack (deploy/compose/compose.yaml) reads them as environment files. The folder is ignored by git, so no
secret is ever committed. Existing files are kept, because PostgreSQL and Keycloak store the password they were
first started with; ``--force`` replaces them (remove the stack's volumes too: ``docker compose down -v``).

Usage: uv run python tools/compose_secrets.py [--force]
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "deploy/compose/.runtime"


def _password() -> str:
    return secrets.token_urlsafe(32)


def environment_files(password: Callable[[], str] = _password) -> dict[str, dict[str, str]]:
    """The environment files of the stack, with fresh secrets."""
    return {
        "postgres.env": {"POSTGRES_PASSWORD": password()},
        "keycloak.env": {"KC_BOOTSTRAP_ADMIN_USERNAME": "admin", "KC_BOOTSTRAP_ADMIN_PASSWORD": password()},
    }


def write_secrets(directory: Path, force: bool = False) -> tuple[list[Path], list[Path]]:
    """Write each environment file that is missing (all of them with ``force``); return (written, kept)."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    written: list[Path] = []
    kept: list[Path] = []
    for name, variables in environment_files().items():
        path = directory / name
        if path.exists() and not force:
            kept.append(path)
            continue
        text = "".join(f"{key}={value}\n" for key, value in variables.items())
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        path.chmod(0o600)
        written.append(path)
    return written, kept


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--force", action="store_true", help="replace existing secrets")
    arguments = parser.parse_args(argv)

    written, kept = write_secrets(RUNTIME, force=arguments.force)
    for path in written:
        print(f"wrote {path.relative_to(ROOT)}")
    for path in kept:
        print(f"kept {path.relative_to(ROOT)} (use --force to replace it)")
    print("PostgreSQL: postgresql://baton@127.0.0.1:5432/baton, password POSTGRES_PASSWORD in .runtime/postgres.env")
    print("Keycloak: http://localhost:8080, user admin, password KC_BOOTSTRAP_ADMIN_PASSWORD in .runtime/keycloak.env")
    return 0


if __name__ == "__main__":
    sys.exit(main())
