"""Read tokens from the OS credential store on the hook path, fast (R14.5, R39.5, D56).

The CLI writes every token through ``keyring`` (:mod:`baton_cli.credentials`); importing ``keyring`` costs more
than the hook's 100 ms start budget allows, so the hook path reads the same entries directly:

- **macOS:** the Keychain generic password with the entry's service and account, through the Security framework.
- **Windows:** the Credential Manager generic credential whose target is the entry's service, through
  ``CredReadW``; every entry has its own service, so keyring's ``user@service`` fallback names never occur.
- **Linux:** the kernel keyring (session tokens always, D56; every token without a Secret Service, D34), then
  ``keyring`` (the Secret Service) for what the kernel keyring does not hold.
- **``PYTHON_KEYRING_BACKEND`` set:** ``keyring`` with that backend, for harnesses and other stores.

Each token has one entry per login origin (C-DX-03): a token is never looked up for another origin.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

SERVICE = "firefly-baton"


@dataclass(frozen=True, slots=True)
class Item:
    """One credential store entry: ``service`` is unique per entry, ``username`` names its kind."""

    service: str
    username: str


def device_item(origin: str) -> Item:
    return Item(f"{SERVICE} {origin} device", "device")


def admin_item(origin: str) -> Item:
    return Item(f"{SERVICE} {origin} admin", "admin")


def session_item(origin: str, session: str) -> Item:
    return Item(f"{SERVICE} {origin} session {session}", "session")


INSTALLATION = Item(f"{SERVICE} installation", "installation-id")


def read_secret(item: Item, environment: Mapping[str, str]) -> str | None:
    """The secret of ``item``, or None when the store holds none (or cannot be read)."""
    if environment.get("PYTHON_KEYRING_BACKEND"):
        return _keyring_get(item)
    try:
        if sys.platform == "darwin":
            return _macos_read(item)
        if sys.platform == "win32":
            return _windows_read(item)[0]
        if sys.platform.startswith("linux"):
            found = _linux_kernel_read(item)
            return found if found is not None else _keyring_get(item)
    except OSError:
        return None
    return _keyring_get(item)


def _keyring_get(item: Item) -> str | None:
    try:
        import keyring

        return keyring.get_password(item.service, item.username)
    except Exception:  # a locked or missing store reads as no token: the hook then follows the fail policy
        return None


def _linux_kernel_read(item: Item) -> str | None:
    from baton_cli.hook.kernel_keyring import KernelKeyring, KeyctlError

    try:
        return KernelKeyring().get(item.service, item.username)
    except KeyctlError:
        return None


def _macos_read(item: Item) -> str | None:
    import ctypes
    from ctypes import byref, c_char_p, c_int32, c_long, c_uint32, c_void_p

    security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
    core = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    core.CFStringCreateWithCString.restype = c_void_p
    core.CFStringCreateWithCString.argtypes = [c_void_p, c_char_p, c_uint32]
    core.CFDictionaryCreate.restype = c_void_p
    core.CFDictionaryCreate.argtypes = [c_void_p, c_void_p, c_void_p, c_long, c_void_p, c_void_p]
    core.CFDataGetBytePtr.restype = c_void_p
    core.CFDataGetBytePtr.argtypes = [c_void_p]
    core.CFDataGetLength.restype = c_long
    core.CFDataGetLength.argtypes = [c_void_p]
    core.CFRelease.argtypes = [c_void_p]
    security.SecItemCopyMatching.restype = c_int32
    security.SecItemCopyMatching.argtypes = [c_void_p, c_void_p]

    def constant(library: ctypes.CDLL, name: str) -> int | None:
        return c_void_p.in_dll(library, name).value

    utf8 = 0x08000100
    service = core.CFStringCreateWithCString(None, item.service.encode(), utf8)
    account = core.CFStringCreateWithCString(None, item.username.encode(), utf8)
    keys = (c_void_p * 5)(
        constant(security, "kSecClass"),
        constant(security, "kSecAttrService"),
        constant(security, "kSecAttrAccount"),
        constant(security, "kSecMatchLimit"),
        constant(security, "kSecReturnData"),
    )
    values = (c_void_p * 5)(
        constant(security, "kSecClassGenericPassword"),
        service,
        account,
        constant(security, "kSecMatchLimitOne"),
        constant(core, "kCFBooleanTrue"),
    )
    query = core.CFDictionaryCreate(
        None,
        keys,
        values,
        5,
        ctypes.addressof(c_void_p.in_dll(core, "kCFTypeDictionaryKeyCallBacks")),
        ctypes.addressof(c_void_p.in_dll(core, "kCFTypeDictionaryValueCallBacks")),
    )
    data = c_void_p()
    try:
        status = security.SecItemCopyMatching(query, byref(data))
        if status != 0 or not data.value:  # -25300: not found; a locked keychain reads as no token
            return None
        return ctypes.string_at(core.CFDataGetBytePtr(data), core.CFDataGetLength(data)).decode("utf-8")
    finally:
        for reference in (data.value, query, service, account):
            if reference:
                core.CFRelease(reference)


def _windows_read(item: Item) -> tuple[str | None, int | None]:
    """The secret and its persistence (``CRED_PERSIST_*``) of the generic credential ``item.service``."""
    if sys.platform != "win32":
        return None, None
    import ctypes
    from ctypes import POINTER, Structure, byref, wintypes

    class FileTime(Structure):
        _fields_ = (("low", wintypes.DWORD), ("high", wintypes.DWORD))

    class Credential(Structure):
        _fields_ = (
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", FileTime),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", POINTER(ctypes.c_ubyte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        )

    advapi32: Any = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
    read: Any = advapi32.CredReadW
    read.restype = wintypes.BOOL
    read.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, POINTER(POINTER(Credential))]
    pointer = POINTER(Credential)()
    if not read(item.service, 1, 0, byref(pointer)):  # 1: CRED_TYPE_GENERIC; error 1168 is "not found"
        return None, None
    try:
        credential = pointer.contents
        if credential.UserName != item.username:
            return None, None
        blob = ctypes.string_at(credential.CredentialBlob, credential.CredentialBlobSize)
        return blob.decode("utf-16-le"), int(credential.Persist)
    finally:
        advapi32.CredFree(pointer)


def windows_persistence(item: Item) -> int | None:
    """The ``Persist`` value of a Credential Manager entry (2 is ``CRED_PERSIST_LOCAL_MACHINE``), for doctor."""
    return _windows_read(item)[1]
