"""A keyring backend in a test's temporary folder, so tests never touch the developer's credential store.

Select it with ``PYTHON_KEYRING_BACKEND=baton_cli_testing.directory_keyring.DirectoryKeyring`` and
``BATON_TEST_KEYRING_DIR=<folder>``; it persists between processes (hooks run one process per event).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError


class DirectoryKeyring(KeyringBackend):
    priority = 1  # pyright: ignore[reportAssignmentType]

    @staticmethod
    def _file() -> Path:
        return Path(os.environ["BATON_TEST_KEYRING_DIR"]) / "keyring.json"

    def _load(self) -> dict[str, str]:
        try:
            return json.loads(self._file().read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def _save(self, data: dict[str, str]) -> None:
        self._file().parent.mkdir(parents=True, exist_ok=True)
        self._file().write_text(json.dumps(data), encoding="utf-8")

    def get_password(self, service: str, username: str) -> str | None:
        return self._load().get(f"{service}\n{username}")

    def set_password(self, service: str, username: str, password: str) -> None:
        data = self._load()
        data[f"{service}\n{username}"] = password
        self._save(data)

    def delete_password(self, service: str, username: str) -> None:
        data = self._load()
        if data.pop(f"{service}\n{username}", None) is None:
            raise PasswordDeleteError(service)
        self._save(data)
