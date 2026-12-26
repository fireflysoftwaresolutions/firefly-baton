"""Write docs/reference/configuration.md, the server's configuration keys, from the code that reads them.

The keys come from the server's typed properties (``BatonProperties`` and the ``baton.keycloak``, ``baton.mcp`` and
``baton.mcp.oauth`` properties) and from the ``baton`` section of ``resources/pyfly.yaml``, which also holds the keys
the server reads one by one (``baton.shutdown.drain-delay``, ``baton.surfaces.mcp``). Each key's type, range and
default come from the code and the YAML; each environment variable comes from pyfly's own mapping; the profiles'
overrides come from ``pyfly-dev.yaml``, ``pyfly-test.yaml`` and ``pyfly-prod.yaml``. Only the sentence that says
what a key does is written here, in ``DESCRIPTIONS``: a key the code reads without a sentence, or a sentence for a
key the code no longer reads, stops the page from being written, so the page cannot fall behind the code.

The ``pyfly.*`` keys an operator sets are listed in ``PYFLY_KEYS``; each must still be in ``pyfly.yaml``.

Usage: uv run python tools/docs_configuration.py [--check]

``--check`` writes nothing and exits 1 when the page differs from what the code gives.
"""

from __future__ import annotations

import argparse
import sys
import types
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Union, cast, get_args, get_origin

import yaml
from annotated_types import Ge, Gt, Le, Lt
from pydantic import BaseModel, SecretStr
from pydantic_core import PydanticUndefined
from pyfly.core.config import Config

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "docs" / "reference" / "configuration.md"
RESOURCES = ROOT / "packages" / "server" / "src" / "baton_server" / "resources"
PROFILES = ("dev", "test", "prod")

