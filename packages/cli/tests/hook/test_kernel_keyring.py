"""The Linux kernel keyring store (D34, C-DX-06): the persistent keyring, permissions, expiry, the fallback."""

from __future__ import annotations

import errno
import os
import sys
import uuid

import pytest

from baton_cli.hook.kernel_keyring import (
    KEY_SPEC_PROCESS_KEYRING,
    KEY_SPEC_USER_KEYRING,
    PERMISSIONS,
    KernelKeyring,
    KeyctlError,
    SyscallKeyctl,
)


class FakeKeyctl:
    """The kernel's keyctl calls, in memory: keyrings hold descriptions mapped to key serials."""

    def __init__(self, *, persistent: bool = True) -> None:
        self.persistent = persistent
        self.keyrings: dict[int, dict[str, int]] = {}
        self.payloads: dict[int, bytes] = {}
        self.permissions: dict[int, int] = {}
        self.timeouts: dict[int, int] = {}
        self.linked: list[tuple[int, int]] = []
        self._next = 100

    def get_persistent(self, uid: int, destination: int) -> int:
        if not self.persistent:
            raise KeyctlError(errno.EOPNOTSUPP, "no persistent keyrings")
        self.linked.append((uid, destination))
        self.keyrings.setdefault(7, {})
        return 7

    def search(self, keyring: int, description: str) -> int | None:
        return self.keyrings.get(keyring, {}).get(description)

    def read(self, key: int) -> bytes:
        return self.payloads[key]

    def add(self, description: str, payload: bytes, keyring: int) -> int:
        ring = self.keyrings.setdefault(keyring, {})
        key = ring.get(description)
        if key is None:
            self._next += 1
            key = ring[description] = self._next
        self.payloads[key] = payload
        return key

    def setperm(self, key: int, permissions: int) -> None:
        self.permissions[key] = permissions

    def set_timeout(self, key: int, seconds: int) -> None:
        self.timeouts[key] = seconds

    def unlink(self, key: int, keyring: int) -> None:
        ring = self.keyrings[keyring]
        for description, serial in list(ring.items()):
            if serial == key:
                del ring[description]


def test_a_secret_lives_in_the_persistent_keyring_with_its_permissions_and_expiry() -> None:
    """AC-177 (in part: reboot): A headless Linux machine keeps its token in the kernel keyring."""
    api = FakeKeyctl()
    store = KernelKeyring(api)

    store.set("firefly-baton https://baton.acme.dev ses_1", "session", "btn_ses_secret", timeout=43_200)

    key = api.keyrings[7]["firefly-baton https://baton.acme.dev ses_1|session"]
    assert api.payloads[key] == b"btn_ses_secret"
    assert api.permissions[key] == PERMISSIONS == 0x3F030000
    assert api.timeouts[key] == 43_200
    assert api.linked[0] == (-1, KEY_SPEC_PROCESS_KEYRING)
    assert store.get("firefly-baton https://baton.acme.dev ses_1", "session") == "btn_ses_secret"


def test_a_kernel_without_persistent_keyrings_falls_back_to_the_user_keyring() -> None:
    api = FakeKeyctl(persistent=False)
    store = KernelKeyring(api)

    store.set("svc", "device", "btn_dev_secret", timeout=None)

    assert api.keyrings[KEY_SPEC_USER_KEYRING]["svc|device"]
    assert store.get("svc", "device") == "btn_dev_secret"
    assert store.persistent is False


def test_a_missing_secret_reads_as_none_and_deleting_it_twice_is_harmless() -> None:
    store = KernelKeyring(FakeKeyctl())
    store.set("svc", "device", "x", timeout=None)

    store.delete("svc", "device")
    store.delete("svc", "device")

    assert store.get("svc", "device") is None


@pytest.mark.skipif(sys.platform != "linux", reason="the kernel keyring exists on Linux only")
def test_the_real_kernel_keyring_stores_reads_and_removes_a_secret() -> None:
    service = f"firefly-baton-test-{uuid.uuid4()}"
    try:
        store = KernelKeyring(SyscallKeyctl())
    except KeyctlError as error:  # containers block keyctl with seccomp
        pytest.skip(f"keyctl is not allowed here: {os.strerror(error.errno or 0)}")

    store.set(service, "session", "btn_ses_linux", timeout=60)
    try:
        assert KernelKeyring(SyscallKeyctl()).get(service, "session") == "btn_ses_linux"
    finally:
        store.delete(service, "session")

    assert store.get(service, "session") is None
