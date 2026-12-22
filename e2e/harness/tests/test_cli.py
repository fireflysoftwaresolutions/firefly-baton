"""A simulated machine keeps the CLI's state in its own folder and never sees the developer's own settings."""

from __future__ import annotations

import secrets
import sys
from pathlib import Path

import pytest

from e2e.harness.cli import ClientMachine
from e2e.harness.credentials import stored_secrets

LOCATIONS = ("HOME", "BATON_DATA_DIR", "GIT_CONFIG_GLOBAL", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "XDG_STATE_HOME")


def test_every_location_the_cli_reads_is_inside_the_machine(tmp_path: Path) -> None:
    token = f"btn_dev_{secrets.token_hex(8)}"
    machine = ClientMachine(tmp_path / "ana-mbp", "http://127.0.0.1:9", device_token=token)
    environment = machine.environment()
    outside = [name for name in LOCATIONS if not Path(environment[name]).is_relative_to(machine.root)]
    assert (outside, environment["BATON_TOKEN"], "PYTHON_KEYRING_BACKEND" in environment) == ([], token, False)


def test_the_developers_own_baton_settings_never_reach_the_machine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BATON_URL", "https://baton.developer.example")
    monkeypatch.setenv("BATON_SESSION", "ses_of_the_developer")
    monkeypatch.setenv("PYFLY_DATA_RELATIONAL_URL", "postgresql+asyncpg://developer")
    environment = ClientMachine(tmp_path / "m", "http://127.0.0.1:9").environment()
    leaked = sorted(name for name in ("BATON_SESSION", "PYFLY_DATA_RELATIONAL_URL") if name in environment)
    assert (environment["BATON_URL"], leaked) == ("http://127.0.0.1:9", [])


def test_the_agent_host_running_the_suite_never_reaches_the_machine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The suite itself may run inside Claude Code or Codex; a person's machine must not look like an agent's shell,
    # or every person-only command refuses (baton_cli/context.py, AGENT_MARKERS).
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CODEX_THREAD_ID", "019b0000-0000-7000-8000-000000000000")
    environment = ClientMachine(tmp_path / "m", "http://127.0.0.1:9").environment()
    assert sorted(name for name in ("CLAUDECODE", "CODEX_THREAD_ID") if name in environment) == []


def test_two_machines_share_no_credentials(tmp_path: Path) -> None:
    store = "import keyring; keyring.set_password('firefly-baton', 'device', 'btn_dev_of_ana')"
    read = "import keyring; print(keyring.get_password('firefly-baton', 'device'))"
    ana = ClientMachine(tmp_path / "ana-mbp", "http://127.0.0.1:9", credentials="store")
    ben = ClientMachine(tmp_path / "ben-xps", "http://127.0.0.1:9", credentials="store")
    assert ana.run([sys.executable, "-c", store]).returncode == 0
    assert ana.run([sys.executable, "-c", read]).stdout_text.strip() == "btn_dev_of_ana"
    assert ben.run([sys.executable, "-c", read]).stdout_text.strip() == "None"
    assert (stored_secrets(ana.keyring_dir), stored_secrets(ben.keyring_dir)) == (["btn_dev_of_ana"], [])


def test_a_stored_secret_stays_out_of_the_cli_data_directory(tmp_path: Path) -> None:
    machine = ClientMachine(tmp_path / "m", "http://127.0.0.1:9", credentials="store")
    machine.run([sys.executable, "-c", "import keyring; keyring.set_password('firefly-baton', 'device', 'btn_dev_s')"])
    in_data = [path for path in machine.data_dir.rglob("*") if path.is_file() and b"btn_dev_s" in path.read_bytes()]
    assert (in_data, stored_secrets(machine.keyring_dir)) == ([], ["btn_dev_s"])
