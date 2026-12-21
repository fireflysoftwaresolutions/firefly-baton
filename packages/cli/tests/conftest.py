"""Fixtures shared by the CLI suites; the doubles live in ``baton_cli_testing`` beside this file.

Every test runs in a sandbox: its own home folder, data directory, global git configuration and a keyring backend
in its temporary folder, so no test touches the developer's Keychain, Credential Manager, data or git settings.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import keyring
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from baton_cli_testing.directory_keyring import DirectoryKeyring
from baton_cli_testing.fake_server import FakeServer

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

TEST_BACKEND = "baton_cli_testing.directory_keyring.DirectoryKeyring"


@pytest.fixture(autouse=True)
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text("[user]\n\temail = dev@example.invalid\n\tname = Dev\n", encoding="utf-8")
    variables = {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "BATON_DATA_DIR": str(tmp_path / "baton-data"),
        "PYTHON_KEYRING_BACKEND": TEST_BACKEND,
        "BATON_TEST_KEYRING_DIR": str(tmp_path / "keyring"),
        "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "CLAUDE_CONFIG_DIR": str(home / ".claude"),
        "CODEX_HOME": str(home / ".codex"),
        "PYTHONPATH": str(Path(__file__).resolve().parent),
    }
    for name in (
        "BATON_URL",
        "BATON_TOKEN",
        "BATON_DEBUG",
        "CLAUDECODE",
        "CLAUDE_CODE_ENTRYPOINT",
        "CODEX_THREAD_ID",
        "CODEX_SANDBOX",
        "XDG_STATE_HOME",
        "LOCALAPPDATA",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    keyring.set_keyring(DirectoryKeyring())
    return variables


@pytest.fixture
def server() -> Iterator[FakeServer]:
    fake = FakeServer()
    fake.start()
    yield fake
    fake.stop()


@pytest.fixture
def api() -> Iterator[ApiServer]:
    """The contract-checked server: every request and answer must match contracts/openapi.yaml."""
    pytest.importorskip("jsonschema", reason="the contract checks need jsonschema, which the client floor env lacks")
    from baton_cli_testing.contract import ApiServer

    fake = ApiServer()
    fake.start()
    yield fake
    fake.stop()
    assert fake.violations == [], "\n".join(fake.violations)
