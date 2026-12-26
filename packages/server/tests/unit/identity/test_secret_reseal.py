"""The job that seals stored client secrets again under the active key after a key rotation (ADR 0049 decision 8).

- the live secret and a staged secret of its own are sealed again under the active key and still open to the same
  value; staged settings that keep the live secret follow it; the version and what an admin sees stay;
- each provider sealed again is journaled once, with the fields and the key id, never the secret or its last 4;
- a staged secret under the old key is sealed again even when the live one is already under the active key;
- the row the lock answers is the one sealed again and saved against its own version, so an admin's change made
  between the job's read and its lock is kept;
- a second run seals nothing (idempotent), and a run writes at most ``per_run`` providers;
- a secret that does not open is left as stored, logged without its value, and the run goes on;
- without a key ring, or with every secret under the active key, nothing is read or written.

The secret store is the real one (AES-256-GCM); the repository and the journal are in memory.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
import structlog

from baton_server.identity.adapters.secrets.store import SecretStore
from baton_server.identity.application.ports import StoredProvider
from baton_server.identity.application.sign_in_jobs import SecretReseal
from baton_server.identity.domain.providers import ProviderSettings
from baton_server.identity.domain.sign_in_policy import (
    Connection,
    IdentityProvider,
    ProviderStatus,
    SealedSecret,
    SecretField,
    SecretUnreadable,
)
from baton_server.journal.application.api import Journal
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import FixedClock

OLD, NEW = "k2026", "k2027"
KEYS = {OLD: bytes(range(32)), NEW: bytes(range(32, 64))}
SET_AT = dt.datetime(2026, 11, 2, 9, 30, tzinfo=dt.UTC)
ENDS_ON = dt.date(2027, 6, 30)
LIVE_SECRET = "acme-live-client-secret-4f1a"  # noqa: S105 - a test value
STAGED_SECRET = "acme-staged-client-secret-8b2c"  # noqa: S105 - a test value
ADMIN_SECRET = "acme-admin-client-secret-71d9"  # noqa: S105 - a test value
ADMIN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000adad")


def org(n: int) -> uuid.UUID:
    return uuid.UUID(f"0193e2a4-5b1c-7d2e-8f00-0000000000{n:02x}")


def provider_of(n: int) -> uuid.UUID:
    return uuid.UUID(f"0193e2a4-5b1c-7d2e-8f00-00000000d0{n:02x}")


def settings(client_id: str = "baton") -> ProviderSettings:
    return ProviderSettings.entra(tenant_id="0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f", client_id=client_id)


def sealed(store: SecretStore, n: int, value: str, field: SecretField) -> SealedSecret:
    return store.seal(value, org_id=org(n), provider_id=provider_of(n), field=field, ends_on=ENDS_ON, now=SET_AT)


def provider(n: int, store: SecretStore, *, staged: str | None = None) -> IdentityProvider:
    """An organization's provider, on, with its live secret sealed by ``store``; ``staged`` "own" adds staged
    settings with a secret of their own, "keep" staged settings that keep the live secret."""
    live = Connection(settings(), sealed(store, n, LIVE_SECRET, SecretField.CLIENT_SECRET))
    item = IdentityProvider(
        org_id=org(n), id=provider_of(n), name="Acme Entra ID", status=ProviderStatus.ON, live=live, version=7
    )
    if staged == "own":
        item.staged = Connection(settings("baton-2"), sealed(store, n, STAGED_SECRET, SecretField.STAGED_CLIENT_SECRET))
    elif staged == "keep":
        item.staged = Connection(settings("baton-2"), live.secret)
    if staged is not None:
        item.staged_at, item.staged_version = SET_AT, 7
    return item


class Providers:
    """``IdentityProviderRepository`` in memory: what ``current``, ``lock`` and ``save`` do, with the version guard.
    ``saved_before_lock`` is a row an admin saves between the job's read and its lock."""

    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, IdentityProvider] = {}
        self.saved: list[tuple[uuid.UUID, int]] = []
        self.locked: list[uuid.UUID] = []
        self.saved_before_lock: IdentityProvider | None = None

    def put(self, item: IdentityProvider) -> None:
        self.rows[item.org_id] = item

    def _stored(self, item: IdentityProvider) -> StoredProvider:
        return StoredProvider(dataclasses.replace(item), ADMIN, SET_AT, 1)

    async def current(self, org_id: uuid.UUID) -> StoredProvider | None:
        item = self.rows.get(org_id)
        return self._stored(item) if item is not None and item.status is not ProviderStatus.REMOVED else None

    async def lock(self, org_id: uuid.UUID, provider_id: uuid.UUID) -> StoredProvider | None:
        self.locked.append(org_id)
        if self.saved_before_lock is not None:
            self.put(self.saved_before_lock)
        item = self.rows.get(org_id)
        return self._stored(item) if item is not None and item.id == provider_id else None

    async def save(self, item: IdentityProvider, based_on: int) -> None:
        if self.rows[item.org_id].version != based_on:
            raise AssertionError("the version moved")
        self.saved.append((item.org_id, based_on))
        self.rows[item.org_id] = dataclasses.replace(item)