DESCRIPTIONS: Mapping[str, str] = {
    "baton.profile": "The profile's rules: `prod` needs an HTTPS public URL, the identity provider and the secret "
    "store's key ring, and refuses the identity provider emulation; `dev` and `test` allow a plain-HTTP loopback "
    "origin. Set it with `PYFLY_PROFILES_ACTIVE`, which also picks the profile's file",
    "baton.public-url": "The origin people and agents reach, such as `https://baton.example.org`; the MCP resource is "
    "its `/mcp`, the device sign-in page its `/device`",
    "baton.oidc.issuer": "The issuer of the console's OpenID Connect client, such as "
    "`https://id.example.org/realms/baton`; with `client-id` and `client-secret`, all three or none",
    "baton.oidc.client-id": "The console's client id at the identity provider, such as `baton-console`",
    "baton.oidc.client-secret": "The console's client secret",
    "baton.oidc.provider-name": "What the console's sign-in button names, such as `Acme sign-in`",
    "baton.oidc.second-factor.amr": "The `amr` values in the deployment provider's ID token that show a second "
    "factor, for a break-glass sign-in, comma-separated",
    "baton.oidc.second-factor.acr": "The `acr` values that show a second factor, comma-separated; they are also sent "
    "as `acr_values`. `amr` and `acr` need one value between them",
    "baton.trusted-proxies": "The IP addresses of the proxies whose `X-Forwarded-For` baton trusts, comma-separated. "
    "It is the only proxy trust setting: the server starts Uvicorn with its own forwarded header handling off, so "
    "`FORWARDED_ALLOW_IPS` changes nothing, and a peer that is not listed, loopback included, keeps its own address",
    "baton.checkpoint-sink.kind": "Where journal checkpoints are kept outside the database: `directory`, or `none`",
    "baton.checkpoint-sink.directory": "The folder of the checkpoints when the kind is `directory`; put it on "
    "storage outside the database host",
    "baton.geo.country-header": "The proxy header that carries the caller's country, when one is trusted",
    "baton.contracts.dir": "The folder of the contract documents the server reads (`openapi.yaml`, "
    "`mcp-tools.json`, `events.md`, `schemas/`, `playbooks/`); the image sets `BATON_CONTRACTS_DIR=/app/contracts`. "
    "Unset, the repository's `contracts/` folder",
    "baton.console.dir": "The folder of the built console the server serves under `/`; empty turns the console off. "
    "Unset, the `dev` profile serves `console/dist/console/browser` once it is built",
    "baton.identity.private-issuers": "Hosts of organization identity providers that may resolve to private, unique "
    "local or loopback addresses, comma-separated; metadata and link-local addresses stay refused",
    "baton.identity.emulation.entra-authority": "Keycloak standing in for Microsoft Entra ID in the `dev` and `test` "
    "profiles: a tenant's issuer is `<authority>/<tenant id>`. The `prod` profile refuses it",
    "baton.identity.emulation.google-issuer": "Keycloak standing in for Google Workspace in the `dev` and `test` "
    "profiles. The `prod` profile refuses it",
    "baton.identity.emulation.insecure-issuers": "Hosts whose issuers may use plain HTTP in the `dev` and `test` "
    "profiles, comma-separated. The `prod` profile refuses it",
    "baton.identity.dns.nameservers": "The resolvers asked for the TXT records that verify an organization's email "
    "domain, as `host` or `host:port`, comma-separated; empty, the system's",
    "baton.secrets.keys": "The secret store's key ring: `key-id=<32 random bytes in base64url>` pairs, "
    "comma-separated, such as `k2026=…,k2027=…`. Required by the `prod` profile",
    "baton.secrets.active-key": "The id of the key new secrets are sealed with; one of `keys`",
    "baton.broker.client-secret": "The credential `baton-broker` authenticates with at the broker's token endpoint, "
    "which Keycloak's baton realm holds too; at least 32 characters. Required whenever `baton.mcp.oauth.enabled` is "
    "true",
    "baton.broker.redirect-uri": "The realm's broker endpoint, the broker's one redirect, exactly, such as "
    "`https://id.example.org/realms/baton/broker/baton/endpoint`; HTTPS except on a loopback host",
    "baton.broker.signing-keys": "The ID tokens' key ring: `key-id=<base64url PKCS#8 DER of a P-256 key>` pairs, "
    "comma-separated. Every key is published; add a new key at least 10 minutes before it signs and keep a retired "
    "one at least 15 minutes after it last signed",
    "baton.broker.active-signing-key": "The id of the key that signs the broker's ID tokens (ES256); one of "
    "`signing-keys`",
    "baton.shutdown.drain-delay": "Seconds a replica keeps serving after `SIGTERM` while readiness fails, so the "
    "load balancer moves away first; `0` stops at once",
    "baton.surfaces.mcp": "Whether the server serves `/mcp`; `false` leaves the route out",
    "baton.keycloak.base-url": "baton's own admin client of the Keycloak realm (`baton-resource`), which connector "
    "sign-in needs: the Keycloak address; with `realm`, `client-id` and `client-secret`, all four or none",
    "baton.keycloak.realm": "The realm's name, such as `baton`",
    "baton.keycloak.client-id": "The admin client's id, such as `baton-resource`",
    "baton.keycloak.client-secret": "The admin client's secret; set it from the environment only",
    "baton.keycloak.max-clients": "The most connector clients the realm keeps registered",
    "baton.mcp.allowed-hosts": "The `Host` values `/mcp` accepts, comma-separated; unset, the host of "
    "`baton.public-url`",
    "baton.mcp.allowed-origins": "The `Origin` values `/mcp` accepts, comma-separated; unset, the origin of "
    "`baton.public-url`",
    "baton.mcp.max-request-body": "The largest MCP request body, in bytes",
    "baton.mcp.max-sessions": "The most MCP protocol sessions a replica keeps",
    "baton.mcp.session-idle-seconds": "Seconds an MCP protocol session lives without a request",
    "baton.mcp.board-html": "The file of the live board's MCP App; unset, the image's `/app/mcp-app/index.html`, "
    "else the repository's build",
    "baton.mcp.oauth.enabled": "`true` turns on sign-in through the Claude and ChatGPT connectors at `/mcp`; off, "
    "`/mcp` accepts baton tokens only. On, the server needs an issuer and the `baton.keycloak` client",
    "baton.mcp.oauth.issuer": "The Keycloak realm whose access tokens `/mcp` accepts, such as "
    "`https://id.example.org/realms/baton`; required when `enabled` is true",
    "baton.mcp.oauth.jwks-uri": "The realm's signing keys; unset, read from the issuer's discovery document",
    "baton.mcp.oauth.documentation-url": "The page about connecting a chat app that the protected resource metadata "
    "names; unset, it names none",
}

