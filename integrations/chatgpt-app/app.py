"""Check baton's ChatGPT app definition and build its plugin package for one deployment.

```bash
uv run python integrations/chatgpt-app/app.py check
uv run python integrations/chatgpt-app/app.py package --baton-url https://baton.example.org \\
    --issuer https://id.example.org/realms/firefly --privacy-url https://example.org/baton/notice --out dist/
```

``check`` compares ``app.json`` with the contracts and exits 1 on any difference:

- its tools are exactly the chat core set that contracts/mcp.md names under "Tool profiles", in the order of
  contracts/mcp-tools.json, with the counts the contract states, and, in the workspace, the server's ``CHAT_CORE``;
- every listed tool has a title, ``readOnlyHint`` and ``destructiveHint``, which ChatGPT reads to decide what to
  confirm;
- the listing fits ChatGPT's limits (display name and short description 30 characters, long description 4,000, at
  most three default prompts of 128 characters) and its icons are PNG files under brand/exports/.

``package`` writes ``firefly-baton.zip``: an Agent Plugins package (``plugin.json``, ``mcp.json``, ``assets/``)
whose MCP server is the deployment's ``/mcp`` (``--full`` for ``/mcp/all``) with OAuth through the organization's
Keycloak realm and dynamic client registration. It never holds a client secret or a token.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
import zipfile
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
DEFINITION = Path("integrations/chatgpt-app/app.json")
CATALOG = Path("contracts/mcp-tools.json")
CONTRACT = Path("contracts/mcp.md")
CLI_PROJECT = Path("packages/cli/pyproject.toml")
PLUGIN_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
MCP_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json"
LIMITS = {"displayName": 30, "shortDescription": 30, "longDescription": 4000}
PROMPTS, PROMPT_LENGTH = 3, 128
ICONS = {"logo": "logo.png", "logoDark": "logo-dark.png", "composerIcon": "composer-icon.png"}
ICONS["composerIconDark"] = "composer-icon-dark.png"
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
_CORE_BULLET = "- **The core set**"
_COUNTS = re.compile(r"(\d+) of the (\d+) tools")


def load_definition(root: Path = ROOT) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads((root / DEFINITION).read_text(encoding="utf-8")))


def load_catalog(root: Path = ROOT) -> list[dict[str, Any]]:
    data = cast(dict[str, Any], json.loads((root / CATALOG).read_text(encoding="utf-8")))
    return cast(list[dict[str, Any]], data["tools"])


def contract_core_set(root: Path = ROOT) -> list[str]:
    """The chat core set as contracts/mcp.md names it, in the order of contracts/mcp-tools.json.

    The bullet that starts with "The core set" names the tools in backticks and ends with "N of the M tools"; a
    count that differs from the names or the catalog raises, since then the contract itself disagrees.
    """
    text = (root / CONTRACT).read_text(encoding="utf-8")
    start = text.index(_CORE_BULLET)
    end = text.find("\n- **", start + len(_CORE_BULLET))
    bullet = text[start : end if end != -1 else len(text)]
    catalog = [tool["name"] for tool in load_catalog(root)]
    named = set(re.findall(r"`([a-z_]+)`", bullet)) & set(catalog)
    counts = _COUNTS.search(bullet)
    if counts is None:
        raise ValueError(f'{CONTRACT}: the core set bullet does not say "N of the M tools"')
    if (int(counts[1]), int(counts[2])) != (len(named), len(catalog)):
        raise ValueError(
            f"{CONTRACT} says {counts[0]}, but it names {len(named)} tools and the catalog has {len(catalog)}"
        )
    return [name for name in catalog if name in named]


def tool_problems(tools: list[str], core: list[str], catalog: list[dict[str, Any]]) -> list[str]:
    """What differs between the definition's tools and the core set, and what a listed tool's annotations lack."""
    problems = [f"the definition leaves out {name}" for name in core if name not in tools]
    problems += [f"{name} is not in the chat core set" for name in tools if name not in core]
    shared = [name for name in tools if name in core]
    expected = [name for name in core if name in shared]
    for given, wanted in zip(shared, expected, strict=True):
        if given != wanted:
            problems.append(f"the tools are not in the contract's order: {given} before {wanted}")
            break
    by_name = {tool["name"]: tool for tool in catalog}
    for name in shared:
        annotations = cast(dict[str, Any], by_name[name].get("annotations") or {})
        if not by_name[name].get("title"):
            problems.append(f"{name} has no title")
        for hint in ("readOnlyHint", "destructiveHint"):
            if not isinstance(annotations.get(hint), bool):
                problems.append(f"{name} has no {hint}, so ChatGPT cannot tell whether to confirm it")
    return problems


def listing_problems(definition: dict[str, Any], root: Path = ROOT) -> list[str]:
    """Where the listing breaks ChatGPT's limits or takes an icon from outside the brand."""
    problems: list[str] = []
    for field, limit in LIMITS.items():
        value = definition.get(field)
        if not isinstance(value, str) or not value:
            problems.append(f"{field} is missing")
        elif len(value) > limit:
            problems.append(f"{field} is {len(value)} characters; ChatGPT allows {limit}")
    prompts = definition.get("defaultPrompt") or []
    if len(prompts) > PROMPTS:
        problems.append(f"defaultPrompt has {len(prompts)} prompts; ChatGPT allows {PROMPTS}")
    problems += [
        f"defaultPrompt {index + 1} is {len(prompt)} characters; ChatGPT allows {PROMPT_LENGTH}"
        for index, prompt in enumerate(prompts)
        if len(prompt) > PROMPT_LENGTH
    ]
    if not _COLOR.match(str(definition.get("brandColor", ""))):
        problems.append("brandColor is not a #rrggbb color")
    icons = cast(dict[str, str], definition.get("icons") or {})
    for key in ICONS:
        path = icons.get(key, "")
        if not (path.startswith("brand/exports/") and path.endswith(".png")):
            problems.append(f"icons.{key} must be a PNG under brand/exports/")
        elif not (root / path).is_file():
            problems.append(f"icons.{key}: {path} does not exist")
    return problems


