"""One device's client side: a home, the CLI's data directory, a credential store and git configuration of its own.

Everything the real ``baton`` CLI reads from its machine is redirected into a temporary folder (DevEx engineer):
``BATON_DATA_DIR`` (session cache, outage buffer, logged-in origins, installation id), the home and configuration
folders of git, Claude Code and Codex, and the credential store (``credentials.DirectoryKeyring``). Nothing reaches
the developer's own home, Keychain or global git configuration, and two simulated devices never share state.

Two credential modes:

- ``token`` (default): the device token obtained through the API's device flow goes in ``BATON_TOKEN``, as on CI
  runners and in containers; the CLI then keeps no session tokens.
- ``store``: no ``BATON_TOKEN``; ``baton login`` and the hooks use the isolated credential store, for the scenarios
  about login, origins and stored credentials.
"""

from __future__ import annotations

import os
import sysconfig
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from e2e.harness import credentials, processes
from e2e.harness.errors import FeatureMissingError
from e2e.harness.paths import REPO_ROOT
from e2e.harness.server import base_environment

# What the CLI reads as "an agent host runs me" besides BATON_SESSION (baton_cli/context.py, AGENT_MARKERS). A
# simulated host sets its own (hosts.py); the shell that runs the suite must not lend its markers to every machine.
AGENT_HOST_MARKERS = ("CLAUDECODE", "CODEX_THREAD_ID")

CLI_SECONDS = 30.0
_NOT_BUILT = ("No module named 'baton_cli", "No such command", "invalid choice")


def scripts_directory() -> Path:
    """The workspace environment's scripts folder, where ``uv sync`` installed ``baton``."""
    return Path(sysconfig.get_path("scripts"))


@dataclass
class ClientMachine:
    """A simulated machine of one person: ``ana-mbp``, ``ben-xps``."""

    root: Path
    server_url: str
    device_token: str | None = None
    credentials: Literal["token", "store"] = "token"
    extra: dict[str, str] = field(default_factory=dict[str, str])

    def __post_init__(self) -> None:
        for folder in (self.home, self.data_dir, self.keyring_dir, self.home / ".claude", self.home / ".codex"):
            folder.mkdir(parents=True, exist_ok=True)
        self.git_config.touch()

    @property
    def home(self) -> Path:
        return self.root / "home"

    @property
    def data_dir(self) -> Path:
        return self.root / "baton-data"

    @property
    def keyring_dir(self) -> Path:
        return self.root / "credentials"

    @property
    def git_config(self) -> Path:
        return self.home / ".gitconfig"

    def environment(self, overrides: Mapping[str, str] | None = None) -> dict[str, str]:
        environment = base_environment()
        for marker in AGENT_HOST_MARKERS:  # the suite may run in an agent's shell; a person's machine is not one
            environment.pop(marker, None)
        environment["PATH"] = os.pathsep.join([str(scripts_directory()), environment.get("PATH", "")])
        home = str(self.home)
        environment.update(
            {
                "HOME": home,
                "USERPROFILE": home,
                "XDG_CONFIG_HOME": str(self.home / ".config"),
                "XDG_STATE_HOME": str(self.home / ".local" / "state"),
                "XDG_DATA_HOME": str(self.home / ".local" / "share"),
                "LOCALAPPDATA": str(self.home / "AppData" / "Local"),
                "APPDATA": str(self.home / "AppData" / "Roaming"),
                "GIT_CONFIG_GLOBAL": str(self.git_config),
                "GIT_CONFIG_NOSYSTEM": "1",
                "CLAUDE_CONFIG_DIR": str(self.home / ".claude"),
                "CODEX_HOME": str(self.home / ".codex"),
                "BATON_URL": self.server_url,
                "BATON_DATA_DIR": str(self.data_dir),
            }
        )
        if self.credentials == "token":
            if self.device_token is not None:  # before its device login the machine has none
                environment["BATON_TOKEN"] = self.device_token
        else:
            environment["PYTHON_KEYRING_BACKEND"] = credentials.BACKEND
            environment[credentials.DIRECTORY_VARIABLE] = str(self.keyring_dir)
            environment["PYTHONPATH"] = str(REPO_ROOT)  # so keyring can import the backend class
        environment.update(self.extra)
        environment.update(overrides or {})
        return environment

    def baton(
        self,
        *arguments: str,
        cwd: Path | None = None,
        stdin: bytes = b"",
        timeout: float = CLI_SECONDS,
        environment: Mapping[str, str] | None = None,
    ) -> processes.Completed:
        """Run the installed ``baton`` command as a person would on this machine."""
        return self.run(["baton", *arguments], cwd=cwd, stdin=stdin, timeout=timeout, environment=environment)

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        stdin: bytes = b"",
        timeout: float = CLI_SECONDS,
        environment: Mapping[str, str] | None = None,
    ) -> processes.Completed:
        env = self.environment(environment)
        executable = argv[0]
        if executable == "baton":
            executable = str(scripts_directory() / ("baton.exe" if processes.IS_WINDOWS else "baton"))
        completed = processes.run([executable, *argv[1:]], cwd=cwd or self.home, env=env, timeout=timeout, stdin=stdin)
        if argv[0] == "baton":
            output = completed.stdout_text + completed.stderr_text
            if any(marker in output for marker in _NOT_BUILT):
                raise FeatureMissingError(f"baton {' '.join(argv[1:3])} is not built yet")
        return completed
