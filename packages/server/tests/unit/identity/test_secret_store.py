"""The secret store of provider client secrets (ADR 0049 decision 8, D292): AES-256-GCM under the key ring, a fresh
nonce per seal, and associated data binding the ciphertext to its organization, provider and field."""

from __future__ import annotations

import base64
import dataclasses
import datetime as dt
import uuid

import pytest
from pyfly.core import Config

from baton_server.configuration import BatonProperties
from baton_server.identity.adapters.secrets.store import (
    ConfiguredSecretStore,
    NoKeyRing,
    SecretField,
    SecretStore,
    SecretUnreadable,
    associated_data,
)
from packages.server.tests.unit.shared.clock import START

ORG, OTHER_ORG = uuid.UUID(int=1), uuid.UUID(int=2)
PROVIDER, OTHER_PROVIDER = uuid.UUID(int=10), uuid.UUID(int=11)
K1, K2 = bytes(range(32)), bytes(range(32, 64))
SECRET = "client-secret-value-9f3a"  # noqa: S105 - a test value


def store(active: str = "k1") -> SecretStore:
    return SecretStore({"k1": K1, "k2": K2}, active)


def sealed(item: SecretStore | None = None, field: SecretField = SecretField.CLIENT_SECRET):
    return (item or store()).seal(
        SECRET, org_id=ORG, provider_id=PROVIDER, field=field, ends_on=dt.date(2027, 6, 30), now=START
    )


def test_a_sealed_secret_opens_in_its_own_row_and_field_and_keeps_only_its_last_four_characters() -> None:
    secret = sealed()
    assert store().open(secret, org_id=ORG, provider_id=PROVIDER) == SECRET
    assert (secret.key_id, secret.last4, secret.ends_on, secret.set_at) == ("k1", "9f3a", dt.date(2027, 6, 30), START)
    assert SECRET.encode() not in secret.ciphertext
    assert SECRET not in repr(secret)
    assert len(secret.nonce) == 12


@pytest.mark.parametrize(
    ("org", "provider", "field"),
    [
        (OTHER_ORG, PROVIDER, SecretField.CLIENT_SECRET),
        (ORG, OTHER_PROVIDER, SecretField.CLIENT_SECRET),
        (ORG, PROVIDER, SecretField.STAGED_CLIENT_SECRET),
    ],
)
def test_a_ciphertext_moved_to_another_row_or_field_does_not_open(
    org: uuid.UUID, provider: uuid.UUID, field: SecretField
) -> None:
    with pytest.raises(SecretUnreadable):
        store().open(dataclasses.replace(sealed(), field=field), org_id=org, provider_id=provider)


def test_a_changed_ciphertext_nonce_or_unknown_key_does_not_open() -> None:
    secret = sealed()
    flipped = bytes([secret.ciphertext[0] ^ 1]) + secret.ciphertext[1:]
    for broken in (
        dataclasses.replace(secret, ciphertext=flipped),
        dataclasses.replace(secret, nonce=bytes(12)),
        dataclasses.replace(secret, nonce=b"short"),
        dataclasses.replace(secret, key_id="k9"),
        dataclasses.replace(secret, key_id="k2"),
    ):
        with pytest.raises(SecretUnreadable):
            store().open(broken, org_id=ORG, provider_id=PROVIDER)


def test_every_seal_draws_a_new_nonce() -> None:
    first, second = sealed(), sealed()
    assert first.nonce != second.nonce
    assert first.ciphertext != second.ciphertext


def test_the_associated_data_names_the_version_the_row_and_the_field() -> None:
    data = associated_data(ORG, PROVIDER, SecretField.CLIENT_SECRET)
    assert data == b"baton-secret-v1\x00" + ORG.bytes + PROVIDER.bytes + b"client_secret"


def test_a_staged_secret_is_sealed_again_under_the_live_field_and_the_active_key() -> None:
    staged = sealed(store("k2"), SecretField.STAGED_CLIENT_SECRET)
    item = store("k1")
    assert item.needs_rotation(staged)
    live = item.reseal(staged, org_id=ORG, provider_id=PROVIDER, to_field=SecretField.CLIENT_SECRET)
    assert (live.key_id, live.ends_on, live.set_at, live.field) == ("k1", staged.ends_on, staged.set_at, live.field)
    assert live.field is SecretField.CLIENT_SECRET
    assert item.open(live, org_id=ORG, provider_id=PROVIDER) == SECRET
    with pytest.raises(SecretUnreadable):
        item.open(dataclasses.replace(live, field=SecretField.STAGED_CLIENT_SECRET), org_id=ORG, provider_id=PROVIDER)


def test_a_rotation_keeps_the_field_the_secret_was_sealed_under() -> None:
    staged = sealed(store("k2"), SecretField.STAGED_CLIENT_SECRET)
    rotated = store("k1").reseal(staged, org_id=ORG, provider_id=PROVIDER)
    assert (rotated.key_id, rotated.field) == ("k1", SecretField.STAGED_CLIENT_SECRET)
    assert store().open(rotated, org_id=ORG, provider_id=PROVIDER) == SECRET


def test_without_a_key_ring_nothing_is_sealed() -> None:
    with pytest.raises(NoKeyRing):
        sealed(SecretStore({}, None))


@pytest.mark.parametrize("secret", ["short", "x" * 513])
def test_a_secret_is_eight_to_512_characters(secret: str) -> None:
    with pytest.raises(ValueError, match="8 to 512"):
        store().seal(secret, org_id=ORG, provider_id=PROVIDER, field=SecretField.CLIENT_SECRET, ends_on=None, now=START)


def test_a_ring_with_a_short_key_or_a_missing_active_key_is_refused() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        SecretStore({"k1": b"x" * 16}, "k1")
    with pytest.raises(ValueError, match="not in the ring"):
        SecretStore({"k1": K1}, "k2")


def test_the_configured_store_reads_the_ring_and_never_shows_a_key() -> None:
    key = base64.urlsafe_b64encode(K1).rstrip(b"=").decode()
    properties = Config(
        {
            "baton": {
                "profile": "test",
                "public-url": "http://127.0.0.1:8080",
                "secrets": {"keys": f"k1={key}", "active-key": "k1"},
            }
        }
    ).bind(BatonProperties)
    item = ConfiguredSecretStore(properties)
    secret = sealed(item)
    assert store().open(secret, org_id=ORG, provider_id=PROVIDER) == SECRET
    assert key not in repr(item)
    assert key not in repr(properties)