class Job:
    def __init__(self, active: str | None = NEW) -> None:
        self.old = SecretStore({OLD: KEYS[OLD]}, OLD)
        self.store = SecretStore(KEYS if active is not None else {}, active)
        self.providers = Providers()
        self.journal_store = MemoryJournal()
        clock = FixedClock(dt.datetime(2027, 1, 4, 10, 50, tzinfo=dt.UTC))
        journal = Journal(
            self.journal_store,
            clock,
            reader=self.journal_store,
            texts=self.journal_store,
            text_writer=self.journal_store,
        )
        self.reseal = SecretReseal(None, self.providers, self.store, journal)  # type: ignore[arg-type]

    async def sweep(self, *orgs: uuid.UUID) -> int:
        direct: Callable[[uuid.UUID], Awaitable[int]] = self.reseal.once
        return await self.reseal.sweep(list(orgs), direct)

    def journaled(self) -> list[tuple[str, str, dict[str, Any]]]:
        return [
            (entry.type, str(entry.subject_id), dict(entry.payload))
            for entries in self.journal_store.entries_by_chain.values()
            for entry in entries
        ]

    def opens(self, n: int, secret: SealedSecret) -> str:
        return self.store.open(secret, org_id=org(n), provider_id=provider_of(n))


async def test_the_live_secret_is_sealed_again_under_the_active_key_and_opens_to_the_same_value() -> None:
    job = Job()
    job.providers.put(provider(1, job.old))

    written = await job.sweep(org(1))

    stored = job.providers.rows[org(1)]
    assert stored.live is not None
    secret = stored.live.secret
    assert (written, secret.key_id, secret.field) == (1, NEW, SecretField.CLIENT_SECRET)
    assert job.opens(1, secret) == LIVE_SECRET
    with pytest.raises(SecretUnreadable):
        job.old.open(secret, org_id=org(1), provider_id=provider_of(1))
    assert (secret.last4, secret.ends_on, secret.set_at) == ("4f1a", ENDS_ON, SET_AT)
    assert (stored.version, job.providers.saved) == (7, [(org(1), 7)])


async def test_a_staged_secret_of_its_own_is_sealed_again_under_its_own_field() -> None:
    job = Job()
    job.providers.put(provider(1, job.old, staged="own"))

    await job.sweep(org(1))

    stored = job.providers.rows[org(1)]
    assert stored.live is not None
    assert stored.staged is not None
    assert (stored.staged.secret.key_id, stored.staged.secret.field) == (NEW, SecretField.STAGED_CLIENT_SECRET)
    assert job.opens(1, stored.staged.secret) == STAGED_SECRET
    assert job.opens(1, stored.live.secret) == LIVE_SECRET
    assert (stored.staged.settings.client_id, stored.staged_version) == ("baton-2", 7)


