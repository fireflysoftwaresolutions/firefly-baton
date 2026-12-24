"""Check the agent host integrations against contracts/packaging.md and the hosts' own manifest formats.

What it checks, each against the file that is the source of truth:

- Every manifest matches its schema: the Claude Code plugin, marketplace, hooks and MCP files (code.claude.com
  plugin and marketplace references, Claude Code 2.1.353); the Codex plugin and marketplace files (the legacy
  ``.codex-plugin`` layout Codex 0.177.4 reads, D301); and the pull request check action (a composite action).
- The Claude Code plugin's ``hooks/hooks.json`` and the cloud ``.claude/settings.json`` equal the JSON in
  packaging.md, and both ``.mcp.json`` files equal its one-line MCP configuration.
- The Codex plugin ships no hooks and no MCP server: ``baton hooks install --codex`` writes both on the member's
  device (D312, packaging.md "Codex: the plugin and baton hooks install --codex").
- ``baton hooks install --claude-code`` writes the contract's matchers, timeouts and words (``baton_cli.install``).
- The skill: at most 5,000 characters, named ``baton``, its references list every tool of contracts/mcp-tools.json,
  and each plugin's copy equals it.
- Every version follows the CLI's (tools/build_integrations.py stamps them), and the action uses only actions
  pinned by commit SHA and never pastes an expression into a run script.

Usage: uv run python tools/check_integrations.py [ROOT]
Fix:   uv run python tools/build_integrations.py   (versions and skill copies); the message names any other fix.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any, cast

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from jsonschema.exceptions import best_match as _untyped_best_match  # pyright: ignore[reportUnknownVariableType]

from baton_cli.install import CLAUDE_EVENTS

if __package__ in (None, ""):  # run as a script: put the repository root on the path, for `tools.*`
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.build_integrations import (
    CLAUDE_MARKETPLACE,
    CLAUDE_PLUGIN,
    CODEX_MARKETPLACE,
    CODEX_PLUGIN,
    SKILL_COPIES,
    SKILL_FILE,
    SKILL_SOURCE,
    BuildError,
    cli_version,
    release_version,
    stamps,
    text_stamps,
)

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = "contracts/packaging.md"
MCP_TOOLS = "contracts/mcp-tools.json"
CLAUDE_HOOKS = "integrations/claude-code-plugin/hooks/hooks.json"
CLAUDE_MCP = "integrations/claude-code-plugin/.mcp.json"
CLAUDE_COMMANDS = "integrations/claude-code-plugin/commands"
CLOUD_SETTINGS = "integrations/claude-code-cloud/.claude/settings.json"
CLOUD_MCP = "integrations/claude-code-cloud/.mcp.json"
CODEX_SNIPPET = "integrations/codex-plugin/agents-snippet.md"
# D312: the Codex plugin carries the skill and the snippet; baton hooks install --codex writes hooks and MCP.
CODEX_NOT_SHIPPED = ("hooks.json", "hooks/hooks.json", "mcp.json", ".mcp.json")
ACTION = "integrations/github-action/action.yml"
TOOL_REFERENCE = f"{SKILL_SOURCE}/references/tools.md"
REPOSITORY = "https://github.com/fireflysoftwaresolutions/firefly-baton.git"
SKILL_LIMIT = 5000
SNIPPET_LIMIT = 1500
FIX_BUILD = "run `uv run python tools/build_integrations.py`"
_TOOL_ROW = re.compile(r"(?m)^\| `([A-Za-z0-9_]+)` \|")
_CHECK_PR = re.compile(r'(?m)^\s*(?:baton|"\$baton") ci check-pr ')
_FROM_LOCK = re.compile(r"\buv sync --frozen\b[^\n]*(?:\\\n[^\n]*)*--package firefly-baton-cli\b")
_FORK = "${{ github.event.pull_request.head.repo.full_name != github.repository }}"
_PINNED = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$")

_STRING: dict[str, Any] = {"type": "string", "minLength": 1}
_HTTPS: dict[str, Any] = {"type": "string", "pattern": "^https://"}
_CALVER: dict[str, Any] = {"type": "string", "pattern": r"^\d{2}\.(?:[1-9]|1[0-2])\.\d+$"}
_PERSON: dict[str, Any] = {
    "type": "object",
    "required": ["name"],
    "properties": {"name": _STRING, "email": _STRING, "url": _HTTPS},
    "additionalProperties": False,
}
_GIT_SUBDIR: dict[str, Any] = {
    "type": "object",
    "required": ["source", "url", "path", "ref"],
    "properties": {
        "source": {"const": "git-subdir"},
        "url": _HTTPS,
        "path": {"type": "string", "pattern": r"^(?!/)(?!.*\.\.)[^\\]+$"},
        "ref": {"type": "string", "pattern": r"^v\d{2}\.(?:[1-9]|1[0-2])\.\d+$"},
        "sha": {"type": "string", "pattern": "^[0-9a-f]{40}$"},
    },
    "additionalProperties": False,
}

# Claude Code 2.1.353: .claude-plugin/plugin.json (code.claude.com/docs/en/plugins-reference). Only the fields baton
# uses are allowed, so a typo fails here instead of being stripped with a warning at load time.
CLAUDE_PLUGIN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["name", "version", "description", "author"],
    "properties": {
        "name": {"type": "string", "pattern": "^[a-z0-9]+(?:-[a-z0-9]+)*$"},
        "displayName": _STRING,
        "version": _CALVER,
        "description": _STRING,
        "author": _PERSON,
        "homepage": _HTTPS,
        "repository": _HTTPS,
        "license": _STRING,
        "keywords": {"type": "array", "items": _STRING},
    },
    "additionalProperties": False,
}
# Claude Code 2.1.353: .claude-plugin/marketplace.json (code.claude.com/docs/en/plugins/marketplace-reference).
CLAUDE_MARKETPLACE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["name", "owner", "description", "plugins"],
    "properties": {
        "name": {"type": "string", "pattern": r"^(?!.*\.\.)[A-Za-z0-9][A-Za-z0-9._-]*$"},
        "owner": _PERSON,
        "description": _STRING,
        "version": _CALVER,
        "plugins": {
            "type": "array",
            "minItems": 1,
            "maxItems": 1,
            "items": {
                "type": "object",
                "required": ["name", "description", "source"],
                "properties": {"name": {"const": "baton"}, "description": _STRING, "source": _GIT_SUBDIR},
                "additionalProperties": False,
            },
        },
    },
    "additionalProperties": False,
}
_CLAUDE_EVENT_NAMES = [
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "PostToolBatch",
    "Stop",
    "SessionEnd",
    "SubagentStart",
    "SubagentStop",
    "Notification",
    "PreCompact",
    "PostCompact",
]
# Claude Code 2.1.353 command hooks (code.claude.com/docs/en/hooks): exec form with args, onFailure 2.1.295 or later.
CLAUDE_HOOKS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["hooks"],
    "properties": {
        "hooks": {
            "type": "object",
            "propertyNames": {"enum": _CLAUDE_EVENT_NAMES},
            "additionalProperties": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "required": ["hooks"],
                    "properties": {
                        "matcher": _STRING,
                        "hooks": {
                            "type": "array",
                            "minItems": 1,
                            "items": {
                                "type": "object",
                                "required": ["type", "command", "args", "timeout", "onFailure"],
                                "properties": {
                                    "type": {"const": "command"},
                                    "command": _STRING,
                                    "args": {"type": "array", "items": {"type": "string"}},
                                    "timeout": {"type": "number", "exclusiveMinimum": 0, "maximum": 600},
                                    "onFailure": {"enum": ["continue", "block"]},
                                },
                                "additionalProperties": False,
                            },
                        },
                    },
                    "additionalProperties": False,
                },
            },
        }
    },
    "additionalProperties": False,
}
# Claude Code 2.1.353 remote MCP servers (code.claude.com/docs/en/mcp): ${VAR} expands in url, headers, headersHelper.
CLAUDE_MCP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["mcpServers"],
    "properties": {
        "mcpServers": {
            "type": "object",
            "minProperties": 1,
            "additionalProperties": {
                "type": "object",
                "required": ["type", "url"],
                "properties": {
                    "type": {"enum": ["http", "sse"]},
                    "url": {"type": "string", "pattern": r"^(?:https://|\$\{[A-Z_][A-Z0-9_]*\})"},
                    "headers": {"type": "object", "additionalProperties": {"type": "string"}},
                    "headersHelper": _STRING,
                },
                "additionalProperties": False,
            },
        }
    },
    "additionalProperties": False,
}
# Codex 0.177.4: the legacy .codex-plugin/plugin.json (codex-rs/core-plugins/src/manifest.rs, RawPluginManifest),
# without the `hooks` and `mcpServers` it could name: the plugin ships neither (D312).
_RELATIVE: dict[str, Any] = {"type": "string", "pattern": r"^\./(?!.*\.\.)"}
CODEX_PLUGIN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["name", "version", "description", "skills", "interface"],
    "properties": {
        "name": {"type": "string", "maxLength": 64, "pattern": r"^(?!.*(?:--|\.\.))[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$"},
        "version": _CALVER,
        "description": _STRING,
        "keywords": {"type": "array", "items": _STRING},
        "skills": _RELATIVE,
        "interface": {
            "type": "object",
            "required": ["displayName", "shortDescription", "developerName", "category"],
            "properties": {
                "displayName": _STRING,
                "shortDescription": _STRING,
                "longDescription": _STRING,
                "developerName": _STRING,
                "category": _STRING,
                "capabilities": {"type": "array", "items": _STRING},
                "websiteURL": _HTTPS,
                "privacyPolicyURL": _HTTPS,
                "termsOfServiceURL": _HTTPS,
                "defaultPrompt": {"type": "array", "maxItems": 3, "items": {"type": "string", "maxLength": 512}},
                "brandColor": {"type": "string", "pattern": "^#[0-9A-Fa-f]{6}$"},
                "composerIcon": _RELATIVE,
                "logo": _RELATIVE,
            },
            "additionalProperties": False,
        },
    },
    "additionalProperties": False,
}
# Codex 0.177.4 .agents/plugins/marketplace.json (codex-rs/core-plugins/src/marketplace.rs; the plugins build docs
# ask for policy and category on every entry).
CODEX_MARKETPLACE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["name", "plugins"],
    "properties": {
        "name": {"type": "string", "pattern": r"^(?!.*\.\.)[a-z0-9][a-z0-9._-]*$"},
        "interface": {
            "type": "object",
            "required": ["displayName"],
            "properties": {"displayName": _STRING},
            "additionalProperties": False,
        },
        "plugins": {
            "type": "array",
            "minItems": 1,
            "maxItems": 1,
            "items": {
                "type": "object",
                "required": ["name", "source", "policy", "category"],
                "properties": {
                    "name": {"const": "baton"},
                    "source": _GIT_SUBDIR,
                    "policy": {
                        "type": "object",
                        "required": ["installation", "authentication"],
                        "properties": {
                            "installation": {"enum": ["AVAILABLE", "INSTALLED_BY_DEFAULT", "NOT_AVAILABLE"]},
                            "authentication": {"enum": ["ON_INSTALL", "ON_USE"]},
                        },
                        "additionalProperties": False,
                    },
                    "category": _STRING,
                },
                "additionalProperties": False,
            },
        },
    },
    "additionalProperties": False,
}
# GitHub composite action metadata (docs.github.com, "Metadata syntax for GitHub Actions").
ACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["name", "description", "inputs", "runs"],
    "properties": {
        "name": _STRING,
        "description": _STRING,
        "author": _STRING,
        "branding": {
            "type": "object",
            "properties": {"icon": _STRING, "color": _STRING},
            "additionalProperties": False,
        },
        "inputs": {
            "type": "object",
            "required": ["baton-url", "token"],
            "additionalProperties": {
                "type": "object",
                "required": ["description", "required"],
                "properties": {"description": _STRING, "required": {"type": "boolean"}, "default": {"type": "string"}},
                "additionalProperties": False,
            },
        },
        "runs": {
            "type": "object",
            "required": ["using", "steps"],
            "properties": {
                "using": {"const": "composite"},
                "steps": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "required": ["name"],
                        "properties": {
                            "name": _STRING,
                            "uses": _STRING,
                            "with": {"type": "object"},
                            "run": _STRING,
                            "shell": {"enum": ["bash"]},
                            "env": {"type": "object", "additionalProperties": {"type": "string"}},
                        },
                        "oneOf": [{"required": ["uses"]}, {"required": ["run", "shell"]}],
                        "additionalProperties": False,
                    },
                },
            },
            "additionalProperties": False,
        },
    },
    "additionalProperties": False,
}

SCHEMAS: dict[str, dict[str, Any]] = {
    CLAUDE_PLUGIN: CLAUDE_PLUGIN_SCHEMA,
    CLAUDE_MARKETPLACE: CLAUDE_MARKETPLACE_SCHEMA,
    CLAUDE_HOOKS: CLAUDE_HOOKS_SCHEMA,
    CLAUDE_MCP: CLAUDE_MCP_SCHEMA,
    CLOUD_SETTINGS: CLAUDE_HOOKS_SCHEMA,
    CLOUD_MCP: CLAUDE_MCP_SCHEMA,
    CODEX_PLUGIN: CODEX_PLUGIN_SCHEMA,
    CODEX_MARKETPLACE: CODEX_MARKETPLACE_SCHEMA,
    ACTION: ACTION_SCHEMA,
}
PLUGIN_FOLDERS = {
    CLAUDE_MARKETPLACE: "integrations/claude-code-plugin",
    CODEX_MARKETPLACE: "integrations/codex-plugin",
}


# jsonschema leaves best_match's return type unknown; it returns the most relevant error, or None for none.
_best_match = cast(Callable[[Iterable[ValidationError]], ValidationError | None], _untyped_best_match)


class _UnreadableError(Exception):
    """A file the check cannot read; the message is the problem to report."""


def _load(root: Path, relative: str) -> Any:
    path = root / relative
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise _UnreadableError(f"{relative}: missing; restore it with `git checkout -- {relative}`") from error
    try:
        return yaml.safe_load(text) if relative.endswith((".yml", ".yaml")) else json.loads(text)
    except (json.JSONDecodeError, yaml.YAMLError) as error:
        kind = "YAML" if relative.endswith((".yml", ".yaml")) else "JSON"
        raise _UnreadableError(f"{relative}: not valid {kind} ({error})") from error


def _schema_problem(relative: str, document: Any) -> str | None:
    validator: Any = Draft202012Validator(SCHEMAS[relative])
    errors = cast(Iterable[ValidationError], validator.iter_errors(document))
    error = _best_match(errors)
    if error is None:
        return None
    parts = cast(Iterable[str | int], error.absolute_path)
    where = "/".join(str(part) for part in parts) or "the top level"
    return f"{relative}: does not match its schema at {where}: {error.message}"


def _contract_section(root: Path, heading: str) -> str:
    text = (root / PACKAGING).read_text(encoding="utf-8")
    if heading not in text:
        raise _UnreadableError(f"{PACKAGING}: the section {heading!r} the check reads is gone; update the check")
    return text.split(heading, 1)[1].split("\n## ", 1)[0]


def contract_claude_hooks(root: Path) -> dict[str, Any]:
    """The Claude Code hook table, the JSON block of packaging.md's "Claude Code `hooks/hooks.json`"."""
    found = re.search(r"```json\n(.*?)```", _contract_section(root, "## Claude Code `hooks/hooks.json`"), re.S)
    if found is None:
        raise _UnreadableError(f"{PACKAGING}: no JSON block under 'Claude Code `hooks/hooks.json`'")
    return cast(dict[str, Any], json.loads(found.group(1)))