PYFLY_KEYS: Mapping[str, str] = {
    "pyfly.profiles.active": "The profile: `prod`, `dev` or `test`",
    "pyfly.server.host": "The address the server listens on",
    "pyfly.server.port": "The port of the API, the console and `/mcp`",
    "pyfly.server.graceful-timeout": "Seconds a stopping replica gives its open requests to finish",
    "pyfly.management.server.port": "The internal port of health, readiness, metrics and service information; keep "
    "it off the public network",
    "pyfly.admin.enabled": "pyfly's administration page; it has no sign-in, so leave it `false`",
    "pyfly.data.relational.url": "The database, as `baton_app`: "
    "`postgresql+asyncpg://baton_app:…@db.example.internal:5432/baton`",
    "pyfly.data.relational.pool.size": "Database connections each server worker keeps open; a replica runs 4 workers",
    "pyfly.data.relational.pool.max-overflow": "Database connections each server worker may open beyond its pool",
    "pyfly.data.relational.pool.timeout": "Seconds a request waits for a free database connection",
    "pyfly.data.relational.connect-args.command_timeout": "Seconds one database statement may run",
    "pyfly.data.relational.health.timeout": "Seconds PostgreSQL has to answer before readiness fails",
    "pyfly.logging.level.root": "The log level",
    "pyfly.logging.format": "`json` for log collectors, `console` for people",
}

INTRO = """\
# Configuration reference

This page lists every setting of the baton server: its key, type, default, and environment variable, for when you
configure a deployment.

<!-- Generated by tools/docs_configuration.py from the server's properties and resources/pyfly*.yaml. Do not edit by
hand: change the sentences in tools/docs_configuration.py, then run `uv run python tools/docs_configuration.py`. -->

## How settings are read

- **From the environment.** Every key can be set as an environment variable: `PYFLY_`, then the key without a leading
  `pyfly.`, in capitals, with dots and dashes as underscores. `baton.public-url` is `PYFLY_BATON_PUBLIC_URL`, and
  `pyfly.server.port` is `PYFLY_SERVER_PORT`. A list is comma-separated in the environment.
- **From the profile.** `PYFLY_PROFILES_ACTIVE` picks `prod` (the default), `dev`, or `test`; the profile's file
  overrides the defaults below, as the Profiles column says.
- **Checked at start.** A value the server cannot run with stops it at startup, naming the key.

[Operations](../operations.md#configure-the-server) shows a production setup.
"""

SEE_ALSO = """\
## See also

[Operations](../operations.md) · [Deploy baton](../operations/deploy.md) ·
[The Keycloak realm](../../deploy/keycloak/README.md) · [The PostgreSQL guide](../../deploy/postgres/README.md)
"""

GROUPS: tuple[tuple[str, str, str], ...] = (
    ("baton", "baton", "The server"),
    ("baton.keycloak", "baton.keycloak", "Keycloak's admin client"),
    ("baton.mcp", "baton.mcp", "The MCP endpoint"),
    ("baton.mcp.oauth", "baton.mcp.oauth", "Sign-in through chat connectors"),
)


@dataclass(frozen=True)
class Key:
    """One setting as the page shows it."""

    key: str
    kind: str
    default: str
    environment: str
    profiles: str
    description: str


def _flatten(node: object, prefix: str) -> Iterator[tuple[str, object]]:
    if isinstance(node, dict):
        for name, value in cast("dict[str, object]", node).items():
            yield from _flatten(value, f"{prefix}.{name}" if prefix else str(name))
    else:
        yield prefix, node