async def test_a_stale_staged_secret_is_sealed_again_when_the_live_one_is_under_the_active_key() -> None:
    """An admin entered a new live secret after the rotation; the staged secret of its own still names the old key."""
    job = Job()
    item = provider(1, job.old, staged="own")
    item.live = Connection(settings(), sealed(job.store, 1, LIVE_SECRET, SecretField.CLIENT_SECRET))
    job.providers.put(item)
    live_before = item.live.secret

    written = await job.sweep(org(1))

    stored = job.providers.rows[org(1)]
    assert stored.live is not None
    assert stored.staged is not None
    assert (written, stored.staged.secret.key_id, stored.live.secret) == (1, NEW, live_before)
    assert job.opens(1, stored.staged.secret) == STAGED_SECRET
    assert [payload["fields"] for _, _, payload in job.journaled()] == [["staged_client_secret"]]


async def test_staged_settings_that_keep_the_live_secret_take_its_new_ciphertext() -> None:
    job = Job()
    job.providers.put(provider(1, job.old, staged="keep"))

    await job.sweep(org(1))

    stored = job.providers.rows[org(1)]
    assert stored.live is not None
    assert stored.staged is not None
    live, staged = stored.live.secret, stored.staged.secret
    assert (staged.ciphertext, staged.nonce, staged.key_id) == (live.ciphertext, live.nonce, NEW)
    assert staged.field is SecretField.CLIENT_SECRET
    assert job.opens(1, staged) == LIVE_SECRET


async def test_a_secret_already_under_the_active_key_is_left_alone() -> None:
    """An admin staged a new secret after the rotation: only the live secret, still under the old key, is sealed."""
    job = Job()
    item = provider(1, job.old)
    item.staged = Connection(settings("baton-2"), sealed(job.store, 1, STAGED_SECRET, SecretField.STAGED_CLIENT_SECRET))
    item.staged_at, item.staged_version = SET_AT, 7
    job.providers.put(item)
    staged_before = item.staged.secret

    await job.sweep(org(1))

    stored = job.providers.rows[org(1)]
    assert stored.staged is not None
    assert stored.staged.secret == staged_before
    assert [payload["fields"] for _, _, payload in job.journaled()] == [["client_secret"]]


async def test_each_provider_sealed_again_is_journaled_once_without_the_secret() -> None:
    job = Job()
    job.providers.put(provider(1, job.old, staged="own"))
    job.providers.put(provider(2, job.old))

    await job.sweep(org(1), org(2))

    assert job.journaled() == [
        (
            "identity_provider.secret_resealed",
            str(provider_of(1)),
            {"fields": ["client_secret", "staged_client_secret"], "key_id": NEW},
        ),
        ("identity_provider.secret_resealed", str(provider_of(2)), {"fields": ["client_secret"], "key_id": NEW}),
    ]
    text = repr(job.journaled())
    assert LIVE_SECRET not in text
    assert STAGED_SECRET not in text
    assert "4f1a" not in text


async def test_the_row_an_admin_changed_before_the_lock_is_the_one_sealed_again_and_saved() -> None:
    """The job read version 7, with both secrets under the old key; before its lock an admin entered a new live
    secret under the active key (version 8). The job seals the staged secret of the admin's row, saves against 8 and
    keeps the admin's live secret: it never writes back the row it read first."""
    job = Job()
    read_first = provider(1, job.old, staged="own")
    changed = dataclasses.replace(read_first, version=8)
    changed.live = Connection(settings(), sealed(job.store, 1, ADMIN_SECRET, SecretField.CLIENT_SECRET))
    admin_secret = changed.live.secret
    job.providers.put(read_first)
    job.providers.saved_before_lock = changed

    written = await job.sweep(org(1))

    stored = job.providers.rows[org(1)]
    assert stored.live is not None
    assert stored.staged is not None
    assert (written, job.providers.saved, stored.version) == (1, [(org(1), 8)], 8)
    assert stored.live.secret == admin_secret
    assert job.opens(1, stored.live.secret) == ADMIN_SECRET
    assert (stored.staged.secret.key_id, job.opens(1, stored.staged.secret)) == (NEW, STAGED_SECRET)
    assert job.journaled() == [
        (
            "identity_provider.secret_resealed",
            str(provider_of(1)),
            {"fields": ["staged_client_secret"], "key_id": NEW},
        )
    ]