def contract_claude_mcp(root: Path) -> dict[str, Any]:
    """The Claude Code ``.mcp.json``, the one-line configuration under the same section."""
    found = re.search(r"`\.mcp\.json`: `(\{.*?\})`", _contract_section(root, "## Claude Code `hooks/hooks.json`"))
    if found is None:
        raise _UnreadableError(f"{PACKAGING}: no `.mcp.json` configuration under 'Claude Code `hooks/hooks.json`'")
    return cast(dict[str, Any], json.loads(found.group(1)))


def _event_differences(relative: str, shipped: Mapping[str, Any], contract: Mapping[str, Any]) -> Iterator[str]:
    for event in sorted(set(shipped) | set(contract)):
        if shipped.get(event) != contract.get(event):
            yield (
                f"{relative}: {event} differs from the JSON in {PACKAGING} (Claude Code `hooks/hooks.json`); "
                "copy the contract's entry"
            )


def _install_problems(contract: Mapping[str, Any]) -> Iterator[str]:
    """``baton hooks install --claude-code`` must write the contract's matchers and timeouts too."""
    for event, word, matcher, timeout in CLAUDE_EVENTS:
        groups = contract["hooks"].get(event)
        if groups is None:
            yield f"packages/cli/src/baton_cli/install.py: CLAUDE_EVENTS has {event}, which {PACKAGING} lacks"
            continue
        hook = groups[0]["hooks"][0]
        if (groups[0].get("matcher"), hook["timeout"], hook["args"][2]) != (matcher, timeout, word):
            yield f"packages/cli/src/baton_cli/install.py: CLAUDE_EVENTS {event} differs from {PACKAGING}"


