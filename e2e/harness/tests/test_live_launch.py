"""The live Codex launch passes the hooks ``baton hooks install --codex`` writes through ``-c`` exactly: TOML reads back
what the CLI wrote."""

from __future__ import annotations

import shutil
import string
import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from hypothesis import given
from hypothesis import strategies as st

from e2e.harness.cli import scripts_directory
from e2e.live import hosts
from e2e.live.hosts import toml_value

bare_keys = st.text(alphabet=string.ascii_letters + string.digits + "_-", min_size=1, max_size=12)
scalars = st.one_of(st.text(), st.integers(min_value=-(2**63), max_value=2**63 - 1), st.booleans())
manifests = st.recursive(
    scalars, lambda inner: st.lists(inner, max_size=4) | st.dictionaries(bare_keys, inner, max_size=4), max_leaves=12
)


@given(manifests)
def test_toml_reads_back_every_manifest_value(value: Any) -> None:
    assert tomllib.loads(f"v = {toml_value(value)}")["v"] == value


def test_the_codex_hook_group_of_the_plugin_survives_the_conversion() -> None:
    group = [{"matcher": "^apply_patch$", "hooks": [{"type": "command", "command": "baton hook codex pre-tool"}]}]
    assert tomllib.loads(f"v = {toml_value(group)}")["v"] == group


def test_the_live_codex_run_passes_the_hooks_baton_hooks_install_writes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """D312: the Codex plugin ships no hooks; the live run passes the eight entries the CLI writes, unchanged."""
    seen: list[list[str]] = []
    real = hosts.processes.run

    def run(argv: list[str], **options: Any) -> Any:
        if Path(argv[0]).name != "codex":
            return real(argv, **options)  # baton hooks install --codex, in its throwaway home
        seen.append(list(argv))
        return None

    monkeypatch.setattr(hosts.processes, "run", run)
    monkeypatch.setattr(hosts, "program", lambda name: name)
    seat = SimpleNamespace(
        checkout=SimpleNamespace(root=tmp_path),
        device=SimpleNamespace(
            login=SimpleNamespace(token="btn_dev_live"),  # noqa: S106 (a test token)
            machine=SimpleNamespace(data_dir=tmp_path),
        ),
    )

    hosts.run_codex(cast(Any, seat), "http://127.0.0.1:9", "edit a file")

    argv = seen[0]
    overrides = dict(argv[index + 1].split("=", 1) for index, word in enumerate(argv) if word == "-c")
    launcher = Path(str(shutil.which("baton", path=str(scripts_directory())))).resolve()
    command = f"{launcher} hook codex pre-tool"
    assert tomllib.loads(f"v = {overrides['hooks.PreToolUse']}")["v"] == [
        {
            "matcher": "^apply_patch$",
            "hooks": [{"type": "command", "timeout": 5, "command": command, "commandWindows": command}],
        }
    ]
    assert len(overrides) == 8
