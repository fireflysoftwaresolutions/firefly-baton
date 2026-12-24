"""The credential store the CLI writes tokens to, and the installation id (R14.5, R39.5, ADR 0022 points 6 and 7).

Never a plain file. The store per platform (Security engineer's decisions, threat model "Client credential
decisions", and D56):

| Platform | Device and admin tokens | Session tokens |
| --- | --- | --- |
| macOS | Keychain | Keychain |
| Windows | Credential Manager, persistence local machine (never the roaming enterprise default) | same |
| Linux with a Secret Service | Secret Service | persistent kernel keyring |
| Linux without one (SSH, servers, WSL) | persistent kernel keyring, cleared at reboot | persistent kernel keyring |
| CI and containers | ``BATON_TOKEN`` only; nothing is stored | — |

``PYTHON_KEYRING_BACKEND`` selects another keyring backend for everything (harnesses). The hook path reads these
entries back through :mod:`baton_cli.hook.secrets`.
"""

from __future__ import annotations

import contextlib
import os
import secrets as random
import sys
from collections.abc import Mapping
from typing import Any

from baton_cli.hook.files import data_dir, ensure_private_dir
from baton_cli.hook.kernel_keyring import KernelKeyring, KeyctlError
from baton_cli.hook.origin import environment_token
from baton_cli.hook.secrets import INSTALLATION, Item, read_secret

MAX_SECRET_LENGTH = 1280
"""Credential Manager keeps one secret per entry under this length (C-DX-05); baton tokens are about 60."""
_INSTALLATION_FILE = "installation-id"


class CredentialStoreError(Exception):
    """A token could not be stored or removed; the message says what to do."""


def windows_backend() -> Any:
    """keyring's Credential Manager backend with persistence set to the local machine (C-DX-05)."""
    from keyring.backends.Windows import WinVaultKeyring

    backend = WinVaultKeyring()
    backend.persist = "local machine"  # CRED_PERSIST_LOCAL_MACHINE (2): the default would roam
    return backend


class CredentialStore:
    """Store, read and remove tokens in the platform's store (module table)."""

    def __init__(self, environment: Mapping[str, str] | None = None) -> None:
        self._environment = dict(os.environ if environment is None else environment)

    @property
    def _from_environment(self) -> bool:
        return environment_token(self._environment) is not None

    def get(self, item: Item) -> str | None:
        return read_secret(item, self._environment)

    def set(self, item: Item, secret: str, *, expires_in: int | None) -> None:
        if self._from_environment:
            raise CredentialStoreError("tokens come from BATON_TOKEN here; nothing is stored")
        if len(secret) >= MAX_SECRET_LENGTH:
            raise CredentialStoreError(f"a secret must stay under {MAX_SECRET_LENGTH} characters")
        try:
            if self._use_kernel(item):
                KernelKeyring().set(item.service, item.username, secret, timeout=expires_in)
            else:
                self._keyring().set_password(item.service, item.username, secret)
        except (KeyctlError, OSError) as error:
            raise CredentialStoreError(f"the credential store refused the token: {error}") from error
        except Exception as error:  # keyring raises its own errors for locked or missing stores
            raise CredentialStoreError(
                f"the credential store refused the token ({type(error).__name__}); unlock it, or set BATON_TOKEN"
            ) from error

    def delete(self, item: Item) -> None:
        if self._from_environment:
            return
        try:
            if self._use_kernel(item):
                KernelKeyring().delete(item.service, item.username)
                return
            backend = self._keyring()
            if backend.get_password(item.service, item.username) is not None:
                backend.delete_password(item.service, item.username)
        except (KeyctlError, OSError) as error:
            raise CredentialStoreError(f"the credential store refused to remove the token: {error}") from error

    def description(self) -> str:
        """What ``baton doctor`` reports: where tokens live and what that means."""
        if self._from_environment:
            return "environment (BATON_TOKEN), nothing stored"
        if self._environment.get("PYTHON_KEYRING_BACKEND"):
            return f"keyring backend {self._environment['PYTHON_KEYRING_BACKEND']}"
        if sys.platform == "darwin":
            return "macOS Keychain"
        if sys.platform == "win32":
            return "Windows Credential Manager (local machine)"
        if self._secret_service_available():
            return "Secret Service (session tokens in the kernel keyring)"
        return "kernel keyring: tokens are cleared at reboot"

    def _use_kernel(self, item: Item) -> bool:
        if not sys.platform.startswith("linux") or self._environment.get("PYTHON_KEYRING_BACKEND"):
            return False
        return item.username == "session" or not self._secret_service_available()

    def _secret_service_available(self) -> bool:
        if not sys.platform.startswith("linux"):
            return False
        try:
            from keyring.backends.SecretService import Keyring as SecretService

            return SecretService.priority > 0
        except Exception:  # no D-Bus session, no Secret Service, or a locked collection
            return False

    def _keyring(self) -> Any:
        if self._environment.get("PYTHON_KEYRING_BACKEND"):
            import keyring

            return keyring.get_keyring()
        if sys.platform == "darwin":
            from keyring.backends.macOS import Keyring

            return Keyring()
        if sys.platform == "win32":
            return windows_backend()
        from keyring.backends.SecretService import Keyring as SecretService

        return SecretService()


def installation_id(environment: Mapping[str, str] | None = None) -> str:
    """The random 128-bit installation id, created on first use (C-DX-02).

    Kept in the state folder (user-only) and the credential store: it is an identifier, not a secret, so a reboot
    that clears the kernel keyring keeps it. Machine ids (``MachineGuid``, ``IOPlatformUUID``,
    ``/etc/machine-id``) are never read; the server stores only the id's SHA-256. With ``BATON_TOKEN`` (CI, containers,
    harnesses) the credential store is neither read nor written: the id is the state folder's alone, so a runner on a
    member's machine never takes that machine's own installation id.
    """
    variables = dict(os.environ if environment is None else environment)
    folder = ensure_private_dir(data_dir(variables))
    path = folder / _INSTALLATION_FILE
    try:
        value = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        value = ""
    store = None if environment_token(variables) else CredentialStore(variables)
    if not _valid(value):
        stored = store.get(INSTALLATION) if store is not None else None
        value = stored if stored and _valid(stored) else random.token_hex(16)
        path.write_text(value + "\n", encoding="utf-8")
        if os.name == "posix":
            os.chmod(path, 0o600)
    if store is not None and store.get(INSTALLATION) != value:
        with contextlib.suppress(CredentialStoreError):  # the state folder copy keeps the device record
            store.set(INSTALLATION, value, expires_in=None)
    return value


def forget_installation_id(environment: Mapping[str, str] | None = None) -> None:
    """Remove the installation id at the last logout: the next login registers a new device."""
    variables = dict(os.environ if environment is None else environment)
    path = data_dir(variables) / _INSTALLATION_FILE
    path.unlink(missing_ok=True)
    CredentialStore(variables).delete(INSTALLATION)


def _valid(value: str) -> bool:
    return len(value) == 32 and all(character in "0123456789abcdef" for character in value)