def _skill_files(folder: Path) -> dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts
    }


def _skill_problems(root: Path) -> Iterator[str]:
    path = root / SKILL_FILE
    if not path.is_file():
        yield f"{SKILL_FILE}: missing; restore it with `git checkout -- {SKILL_SOURCE}`"
        return
    text = path.read_text(encoding="utf-8")
    if len(text) > SKILL_LIMIT:
        yield (
            f"{SKILL_FILE}: {len(text):,} characters; the skill holds at most {SKILL_LIMIT:,} (packaging.md), "
            "so move detail to references/"
        )
    front = text.split("\n---\n", 1)[0] if text.startswith("---\n") else ""
    if not re.search(r"(?m)^name: baton$", front):
        yield f"{SKILL_FILE}: the front matter must say `name: baton`"
    if not re.search(r"(?m)^description: \S", front):
        yield f"{SKILL_FILE}: the front matter needs a `description:` that says when to use the skill"
    reference = root / TOOL_REFERENCE
    listed = set(_TOOL_ROW.findall(reference.read_text(encoding="utf-8"))) if reference.is_file() else set[str]()
    tools = {str(tool["name"]) for tool in json.loads((root / MCP_TOOLS).read_text(encoding="utf-8"))["tools"]}
    for name in sorted(tools - listed):
        yield f"{TOOL_REFERENCE}: no row for {name}, a tool of {MCP_TOOLS}; add it to its group"
    for name in sorted(listed - tools):
        yield f"{TOOL_REFERENCE}: lists {name}, which {MCP_TOOLS} no longer has; remove it"
    source = _skill_files(root / SKILL_SOURCE)
    for copy in SKILL_COPIES:
        folder = root / copy
        current = _skill_files(folder) if folder.is_dir() else {}
        differing = sorted(name for name in set(source) | set(current) if source.get(name) != current.get(name))
        if differing:
            yield f"{copy}: differs from the portable skill ({', '.join(differing)}); {FIX_BUILD}"