def _yaml(name: str) -> dict[str, object]:
    loaded = yaml.safe_load((RESOURCES / name).read_text(encoding="utf-8"))
    return dict(_flatten(loaded or {}, ""))


def _models() -> dict[str, type[BaseModel]]:
    """The typed properties by their prefix (imported here: the server package is heavy)."""
    from baton_server.configuration import BatonProperties
    from baton_server.identity.adapters.oidc.keycloak import KeycloakProperties
    from baton_server.integration.mcp.oauth.settings import McpOAuthProperties
    from baton_server.integration.mcp.settings import McpProperties

    return {
        "baton": BatonProperties,
        "baton.keycloak": KeycloakProperties,
        "baton.mcp": McpProperties,
        "baton.mcp.oauth": McpOAuthProperties,
    }


def _kebab(name: str) -> str:
    return name.replace("_", "-")


def _type_words(annotation: object) -> str:
    origin = get_origin(annotation)
    arguments = get_args(annotation)
    if origin in (Union, types.UnionType):
        kept = [argument for argument in arguments if argument is not type(None)]
        return _type_words(kept[0]) if len(kept) == 1 else " or ".join(_type_words(one) for one in kept)
    if origin is Literal:
        return "one of " + ", ".join(f"`{value}`" for value in arguments)
    if origin is tuple:
        return "list"
    if origin is dict:
        return "key ring"
    if annotation is SecretStr:
        return "secret"
    if annotation is bool:
        return "boolean"
    if annotation is int:
        return "integer"
    if annotation is float:
        return "number"
    return "string"


def _range(metadata: list[object]) -> str:
    low: object = None
    high: object = None
    for bound in metadata:
        if isinstance(bound, Ge):
            low = bound.ge
        elif isinstance(bound, Gt):
            low = f"more than {bound.gt}"
        elif isinstance(bound, Le):
            high = bound.le
        elif isinstance(bound, Lt):
            high = f"less than {bound.lt}"
    if low is None and high is None:
        return ""
    if low is not None and high is not None:
        return f", {_number(low)} to {_number(high)}"
    return f", from {_number(low)}" if low is not None else f", up to {_number(high)}"


def _number(value: object) -> str:
    return f"{value:,}" if isinstance(value, int) else str(value)


def _shown(value: object) -> str:
    if value is None:
        return "unset"
    if isinstance(value, bool):
        return f"`{str(value).lower()}`"
    if isinstance(value, SecretStr):
        return "unset"
    if isinstance(value, tuple | list | dict) and not cast("object", len(cast("tuple[object, ...]", value))):
        return "unset"
    if isinstance(value, tuple | list):
        return "`" + ",".join(str(one) for one in cast("tuple[object, ...]", value)) + "`"
    text = str(cast("object", value))
    if text.startswith("${") and text.endswith("}"):
        text = text[2:-1].partition(":")[2]
    return f"`{text}`" if text else "unset"


def _nested_model(annotation: object) -> type[BaseModel] | None:
    """The properties class a field holds, when it holds one."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    return None


def _model_keys(model: type[BaseModel], prefix: str) -> Iterator[tuple[str, str, object]]:
    """``(key, type words, model default)`` of a model's fields, nested models walked in place."""
    for name, field in model.model_fields.items():
        key = f"{prefix}.{_kebab(name)}"
        annotation: object = field.annotation
        nested = _nested_model(annotation)
        if nested is not None:
            yield from _model_keys(nested, key)
            continue
        default: object = None if field.default is PydanticUndefined else cast("object", field.default)
        yield key, _type_words(annotation) + _range(list(field.metadata)), default


def _yaml_type(value: object) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    return "string"


