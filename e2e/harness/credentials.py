"""A keyring backend that keeps each simulated machine's secrets in its own temporary folder.

The CLI stores device and session tokens in the OS credential store through ``keyring`` (ADR 0022, decision 6). A
test must never write to the developer's Keychain or Credential Manager, and two simulated devices on one machine
must not share secrets. The CLI honors ``PYTHON_KEYRING_BACKEND`` on every path, the hook path included (DevEx
engineer), so the harness points it at this class and ``BATON_E2E_KEYRING_DIR`` at the device's folder.

The folder lives outside the CLI's data directory, so the abuse case that searches the data directory for tokens
(AB-40) still searches only what the CLI wrote itself.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

DIRECTORY_VARIABLE = "BATON_E2E_KEYRING_DIR"
BACKEND = "e2e.harness.credentials.DirectoryKeyring"


class DirectoryKeyring(KeyringBackend):
    """One JSON file of ``{username: secret}`` per service, replaced atomically on every write."""

    priority = 1  # pyright: ignore[reportAssignmentType]

    def _folder(self) -> Path:
        folder = os.environ.get(DIRECTORY_VARIABLE)
        if not folder:
            raise RuntimeError(f"{DIRECTORY_VARIABLE} must name the simulated machine's credential folder")
        path = Path(folder)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _file(self, service: str) -> Path:
        return self._folder() / (service.encode("utf-8").hex() + ".json")

    def _read(self, service: str) -> dict[str, str]:
        try:
            content: dict[str, str] = json.loads(self._file(service).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        return content

    def _write(self, service: str, entries: dict[str, str]) -> None:
        target = self._file(service)
        handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=".write-")
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(entries, stream)
        Path(temporary).replace(target)

    def get_password(self, service: str, username: str) -> str | None:
        return self._read(service).get(username)

    def set_password(self, service: str, username: str, password: str) -> None:
        entries = self._read(service)
        entries[username] = password
        self._write(service, entries)

    def delete_password(self, service: str, username: str) -> None:
        entries = self._read(service)
        if username not in entries:
            raise PasswordDeleteError(f"no secret for {username} in {service}")
        del entries[username]
        self._write(service, entries)


def stored_secrets(folder: Path) -> list[str]:
    """Every secret a machine's credential folder holds (to check that a token went to the store, not to a file)."""
    secrets: list[str] = []
    for file in sorted(folder.glob("*.json")):
        secrets.extend(json.loads(file.read_text(encoding="utf-8")).values())
    return secrets