def _version_problems(root: Path, documents: Mapping[str, Any]) -> Iterator[str]:
    try:
        version = release_version(cli_version(root))
    except BuildError as error:
        yield str(error)
        return
    for relative, fields in stamps(version).items():
        if relative not in documents:
            continue
        for stamp in fields:
            try:
                current = stamp.read(documents[relative])
            except (KeyError, IndexError, TypeError):
                current = None
            if current != stamp.value:
                yield f"{relative}: {stamp.label} is {current!r}; the CLI's version gives {stamp.value!r}; {FIX_BUILD}"
    for relative, text_fields in text_stamps(version).items():
        path = root / relative
        text = path.read_text(encoding="utf-8") if path.is_file() else None
        for text_stamp in text_fields:
            current = text_stamp.read(text) if text is not None else None
            if current != text_stamp.value:
                expected = text_stamp.value
                yield (
                    f"{relative}: {text_stamp.label} holds {current!r}; the CLI's version gives {expected!r}; "
                    f"{FIX_BUILD}"
                )


def _marketplace_problems(root: Path, relative: str, document: Mapping[str, Any]) -> Iterator[str]:
    source = document["plugins"][0]["source"]
    folder = PLUGIN_FOLDERS[relative]
    if source["url"] != REPOSITORY:
        yield f"{relative}: the plugin source url must be {REPOSITORY}"
    if source["path"] != folder:
        yield f"{relative}: the plugin source path must be {folder}, the plugin's folder"
    if not (root / folder).is_dir():
        yield f"{relative}: the plugin folder {folder} is missing"