def collect() -> list[tuple[str, list[Key]]]:
    """Every group of keys, in the order the page lists them. Raises ``ValueError`` when the code and the
    sentences disagree."""
    base = _yaml("pyfly.yaml")
    profiles = {profile: _yaml(f"pyfly-{profile}.yaml") for profile in PROFILES}
    models = _models()
    covered: set[str] = set()
    groups: list[tuple[str, list[Key]]] = []

    def profile_words(key: str) -> str:
        found = [f"{profile}: {_shown(values[key])}" for profile, values in profiles.items() if key in values]
        return "; ".join(found) if found else "—"

    for prefix, model_prefix, title in GROUPS:
        keys: list[Key] = []
        for key, kind, model_default in _model_keys(models[model_prefix], prefix):
            if key in covered:
                continue
            covered.add(key)
            default = base.get(key, model_default)
            keys.append(Key(key, kind, _shown(default), Config._env_key(key), profile_words(key), ""))  # pyright: ignore[reportPrivateUsage]
        if prefix == "baton":
            nested = tuple(other for other, _, _ in GROUPS if other != "baton")
            for key, value in base.items():
                if (
                    key.startswith("baton.")
                    and key not in covered
                    and not key.startswith(tuple(f"{n}." for n in nested))
                ):
                    covered.add(key)
                    keys.append(
                        Key(key, _yaml_type(value), _shown(value), Config._env_key(key), profile_words(key), "")  # pyright: ignore[reportPrivateUsage]
                    )
        groups.append((title, keys))

    unread = sorted(key for key in base if key.startswith("baton.") and key not in covered)
    if unread:
        raise ValueError(f"pyfly.yaml sets keys no properties class reads: {', '.join(unread)}")
    missing = sorted(covered - DESCRIPTIONS.keys())
    if missing:
        raise ValueError(f"keys without a sentence in tools/docs_configuration.py: {', '.join(missing)}")
    stale = sorted(DESCRIPTIONS.keys() - covered)
    if stale:
        raise ValueError(f"sentences for keys the code no longer reads: {', '.join(stale)}")
    described = [
        (title, [Key(k.key, k.kind, k.default, k.environment, k.profiles, DESCRIPTIONS[k.key]) for k in keys])
        for title, keys in groups
    ]

    pyfly: list[Key] = []
    for key, description in PYFLY_KEYS.items():
        if key not in base:
            raise ValueError(f"{key} is no longer in pyfly.yaml: remove it from PYFLY_KEYS or restore it")
        value = base[key]
        pyfly.append(Key(key, _yaml_type(value), _shown(value), Config._env_key(key), profile_words(key), description))  # pyright: ignore[reportPrivateUsage]
    described.append(("pyfly settings an operator sets", pyfly))
    return described


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def render(groups: list[tuple[str, list[Key]]]) -> str:
    parts = [INTRO]
    for title, keys in groups:
        lines = [
            f"## {title}",
            "",
            "| Key | Type | Default | Profiles | Environment variable | What it sets |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        lines.extend(
            f"| `{key.key}` | {_cell(key.kind)} | {_cell(key.default)} | {_cell(key.profiles)} | `{key.environment}` | "
            f"{_cell(key.description)} |"
            for key in keys
        )
        parts.append("\n".join(lines) + "\n")
    parts.append(
        "The other `pyfly.*` keys in `resources/pyfly.yaml` (the web layer, CQRS, events, MCP sessions, security, log "
        "redaction, and observability) are fixed choices of baton's build; leave them as they are.\n"
    )
    parts.append(SEE_ALSO)
    return "\n".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="exit 1 when the page is not current; write nothing")
    arguments = parser.parse_args(argv)
    page = render(collect())
    current = REFERENCE.read_text(encoding="utf-8") if REFERENCE.is_file() else ""
    name = REFERENCE.relative_to(ROOT)
    if current == page:
        print(f"{name} is current")
        return 0
    if arguments.check:
        print(f"{name} is not current: run uv run python tools/docs_configuration.py")
        return 1
    REFERENCE.parent.mkdir(parents=True, exist_ok=True)
    REFERENCE.write_text(page, encoding="utf-8", newline="\n")
    print(f"wrote {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
