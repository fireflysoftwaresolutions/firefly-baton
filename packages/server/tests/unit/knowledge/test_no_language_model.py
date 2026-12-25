"""AC-251 (R50.7): no language model decides anything baton does, so the server depends on no language model client.

The lessons a briefing holds are chosen by ``rank`` (test_lessons.py proves five tied lessons give the same three in
one order however they are read). This walks the locked dependencies of the server package, with the extras it
installs, and fails naming each language model client the walk reaches."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[5]
SERVER = "firefly-baton-server"

# Clients of hosted and local language models, and the frameworks that wrap them.
CLIENTS = re.compile(
    r"anthropic|claude-agent-sdk|openai(-agents)?|google-genai|google-generativeai|google-cloud-aiplatform|vertexai"
    r"|mistralai|cohere|ollama|groq|together|litellm|langchain(-.+)?|llama-index(-.+)?|transformers|huggingface-hub"
)


def reached(lock: dict[str, Any], start: str) -> set[str]:
    """Every package the lock reaches from ``start``, through its dependencies and the extras each edge asks for."""
    packages = {package["name"]: package for package in lock["package"]}
    seen: set[str] = set()
    todo: list[tuple[str, tuple[str, ...]]] = [(start, ())]
    while todo:
        name, extras = todo.pop()
        package = packages[name]
        key_seen = f"{name}[{','.join(sorted(extras))}]"
        if key_seen in seen:
            continue
        seen.add(key_seen)
        edges = list(package.get("dependencies", []))
        for extra in extras:
            edges += package.get("optional-dependencies", {}).get(extra, [])
        todo += [(edge["name"], tuple(edge.get("extra", ()))) for edge in edges]
    return {key.split("[", 1)[0] for key in seen}


def test_the_server_depends_on_no_language_model_client() -> None:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))

    dependencies = reached(lock, SERVER)

    assert "pyfly" in dependencies  # the walk follows the server's own dependencies
    assert sorted(name for name in dependencies if CLIENTS.fullmatch(name)) == []


def test_the_walk_finds_a_client_an_extra_brings_in() -> None:
    lock = {
        "package": [
            {"name": "app", "dependencies": [{"name": "lib", "extra": ["agents"]}]},
            {"name": "lib", "optional-dependencies": {"agents": [{"name": "openai-agents"}]}},
            {"name": "openai-agents", "dependencies": [{"name": "openai"}]},
            {"name": "openai"},
        ]
    }

    assert sorted(name for name in reached(lock, "app") if CLIENTS.fullmatch(name)) == ["openai", "openai-agents"]