def _manifest_path_problems(root: Path, document: Mapping[str, Any]) -> Iterator[str]:
    if not (root / "integrations/codex-plugin" / str(document["skills"])).is_dir():
        yield f"{CODEX_PLUGIN}: skills names {document['skills']}, which the plugin does not have"
    for name in CODEX_NOT_SHIPPED:
        if (root / "integrations/codex-plugin" / name).exists():
            yield (
                f"integrations/codex-plugin/{name}: the Codex plugin ships no hooks and no MCP server; "
                "`baton hooks install --codex` writes them on the device (D312); delete the file"
            )


def _command_problems(root: Path) -> Iterator[str]:
    folder = root / CLAUDE_COMMANDS
    commands = sorted(folder.glob("*.md")) if folder.is_dir() else []
    if not commands:
        yield f"{CLAUDE_COMMANDS}: no command files; packaging.md lists commands/ in the plugin"
    for command in commands:
        text = command.read_text(encoding="utf-8")
        if not re.match(r"---\n(?:.*\n)*?description: \S.*\n(?:.*\n)*?---\n", text):
            yield f"{CLAUDE_COMMANDS}/{command.name}: needs front matter with a `description:`"


def _action_problems(document: Mapping[str, Any]) -> Iterator[str]:
    steps = cast(list[dict[str, Any]], document["runs"]["steps"])
    for step in steps:
        uses = step.get("uses")
        if uses is not None and not _PINNED.match(str(uses)):
            yield f"{ACTION}: step {step['name']!r} uses {uses}, which is not pinned by a full commit SHA"
        run = str(step.get("run", ""))
        if "${{" in run:
            yield f"{ACTION}: step {step['name']!r} puts ${{{{ … }}}} inside its run script; pass the value through env"
        if "GITHUB_PATH" in run or "GITHUB_ENV" in run:
            yield (
                f"{ACTION}: step {step['name']!r} writes GITHUB_PATH or GITHUB_ENV, which zizmor reports as code "
                "execution (github-env); call the installed tool by its path instead"
            )
    command = str(steps[-1].get("run", ""))
    flags = ("--base ", "--head ", "--base-branch ", "--head-branch ", '--on-unreachable "$ON_UNREACHABLE"')
    if not _CHECK_PR.search(command) or not all(flag in command for flag in flags):
        yield f"{ACTION}: the last step must run `baton ci check-pr` with {', '.join(f.strip() for f in flags)}"
    installs = [str(step.get("run", "")) for step in steps]
    if not any(_FROM_LOCK.search(run) for run in installs) or any(
        "uv tool install" in run or "pip install" in run for run in installs
    ):
        yield (
            f"{ACTION}: install the CLI with `uv sync --frozen --package firefly-baton-cli` from the action's own "
            "uv.lock; `uv tool install` and `pip install` ignore the lock's versions and hashes"
        )
    inputs = cast(dict[str, Any], document.get("inputs") or {})
    rule = cast(dict[str, Any], inputs.get("on-unreachable") or {})
    if str(rule.get("default", "")) != "pass":
        yield f"{ACTION}: the on-unreachable input must default pass, baton's own default (ADR 0027, decision 5)"
    if "fork" in inputs:
        yield (
            f"{ACTION}: `fork` must not be an input: the action computes it from the event's repositories, so no "
            "workflow can switch it off (ADR 0027, decision 6)"
        )
    if cast(dict[str, Any], steps[-1].get("env") or {}).get("FORK") != _FORK:
        yield f"{ACTION}: the last step's FORK must be `{_FORK}`, from github.event.pull_request.head.repo.full_name"


