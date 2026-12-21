"""Secrets in the Linux kernel keyring, for Linux without a Secret Service and for session tokens (D34, D56).

Never a token file (R14.5): on Linux the tokens live in the user's **persistent** keyring
(``keyctl_get_persistent``), so that hooks, the detached heartbeat and new SSH logins of the same user find them;
a kernel without persistent keyrings falls back to the user keyring. Each key is possessor all, user view and
read, and expires with its token (C-DX-06). A reboot clears the keyring, and the member signs in again;
``baton doctor`` says so.

The calls go straight to the ``add_key`` and ``keyctl`` system calls through ``ctypes``, so this needs neither
``libkeyutils`` nor a dependency, and loads fast enough for the hook path.
"""

from __future__ import annotations

import ctypes
import errno
import os
import platform
from typing import Protocol

KEY_SPEC_PROCESS_KEYRING = -2
KEY_SPEC_USER_KEYRING = -4
PERMISSIONS = 0x3F000000 | 0x00010000 | 0x00020000
"""Possessor all, user view and read."""

# Linux error numbers that the errno module defines on Linux only.
_ENOKEY = getattr(errno, "ENOKEY", 126)
_EKEYEXPIRED = getattr(errno, "EKEYEXPIRED", 127)
_EKEYREVOKED = getattr(errno, "EKEYREVOKED", 128)
_GONE = frozenset({_ENOKEY, _EKEYEXPIRED, _EKEYREVOKED})
_KEYCTL_UNLINK = 9
_KEYCTL_SEARCH = 10
_KEYCTL_READ = 11
_KEYCTL_SETPERM = 5
_KEYCTL_SET_TIMEOUT = 15
_KEYCTL_GET_PERSISTENT = 22
_SYSCALLS: dict[str, tuple[int, int]] = {
    "x86_64": (248, 250),
    "amd64": (248, 250),
    "aarch64": (217, 219),
    "arm64": (217, 219),
    "riscv64": (217, 219),
    "loongarch64": (217, 219),
    "i386": (286, 288),
    "i686": (286, 288),
    "armv7l": (309, 311),
    "armv6l": (309, 311),
    "ppc64le": (269, 271),
    "s390x": (278, 280),
}
"""``(add_key, keyctl)`` system call numbers per machine."""


class KeyctlError(OSError):
    """A keyctl call failed; ``errno`` says why (ENOSYS or EPERM in a container, EOPNOTSUPP, EKEYEXPIRED)."""


class Keyctl(Protocol):
    def get_persistent(self, uid: int, destination: int) -> int: ...
    def search(self, keyring: int, description: str) -> int | None: ...
    def read(self, key: int) -> bytes: ...
    def add(self, description: str, payload: bytes, keyring: int) -> int: ...
    def setperm(self, key: int, permissions: int) -> None: ...
    def set_timeout(self, key: int, seconds: int) -> None: ...
    def unlink(self, key: int, keyring: int) -> None: ...


class SyscallKeyctl:
    """The kernel's ``add_key`` and ``keyctl`` through ``libc.syscall``."""

    def __init__(self) -> None:
        numbers = _SYSCALLS.get(platform.machine().lower())
        if numbers is None:
            raise KeyctlError(errno.ENOSYS, f"no keyctl system call numbers for {platform.machine()}")
        self._add_key, self._keyctl = numbers
        self._libc = ctypes.CDLL(None, use_errno=True)
        self._libc.syscall.restype = ctypes.c_long

    def _call(self, *arguments: object) -> int:
        result = int(self._libc.syscall(*arguments))
        if result == -1:
            code = ctypes.get_errno()
            raise KeyctlError(code, os.strerror(code))
        return result

    def get_persistent(self, uid: int, destination: int) -> int:
        return self._call(
            ctypes.c_long(self._keyctl),
            ctypes.c_long(_KEYCTL_GET_PERSISTENT),
            ctypes.c_long(uid),
            ctypes.c_long(destination),
        )

    def search(self, keyring: int, description: str) -> int | None:
        try:
            return self._call(
                ctypes.c_long(self._keyctl),
                ctypes.c_long(_KEYCTL_SEARCH),
                ctypes.c_long(keyring),
                ctypes.c_char_p(b"user"),
                ctypes.c_char_p(description.encode()),
                ctypes.c_long(0),
            )
        except KeyctlError as error:
            if error.errno in _GONE:
                return None
            raise

    def read(self, key: int) -> bytes:
        size = 4096
        while True:
            buffer = ctypes.create_string_buffer(size)
            length = self._call(
                ctypes.c_long(self._keyctl),
                ctypes.c_long(_KEYCTL_READ),
                ctypes.c_long(key),
                buffer,
                ctypes.c_long(size),
            )
            if length <= size:
                return buffer.raw[:length]
            size = length

    def add(self, description: str, payload: bytes, keyring: int) -> int:
        return self._call(
            ctypes.c_long(self._add_key),
            ctypes.c_char_p(b"user"),
            ctypes.c_char_p(description.encode()),
            ctypes.c_char_p(payload),
            ctypes.c_size_t(len(payload)),
            ctypes.c_long(keyring),
        )

    def setperm(self, key: int, permissions: int) -> None:
        self._call(
            ctypes.c_long(self._keyctl), ctypes.c_long(_KEYCTL_SETPERM), ctypes.c_long(key), ctypes.c_ulong(permissions)
        )

    def set_timeout(self, key: int, seconds: int) -> None:
        self._call(
            ctypes.c_long(self._keyctl), ctypes.c_long(_KEYCTL_SET_TIMEOUT), ctypes.c_long(key), ctypes.c_ulong(seconds)
        )

    def unlink(self, key: int, keyring: int) -> None:
        self._call(
            ctypes.c_long(self._keyctl), ctypes.c_long(_KEYCTL_UNLINK), ctypes.c_long(key), ctypes.c_long(keyring)
        )


class KernelKeyring:
    """``get``, ``set`` and ``delete`` of one secret per ``(service, username)`` in the kernel keyring."""

    def __init__(self, api: Keyctl | None = None) -> None:
        self._api = api if api is not None else SyscallKeyctl()
        try:
            self._ring = self._api.get_persistent(-1, KEY_SPEC_PROCESS_KEYRING)
            self.persistent = True
        except KeyctlError as error:
            if error.errno not in (errno.EOPNOTSUPP, errno.ENOSYS, errno.EINVAL):
                raise
            self._ring = KEY_SPEC_USER_KEYRING
            self.persistent = False

    @staticmethod
    def _description(service: str, username: str) -> str:
        return f"{service}|{username}"

    def get(self, service: str, username: str) -> str | None:
        key = self._api.search(self._ring, self._description(service, username))
        if key is None:
            return None
        try:
            return self._api.read(key).decode("utf-8")
        except KeyctlError as error:
            if error.errno in _GONE:
                return None
            raise

    def set(self, service: str, username: str, secret: str, *, timeout: int | None) -> None:
        key = self._api.add(self._description(service, username), secret.encode("utf-8"), self._ring)
        self._api.setperm(key, PERMISSIONS)
        if timeout is not None and timeout > 0:
            self._api.set_timeout(key, timeout)

    def delete(self, service: str, username: str) -> None:
        key = self._api.search(self._ring, self._description(service, username))
        if key is not None:
            self._api.unlink(key, self._ring)
