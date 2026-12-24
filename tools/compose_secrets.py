"""Generate the secrets and settings of the local development stack into deploy/compose/.runtime/.

The stack (deploy/compose/compose.yaml) reads ``postgres.env`` and ``keycloak.env`` as environment files; Keycloak
imports the baton realm (deploy/keycloak/realm-baton.json) at its first start and fills the realm's placeholders
from ``keycloak.env``: the baton origin, the address Keycloak itself calls baton's broker at, the broker's client
secret and the admin client's secret. It imports the emulation realms too (the stand-ins for each organization's
identity provider), whose fixture password, OTP secret and client secrets are here as well. ``server.env`` holds the
matching settings of the baton server you run yourself (``set -a; . deploy/compose/.runtime/server.env; set +a``):
the console signs in at the ``operator`` realm, the deployment's provider, and the broker that the baton realm sends
every chat connector sign-in to has its client secret, the realm's broker endpoint and a P-256 key ring of its own.
Chat connectors stay off until you add ``PYFLY_BATON_MCP_OAUTH_ENABLED=true``.

The folder is ignored by git, so no secret is ever committed. Generated values (passwords, client secrets, the key
ring) and the origin are kept, because PostgreSQL and Keycloak store what they were first started with; a value a
file lacks is added (from the other files when one of them has it, so both sides stay equal), and the settings that
follow from the stack's layout (the realms, the issuers, the broker endpoint) are written as they are now.
``--force`` replaces everything (remove the stack's volumes too: ``docker compose down -v``).

Usage: uv run python tools/compose_secrets.py [--force] [--public-url http://127.0.0.1:8000]
"""

from __future__ import annotations

import argparse
import base64
import os
import re
import secrets
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "deploy/compose/.runtime"
# Keycloak publishes 127.0.0.1:8080, so the server of the development stack listens on 8000.
PUBLIC_URL = "http://127.0.0.1:8000"
KEYCLOAK_URL = "http://localhost:8080"
_NETLOC = re.compile(r"(?:[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?|\[[0-9A-Fa-f:.]+\])(?::[0-9]{1,5})?")
"""An origin's host and port: a name or an IPv4 address, or a bracketed IPv6 address; never a user name."""
REALM = "baton"
# The deployment's provider: the console signs in here, never at the baton realm, which holds no people.
OPERATOR_REALM = "operator"
# The host as the stack's containers reach it: compose maps it to the host gateway for Keycloak, which calls the
# broker's token and key endpoints itself (ADR 0049 decision 13).
HOST_FROM_CONTAINERS = "host.docker.internal"
LOOPBACK = "127.0.0.1"
# Where the server listens on Linux once chat connectors are on: there host.docker.internal is the Docker bridge's
# gateway, which a server on the loopback never answers (deploy/compose/compose.yaml). Nothing else of the stack calls
# the server from a container, so it stays on the loopback otherwise.
LINUX_BROKER_HOST = "0.0.0.0"  # noqa: S104 - only with chat connectors on, and the instructions say to firewall it


def broker_reach(platform: str | None = None) -> str:
    """What the server needs so that Keycloak's container reaches its broker: nothing more on macOS and Windows, where
    Colima and Docker Desktop forward ``host.docker.internal`` to the host's loopback; on Linux, every address."""
    if not (sys.platform if platform is None else platform).startswith("linux"):
        return ""
    return (
        f", which on Linux is the Docker bridge's gateway, not {LOOPBACK}: start the server with"
        f" PYFLY_SERVER_HOST={LINUX_BROKER_HOST} then, and keep its port closed to other machines (a host firewall)"
    )