async def test_a_second_run_seals_nothing_and_locks_nothing() -> None:
    job = Job()
    job.providers.put(provider(1, job.old, staged="own"))
    await job.sweep(org(1))
    job.providers.locked.clear()

    again = await job.sweep(org(1))

    assert (again, job.providers.locked, len(job.providers.saved), len(job.journaled())) == (0, [], 1, 1)


async def test_a_run_writes_at_most_per_run_providers_and_the_next_run_goes_on() -> None:
    job = Job()
    job.reseal.per_run = 2
    for n in (1, 2, 3):
        job.providers.put(provider(n, job.old))

    first = await job.sweep(org(1), org(2), org(3))
    second = await job.sweep(org(1), org(2), org(3))

    assert (first, second) == (2, 1)
    keys = [job.providers.rows[org(n)].live.secret.key_id for n in (1, 2, 3)]  # type: ignore[union-attr]
    assert keys == [NEW, NEW, NEW]


async def test_a_secret_that_does_not_open_is_left_as_stored_and_the_run_goes_on() -> None:
    job = Job()
    lost = SecretStore({"k2025": bytes(range(64, 96))}, "k2025")
    job.providers.put(provider(1, lost))
    job.providers.put(provider(2, job.old))
    before = job.providers.rows[org(1)].live.secret  # type: ignore[union-attr]

    with structlog.testing.capture_logs() as logs:
        written = await job.sweep(org(1), org(2))

    assert written == 1
    assert job.providers.rows[org(1)].live.secret == before  # type: ignore[union-attr]
    assert job.providers.rows[org(2)].live.secret.key_id == NEW  # type: ignore[union-attr]
    assert [provider_id for _, provider_id, _ in job.journaled()] == [str(provider_of(2))]
    assert logs == [
        {
            "event": "stored client secret does not open; an admin enters it again",
            "log_level": "warning",
            "org_id": str(org(1)),
            "provider_id": str(provider_of(1)),
            "field": "client_secret",
            "key_id": "k2025",
        }
    ]


class UniqueViolationError(Exception):
    """A database refusal, as asyncpg raises one: its SQLSTATE, and a message that quotes the row's values."""

    sqlstate = "23505"


async def test_a_failed_organization_is_logged_by_its_error_class_and_sqlstate_only_and_the_next_goes_on() -> None:
    job = Job()
    job.providers.put(provider(2, job.old))

    async def unit(org_id: uuid.UUID) -> int:
        if org_id == org(1):
            raise UniqueViolationError(f"Key (secret_last4)=(4f1a) of {LIVE_SECRET} already exists.")
        return await job.reseal.once(org_id)

    with structlog.testing.capture_logs() as logs:
        written = await job.reseal.sweep([org(1), org(2)], unit)

    assert written == 1
    assert logs == [
        {
            "event": "client secret reseal failed",
            "log_level": "error",
            "org_id": str(org(1)),
            "error": "UniqueViolationError",
            "sqlstate": "23505",
        }
    ]


async def test_without_a_key_ring_the_run_reads_nothing() -> None:
    job = Job(active=None)
    job.providers.put(provider(1, job.old))

    assert await job.reseal.run() == 0
    assert job.providers.locked == []


async def test_a_removed_provider_is_not_read_again() -> None:
    job = Job()
    item = provider(1, job.old)
    item.status, item.live = ProviderStatus.REMOVED, None
    job.providers.put(item)

    assert await job.sweep(org(1)) == 0
    assert job.providers.locked == []
