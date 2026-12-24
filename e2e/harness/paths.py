"""Where the harness finds the repository's contracts, deployment files, fixtures and plugin manifests.

Every path here belongs to its owner (docs/architecture/layout.md); the harness only reads them, so the suite always
runs against what the repository really holds.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]

OPENAPI = REPO_ROOT / "contracts" / "openapi.yaml"
MCP_TOOLS = REPO_ROOT / "contracts" / "mcp-tools.json"

SERVER_PACKAGE = REPO_ROOT / "packages" / "server"
COMPOSE_FILE = REPO_ROOT / "deploy" / "compose" / "compose.yaml"
# The installation block of data-model.md "Roles and grants", shipped by the Database engineer.
POSTGRES_INSTALLATION = REPO_ROOT / "deploy" / "postgres" / "install.sql"
# The baton realm, shipped by the Security engineer (contracts/mcp-auth.md, "Keycloak realm settings").
KEYCLOAK_REALM = REPO_ROOT / "deploy" / "keycloak" / "realm-baton.json"
# The deployment provider of the compose stack, which the console signs in at (ADR 0049 decision 15).
OPERATOR_REALM = REPO_ROOT / "deploy" / "keycloak" / "realm-operator.json"

# Recorded host payloads (contracts/hooks.md, "Fixtures and tests"), owned by the DevEx engineer.
HOST_FIXTURES = REPO_ROOT / "packages" / "cli" / "tests" / "fixtures" / "hosts"
# The plugins (contracts/packaging.md): Claude Code's declares the hook commands and timeouts it runs; Codex's ships
# only the skill and the AGENTS.md snippet, and `baton hooks install --codex` writes its hooks (D312).
CLAUDE_CODE_PLUGIN = REPO_ROOT / "integrations" / "claude-code-plugin"
CODEX_PLUGIN = REPO_ROOT / "integrations" / "codex-plugin"


def compose_image(service: str) -> str:
    """The digest-pinned image of a compose service, so the suite runs the same PostgreSQL and Keycloak as compose."""
    document: dict[str, Any] = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))
    image = document["services"][service]["image"]
    if not isinstance(image, str) or "@sha256:" not in image:
        raise ValueError(f"{COMPOSE_FILE}: the {service} image must be pinned by digest, found {image!r}")
    return image
