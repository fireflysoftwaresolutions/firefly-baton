"""The secret store of organization providers' client secrets (ADR 0049 decision 8, D292, TM-32).

AES-256-GCM (``cryptography``'s ``AESGCM``) under a key ring held only in the server's environment
(``baton.secrets.keys``: key id to 32 random bytes; ``baton.secrets.active-key``), never in the database:

- each seal draws a fresh 96-bit random nonce, so one key never reuses a nonce for practical numbers of secrets;
- the associated data binds the ciphertext to its row and field: ``baton-secret-v1``, a 0x00 byte, the organization
  id, the provider id (16 bytes each) and the field name, so a ciphertext copied to another organization, provider or
  field (the staged secret's ``staged_client_secret`` and the live ``client_secret``) fails to open;
- the row keeps the ciphertext, the nonce and the key id; ``reseal`` opens a secret and seals it again under the
  active key (after a rotation) or under another field (staged settings applied by a passing test).

A secret that fails to open raises ``SecretUnreadable`` without saying why; the plaintext is never logged, journaled
or answered, only its last 4 characters.
"""

from __future__ import annotations

import datetime as dt
import os
import uuid
from collections.abc import Callable, Mapping

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pyfly.container import component

from baton_server.configuration import BatonProperties
from baton_server.identity.application.outbound import SecretSealer
from baton_server.identity.domain.sign_in_policy import NoKeyRing, SealedSecret, SecretField, SecretUnreadable

CONTEXT = b"baton-secret-v1"
NONCE_BYTES = 12
KEY_BYTES = 32
MIN_SECRET = 8
MAX_SECRET = 512


__all__ = ["NoKeyRing", "SecretField", "SecretStore", "SecretUnreadable", "associated_data"]


def associated_data(org_id: uuid.UUID, provider_id: uuid.UUID, field: SecretField) -> bytes:
    return CONTEXT + b"\x00" + org_id.bytes + provider_id.bytes + field.value.encode("ascii")


class SecretStore:
    def __init__(
        self,
        keys: Mapping[str, bytes],
        active_key: str | None,
        *,
        nonce: Callable[[], bytes] = lambda: os.urandom(NONCE_BYTES),
    ) -> None:
        if any(len(key) != KEY_BYTES for key in keys.values()):
            raise ValueError("every key of the ring is 32 bytes")
        if active_key is not None and active_key not in keys:
            raise ValueError("the active key is not in the ring")
        self._keys = {kid: AESGCM(key) for kid, key in keys.items()}
        self._active = active_key
        self._nonce = nonce

    def __repr__(self) -> str:
        return f"SecretStore(active_key={self._active!r}, keys={sorted(self._keys)!r})"

    @property
    def active_key(self) -> str | None:
        return self._active

    def seal(
        self,
        plaintext: str,
        *,
        org_id: uuid.UUID,
        provider_id: uuid.UUID,
        field: SecretField,
        ends_on: dt.date | None,
        now: dt.datetime,
    ) -> SealedSecret:
        if self._active is None:
            raise NoKeyRing("No key ring is configured: set baton.secrets.keys and baton.secrets.active-key.")
        if not MIN_SECRET <= len(plaintext) <= MAX_SECRET:
            raise ValueError("a client secret is 8 to 512 characters")
        nonce = self._nonce()
        if len(nonce) != NONCE_BYTES:
            raise ValueError("a nonce is 12 bytes")
        ciphertext = self._keys[self._active].encrypt(
            nonce, plaintext.encode("utf-8"), associated_data(org_id, provider_id, field)
        )
        return SealedSecret(
            ciphertext=ciphertext,
            nonce=nonce,
            key_id=self._active,
            last4=plaintext[-4:],
            ends_on=ends_on,
            set_at=now,
            field=field,
        )

    def open(self, sealed: SealedSecret, *, org_id: uuid.UUID, provider_id: uuid.UUID) -> str:
        """The plaintext, opened under the field the secret was sealed for (``sealed.field``)."""
        key = self._keys.get(sealed.key_id)
        if key is None or len(sealed.nonce) != NONCE_BYTES:
            raise SecretUnreadable("The secret cannot be opened.")
        try:
            plaintext = key.decrypt(sealed.nonce, sealed.ciphertext, associated_data(org_id, provider_id, sealed.field))
        except InvalidTag:
            raise SecretUnreadable("The secret cannot be opened.") from None
        return plaintext.decode("utf-8")

    def reseal(
        self,
        sealed: SealedSecret,
        *,
        org_id: uuid.UUID,
        provider_id: uuid.UUID,
        to_field: SecretField | None = None,
    ) -> SealedSecret:
        """The same secret under the active key and ``to_field`` (its own field when None); the end date and the time
        it was set stay the admin's."""
        plaintext = self.open(sealed, org_id=org_id, provider_id=provider_id)
        return self.seal(
            plaintext,
            org_id=org_id,
            provider_id=provider_id,
            field=to_field or sealed.field,
            ends_on=sealed.ends_on,
            now=sealed.set_at,
        )

    def needs_rotation(self, sealed: SealedSecret) -> bool:
        return self._active is not None and sealed.key_id != self._active


@component
class ConfiguredSecretStore(SecretStore, SecretSealer):
    """The store of ``baton.secrets``; without a key ring (dev and test only, the prod profile refuses to start) a
    seal raises ``NoKeyRing`` and nothing opens."""

    def __init__(self, properties: BatonProperties) -> None:
        super().__init__(properties.secrets.key_ring(), properties.secrets.active_key)
