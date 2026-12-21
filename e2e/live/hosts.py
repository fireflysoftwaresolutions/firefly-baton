"""The real Claude Code and Codex, run headless with the baton plugins against the suite's local server.

Opt in with ``--e2e-live``: each run spends the developer's own plan (R40: individual Claude and ChatGPT plans only),
so CI never runs these. The hosts keep the developer's home and sign-in (that is their plan); only baton's own state
is redirected: ``BATON_URL`` at the local server, ``BATON_TOKEN`` with the simulated device's token, and
``BATON_DATA_DIR`` in the test's folder, so nothing reaches the developer's own baton setup.

- Claude Code: ``claude -p`` with ``--plugin-dir integrations/claude-code-plugin``, ``--setting-sources project`` (no
  user settings or other plugins), ``--permission-mode bypassPermissions`` and a small model.
- Codex: ``codex exec`` with the plugin's hooks passed inline (``-c hooks.<Event>=…``) and
  ``--dangerously-bypass-hook-trust``, as the hosts research ran it; stdin is closed, or ``codex exec`` waits on it.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Mapping
from typing import Any

from e2e.harness import processes
from e2e.harness.cli import scripts_directory
from e2e.harness.errors import FeatureMissingError
from e2e.harness.paths import CLAUDE_CODE_PLUGIN, CODEX_PLUGIN
from e2e.harness.world import Seat

RUN_SECONDS = 240.0


def program(name: str) -> str | None:
    return shutil.which(name)


def live_environment(seat: Seat, server_url: str) -> dict[str, str]:
    environment = {key: value for key, value in os.environ.items() if not key.startswith(("BATON_", "PYFLY_"))}
    environment.update(
        {
            "PATH": os.pathsep.join([str(scripts_directory()), os.environ.get("PATH", "")]),
            "BATON_URL": server_url,
            "BATON_TOKEN": seat.device.login.token,
            "BATON_DATA_DIR": str(seat.device.machine.data_dir),
        }
    )
    return environment


def run_claude(seat: Seat, server_url: str, prompt: str, *, model: str = "haiku") -> processes.Completed:
    if not (CLAUDE_CODE_PLUGIN / "hooks" / "hooks.json").is_file():
        raise FeatureMissingError("integrations/claude-code-plugin is not built yet")
    argv = [
        program("claude") or "claude",
        "-p",
        prompt,
        "--plugin-dir",
        str(CLAUDE_CODE_PLUGIN),
        "--setting-sources",
        "project",
        "--permission-mode",
        "bypassPermissions",
        "--model",
        model,
        "--output-format",
        "json",
    ]
    return processes.run(argv, cwd=seat.checkout.root, env=live_environment(seat, server_url), timeout=RUN_SECONDS)


def toml_string(text: str) -> str:
    """A TOML basic string: quote, backslash and the control characters escaped, every other character as itself.

    Not ``json.dumps``: JSON writes characters beyond U+FFFF as surrogate pairs and leaves DEL raw, and TOML
    accepts neither.
    """
    escaped = []
    for character in text:
        code = ord(character)
        if character in {'"', "\\"}:
            escaped.append("\\" + character)
        elif code < 0x20 or code == 0x7F:
            escaped.append(f"\\u{code:04X}")
        else:
            escaped.append(character)
    return '"' + "".join(escaped) + '"'


def toml_value(value: Any) -> str:
    """A JSON value as a TOML inline value, for Codex's ``-c key=value`` overrides."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return json.dumps(value)
    if isinstance(value, str):
        return toml_string(value)
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(item) for item in value) + "]"
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{key} = {toml_value(item)}" for key, item in value.items()) + "}"
    raise TypeError(f"no TOML form for {value!r}")


def run_codex(seat: Seat, server_url: str, prompt: str) -> processes.Completed:
    manifest = CODEX_PLUGIN / "hooks.json"
    if not manifest.is_file():
        raise FeatureMissingError("integrations/codex-plugin is not built yet")
    hooks: dict[str, Any] = json.loads(manifest.read_text(encoding="utf-8"))["hooks"]
    argv = [program("codex") or "codex", "exec", "--dangerously-bypass-hook-trust", "-s", "workspace-write"]
    for event, groups in hooks.items():
        argv += ["-c", f"hooks.{event}={toml_value(groups)}"]
    argv.append(prompt)
    return processes.run(argv, cwd=seat.checkout.root, env=live_environment(seat, server_url), timeout=RUN_SECONDS)