def server_core_set() -> list[str] | None:
    """The server's ``CHAT_CORE`` (in its own order), or None outside the workspace, where the server package is
    not installed."""
    try:
        from baton_server.integration.mcp.profiles import CHAT_CORE
    except ImportError:
        return None
    return list(CHAT_CORE)


def check(root: Path = ROOT) -> list[str]:
    definition = load_definition(root)
    core = contract_core_set(root)
    problems = tool_problems(list(definition["tools"]), core, load_catalog(root))
    return problems + listing_problems(definition, root)


def _https(url: str, what: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError(f"{what} must be an HTTPS address without credentials: {url}")
    if parts.query or parts.fragment:
        raise ValueError(f"{what} must be an HTTPS address without a query or fragment: {url}")
    return url.rstrip("/")


def build_package(
    root: Path,
    out: Path,
    *,
    baton_url: str,
    issuer: str,
    privacy_url: str,
    terms_url: str | None = None,
    full: bool = False,
) -> Path:
    """Write ``firefly-baton.zip`` into ``out`` for the deployment at ``baton_url`` and return its path."""
    baton = _https(baton_url, "--baton-url")
    realm = _https(issuer, "--issuer")
    privacy = _https(privacy_url, "--privacy-url")
    terms = _https(terms_url, "--terms-url") if terms_url else None
    definition = load_definition(root)
    problems = check(root)
    if problems:
        raise ValueError("app.json does not pass the check: " + "; ".join(problems))
    version = tomllib.loads((root / CLI_PROJECT).read_text(encoding="utf-8"))["project"]["version"]
    interface: dict[str, Any] = {
        key: definition[key]
        for key in ("displayName", "shortDescription", "longDescription", "developerName", "category")
    }
    interface |= {
        "capabilities": definition["capabilities"],
        "defaultPrompt": definition["defaultPrompt"],
        "brandColor": definition["brandColor"],
        "websiteURL": baton,
        "privacyPolicyURL": privacy,
        **{key: f"./assets/{name}" for key, name in ICONS.items()},
    }
    if terms:
        interface["termsOfServiceURL"] = terms
    plugin = {
        "$schema": PLUGIN_SCHEMA,
        "name": definition["name"],
        "version": version,
        "description": definition["shortDescription"],
        "author": {"name": definition["developerName"]},
        "homepage": baton,
        "license": "Apache-2.0",
        "keywords": ["coordination", "claims", "handoffs", "research", "documents"],
        "extensions": {"com.openai": {"interface": interface}},
    }
    auth = definition["auth"]
    mcp = {
        "$schema": MCP_SCHEMA,
        "mcpServers": {
            definition["mcp"]["server"]: {
                "type": definition["mcp"]["transport"],
                "url": baton + definition["mcp"]["fullPath" if full else "path"],
                "extensions": {
                    "com.openai": {
                        "auth": {
                            "type": auth["type"],
                            "authorizationUrl": f"{realm}/protocol/openid-connect/auth",
                            "tokenUrl": f"{realm}/protocol/openid-connect/token",
                            "registrationUrl": f"{realm}/clients-registrations/openid-connect",
                            "client": {"mode": auth["client"]},
                            "baseScopes": auth["scopes"],
                        }
                    }
                },
            }
        },
    }
    out.mkdir(parents=True, exist_ok=True)
    archive = out / f"{definition['name']}.zip"
    folder = definition["name"]
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as package:
        package.writestr(f"{folder}/plugin.json", json.dumps(plugin, indent=2, ensure_ascii=False) + "\n")
        package.writestr(f"{folder}/mcp.json", json.dumps(mcp, indent=2, ensure_ascii=False) + "\n")
        for key, name in ICONS.items():
            package.writestr(f"{folder}/assets/{name}", (root / definition["icons"][key]).read_bytes())
    return archive


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Check baton's ChatGPT app definition and build its package.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="compare app.json with the contracts and the server")
    package = commands.add_parser("package", help="build the plugin package for one deployment")
    package.add_argument("--baton-url", required=True, help="the deployment's public HTTPS address")
    package.add_argument("--issuer", required=True, help="the Keycloak realm, https://<keycloak>/realms/<realm>")
    package.add_argument("--privacy-url", required=True, help="the organization's published processing notice")
    package.add_argument("--terms-url", help="the organization's terms of use, when it has them")
    package.add_argument("--full", action="store_true", help="list every tool (/mcp/all) instead of the core set")
    package.add_argument("--out", type=Path, default=Path("dist"), help="the folder to write the package to")
    options = parser.parse_args(arguments)
    if options.command == "check":
        problems = check(ROOT)
        server = server_core_set()
        if server is None:
            problems.append("baton_server is not importable: run this with uv run in the workspace")
        elif set(server) != set(contract_core_set(ROOT)):
            # The server lists its profile in the catalog's order, so only the members are compared.
            differ = sorted(set(server) ^ set(contract_core_set(ROOT)))
            problems.append(f"the server's CHAT_CORE and contracts/mcp.md differ in: {', '.join(differ)}")
        for problem in problems:
            sys.stderr.write(f"chatgpt-app: {problem}\n")
        if not problems:
            tools = len(load_definition(ROOT)["tools"])
            sys.stdout.write(
                f"chatgpt-app: app.json lists the {tools} chat core tools of the contract and the server\n"
            )
        return 1 if problems else 0
    try:
        archive = build_package(
            ROOT,
            options.out,
            baton_url=options.baton_url,
            issuer=options.issuer,
            privacy_url=options.privacy_url,
            terms_url=options.terms_url,
            full=options.full,
        )
    except ValueError as error:
        sys.stderr.write(f"chatgpt-app: {error}\n")
        return 2
    sys.stdout.write(f"chatgpt-app: wrote {archive}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
