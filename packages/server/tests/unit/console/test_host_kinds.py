"""The console names every host kind the server sends: ``HOST_KINDS`` in
``console/projects/baton-ui/src/lib/attribution/agents.ts`` is the contract's hook, SDK and direct kinds
(``SessionStartRequest.host_kind``) and ``mcp:<host>`` for each MCP host the server writes, the connector hosts of a
connector's agent and the hosts ``baton_session`` reads from a client's name. A host kind added to the contract or to
the server fails here until the console lists it; the console's types and spec then fail until it names it."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from baton_server.identity.domain.devices import CONNECTOR_HOSTS
from baton_server.integration.mcp.tools.sessions import CHAT_CLIENTS, CODING_CLIENTS

ROOT = Path(__file__).resolve().parents[5]
CONTRACT = ROOT / "contracts" / "openapi.yaml"
AGENTS = ROOT / "console" / "projects" / "baton-ui" / "src" / "lib" / "attribution" / "agents.ts"


def contract_pattern() -> str:
    document: dict[str, Any] = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    return str(document["components"]["schemas"]["SessionStartRequest"]["properties"]["host_kind"]["pattern"])


def console_host_kinds() -> list[str]:
    found = re.search(r"export const HOST_KINDS = \[(.*?)\] as const;", AGENTS.read_text(encoding="utf-8"), re.DOTALL)
    assert found is not None, f"{AGENTS} no longer lists HOST_KINDS"
    return re.findall(r"'([^']+)'", found.group(1))


def test_the_console_lists_exactly_the_host_kinds_the_server_sends() -> None:
    pattern = contract_pattern()
    alternatives = re.fullmatch(r"\^\((.*)\)\$", pattern)
    assert alternatives is not None, pattern
    named = [one for one in alternatives.group(1).split("|") if not one.startswith("mcp:")]
    # Every alternative but the named kinds is the one family of MCP clients, mcp:<host>.
    assert [one for one in alternatives.group(1).split("|") if one.startswith("mcp:")] == ["mcp:[A-Za-z0-9._:-]{1,120}"]
    hosts = {*CONNECTOR_HOSTS, *CHAT_CLIENTS.values(), *(host for _, host in CODING_CLIENTS), "other"}
    mcp = {f"mcp:{host}" for host in hosts}
    assert all(re.fullmatch(pattern, kind) for kind in mcp)

    listed = console_host_kinds()

    assert len(listed) == len(set(listed))
    assert set(listed) == {*named, *mcp}