def problems(root: Path = ROOT) -> list[str]:
    """Every way the integrations under ``root`` differ from the contract and the hosts' formats."""
    found: list[str] = []
    documents: dict[str, Any] = {}
    for relative in SCHEMAS:
        try:
            document = _load(root, relative)
        except _UnreadableError as error:
            found.append(str(error))
            continue
        schema_problem = _schema_problem(relative, document)
        if schema_problem is not None:
            found.append(schema_problem)
            continue
        documents[relative] = document
    try:
        contract = contract_claude_hooks(root)
        claude_mcp = contract_claude_mcp(root)
    except _UnreadableError as error:
        return [*found, str(error)]

    for relative in (CLAUDE_HOOKS, CLOUD_SETTINGS):
        if relative in documents:
            found += _event_differences(relative, documents[relative]["hooks"], contract["hooks"])
    for relative in (CLAUDE_MCP, CLOUD_MCP):
        if relative in documents and documents[relative] != claude_mcp:
            source = f"{CLAUDE_MCP} and " if relative == CLOUD_MCP else ""
            found.append(f"{relative}: differs from {source}the `.mcp.json` in {PACKAGING}; copy the contract's")
    found += _install_problems(contract)
    for relative in (CLAUDE_MARKETPLACE, CODEX_MARKETPLACE):
        if relative in documents:
            found += _marketplace_problems(root, relative, documents[relative])
    if CODEX_PLUGIN in documents:
        found += _manifest_path_problems(root, documents[CODEX_PLUGIN])
    if ACTION in documents:
        found += _action_problems(documents[ACTION])
    found += _command_problems(root)
    snippet = root / CODEX_SNIPPET
    if not snippet.is_file():
        found.append(f"{CODEX_SNIPPET}: missing; packaging.md lists an AGENTS.md snippet in the Codex plugin")
    elif len(snippet.read_text(encoding="utf-8")) > SNIPPET_LIMIT:
        found.append(f"{CODEX_SNIPPET}: over {SNIPPET_LIMIT:,} characters; a snippet others paste stays short")
    found += _skill_problems(root)
    found += _version_problems(root, documents)
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "root", nargs="?", type=Path, default=ROOT, metavar="ROOT", help="the repository root (default: this checkout)"
    )
    root = parser.parse_args(argv).root.resolve()
    if not (root / PACKAGING).is_file():
        print(
            f"check_integrations: {root} is not a firefly-baton checkout (it has no {PACKAGING}); "
            "run this inside the checkout, or pass the repository's root",
            file=sys.stderr,
        )
        return 2
    found = problems(root)
    for problem in found:
        print(problem)
    if found:
        print(f"integrations: {len(found)} problem(s); fix them, then run this again")
        return 1
    print(f"integrations: ok ({len(SCHEMAS)} manifests, the skill and its {len(SKILL_COPIES)} copies)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