# Values both sides must hold equal: each is generated once, under whichever name a file already has it, and the
# Keycloak side's value wins, because the realm stores it.
SHARED = {
    "console": ("BATON_OPERATOR_CLIENT_SECRET", "PYFLY_BATON_OIDC_CLIENT_SECRET"),
    "resource": ("BATON_RESOURCE_CLIENT_SECRET", "PYFLY_BATON_KEYCLOAK_CLIENT_SECRET"),
    "broker": ("BATON_BROKER_CLIENT_SECRET", "PYFLY_BATON_BROKER_CLIENT_SECRET"),
}
# The baton client of each emulation realm but the operator's, which the console uses (SHARED above).
EMULATION_CLIENT_SECRETS = (
    "BATON_ENTRA_ACME_CLIENT_SECRET",
    "BATON_ENTRA_OTHER_CLIENT_SECRET",
    "BATON_GOOGLE_CLIENT_SECRET",
    "BATON_ACME_OIDC_CLIENT_SECRET",
)


def _password() -> str:
    return secrets.token_urlsafe(32)


def _broker_key() -> str:
    """One key of the broker's ring: a P-256 private key in PKCS#8 DER, unpadded base64url (ES256)."""
    # The broker signs ES256 only: baton.broker.signing-keys refuses any curve but P-256, and the contract fixes it
    # (contracts/openapi.yaml, getBrokerJwks; ADR 0049 decision 13). ADR 0053 keeps P-256 until a post-quantum
    # signature works end to end; another curve is a contract change first.
    key = ec.generate_private_key(
        ec.SECP256R1()  # nosemgrep: python.cryptography.security.insufficient-ec-key-size.insufficient-ec-key-size
    )
    der = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return base64.urlsafe_b64encode(der).rstrip(b"=").decode("ascii")


def _key_ring(server: Mapping[str, str]) -> tuple[str, str]:
    """The broker's key ring and its active key id: the ones ``server.env`` has when the active id names a key of
    the ring, else a new ring of one key."""
    ring = server.get("PYFLY_BATON_BROKER_SIGNING_KEYS", "")
    active = server.get("PYFLY_BATON_BROKER_ACTIVE_SIGNING_KEY", "")
    if active and active in {entry.partition("=")[0].strip() for entry in ring.split(",")}:
        return ring, active
    key_id = f"compose-{secrets.token_hex(4)}"
    return f"{key_id}={_broker_key()}", key_id


def _origin(value: str) -> str:
    """``value`` as an origin, ``scheme://host[:port]`` with an optional trailing slash, rebuilt from its parsed parts.
    A value those parts do not rebuild exactly is refused: urlsplit drops a tab, a carriage return or a newline it
    meets, so the raw value would carry a new line into the environment files; and so are a user name, a path, a
    query, a fragment, a port out of range and a host of other characters than letters, digits, dots and hyphens (or
    a bracketed IPv6 address)."""
    refused = ValueError(f"{value!r} is not an origin such as http://127.0.0.1:8000")
    parts = urlsplit(value)
    try:
        port = parts.port
    except ValueError as error:
        raise refused from error
    rebuilt = f"{parts.scheme}://{parts.netloc}"
    if (
        parts.scheme not in ("http", "https")
        or not _NETLOC.fullmatch(parts.netloc)
        or port == 0
        or value not in (rebuilt, f"{rebuilt}/")
    ):
        raise refused
    return rebuilt


def environment_files(
    password: Callable[[], str] = _password,
    *,
    public_url: str = PUBLIC_URL,
    existing: Mapping[str, Mapping[str, str]] | None = None,
) -> dict[str, dict[str, str]]:
    """The environment files of the stack: ``existing`` generated values kept, missing ones generated, the settings
    of the stack's layout as they are now."""
    known = existing or {}
    held = {name: value for variables in known.values() for name, value in variables.items()}
    shared = {
        key: next((held[name] for name in names if held.get(name)), None) or password() for key, names in SHARED.items()
    }
    requested = _origin(public_url)
    # The origin Keycloak's realm was imported with, so every value derived from it stays equal on both sides.
    origin = _origin(
        known.get("keycloak.env", {}).get("BATON_PUBLIC_URL")
        or known.get("server.env", {}).get("PYFLY_BATON_PUBLIC_URL")
        or requested
    )
    port = str(urlsplit(origin).port or (443 if origin.startswith("https") else 80))
    signing_keys, active_key = _key_ring(known.get("server.env", {}))
    # A string is the value to write; a function makes a value when the file does not have one yet.
    wanted: dict[str, dict[str, str | Callable[[], str]]] = {
        "postgres.env": {"POSTGRES_PASSWORD": password},
        "keycloak.env": {
            "KC_BOOTSTRAP_ADMIN_USERNAME": "admin",
            "KC_BOOTSTRAP_ADMIN_PASSWORD": password,
            "BATON_PUBLIC_URL": origin,
            # Keycloak calls the broker's token and key endpoints from its container, where the public URL's
            # loopback host is Keycloak itself: the realm names this origin for them instead.
            "BATON_BACK_CHANNEL_URL": f"{urlsplit(origin).scheme}://{HOST_FROM_CONTAINERS}:{port}",
            "BATON_BROKER_CLIENT_SECRET": shared["broker"],
            "BATON_RESOURCE_CLIENT_SECRET": shared["resource"],
            # The emulation realms: one password for every fixture person, the operator's OTP secret (Keycloak's raw
            # secret, so an authenticator needs it in base32) and one secret per realm's baton client.
            "BATON_EMULATION_PASSWORD": password,
            "BATON_EMULATION_OTP_SECRET": password,
            "BATON_OPERATOR_CLIENT_SECRET": shared["console"],
            **dict.fromkeys(EMULATION_CLIENT_SECRETS, password),
        },
        "server.env": {
            "PYFLY_PROFILES_ACTIVE": "dev",
            "PYFLY_SERVER_PORT": port,
            "PYFLY_BATON_PUBLIC_URL": origin,
            "PYFLY_BATON_OIDC_ISSUER": f"{KEYCLOAK_URL}/realms/{OPERATOR_REALM}",
            "PYFLY_BATON_OIDC_CLIENT_ID": "baton-console",
            "PYFLY_BATON_OIDC_CLIENT_SECRET": shared["console"],
            "PYFLY_BATON_KEYCLOAK_BASE_URL": KEYCLOAK_URL,
            "PYFLY_BATON_KEYCLOAK_REALM": REALM,
            "PYFLY_BATON_KEYCLOAK_CLIENT_ID": "baton-resource",
            "PYFLY_BATON_KEYCLOAK_CLIENT_SECRET": shared["resource"],
            # The chat connectors' realm and baton's broker for it, which the server needs once connectors are on.
            "PYFLY_BATON_MCP_OAUTH_ISSUER": f"{KEYCLOAK_URL}/realms/{REALM}",
            "PYFLY_BATON_BROKER_CLIENT_SECRET": shared["broker"],
            "PYFLY_BATON_BROKER_REDIRECT_URI": f"{KEYCLOAK_URL}/realms/{REALM}/broker/baton/endpoint",
            "PYFLY_BATON_BROKER_SIGNING_KEYS": signing_keys,
            "PYFLY_BATON_BROKER_ACTIVE_SIGNING_KEY": active_key,
        },
    }
    files: dict[str, dict[str, str]] = {}
    for file_name, variables in wanted.items():
        current = known.get(file_name, {})
        files[file_name] = {
            name: value if isinstance(value, str) else current.get(name) or value() for name, value in variables.items()
        }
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
    kept). A kept file is unchanged; a written one keeps the generated values it had."""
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
    try:
        _origin(arguments.public_url)
    except ValueError as error:
        parser.error(str(error))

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
        f" and start it with PYFLY_SERVER_HOST={LOOPBACK} uv run baton-server"
    )
    print(
        "chat connectors: add PYFLY_BATON_MCP_OAUTH_ENABLED=true when you start the server; Keycloak calls its broker"
        f" at {HOST_FROM_CONTAINERS}{broker_reach()}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
