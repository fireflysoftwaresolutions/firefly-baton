"""An organization provider's settings lifecycle, and the suspension window (ADR 0049 decisions 7, 9 and 10; R61.2 to
R61.4, R61.10; D294, D297, D299, D303).

**Staged settings.** While a provider is off, a change applies at once and voids its last passing test. While it is
on, a change to what reaches the provider (issuer, tenant, Workspace domain, client id, secret, groups source) is
staged: sign-in keeps the live settings, and a passing test of the staged settings, saved at that version, applies
them. The name applies at once in both states. Turning a provider on needs a passing test of the live settings
within the last 24 hours; turning it off is refused while the organization requires it, and applies staged settings
untested (an off provider's changes apply at once); removing it is allowed only while it is off and wipes its
secrets.

**Suspension.** While an organization's provider is on, required or not, a member with an identity at it stops
working once their last accepted sign-in is older than the window (1 to 30 days, default 7): a sign-in through the
provider, or through the deployment provider while the organization does not require its own (and, once it does,
one from before the requirement started). The window never starts before the provider was turned on (D328). The
times are baton's own records of accepted sign-ins (``member_identities.last_sign_in_at``), never a provider's claim
(D308). A service account is outside the provider. The member gets a notice from 2 days before, at once when less
remains.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import StrEnum

from pyfly.domain import AggregateRoot, ValueObject

from baton_server.identity.domain.providers import ProviderSettings
from baton_server.shared.kernel.errors import TransitionNotAllowed, ValidationFailed

TURN_ON_WITHIN = dt.timedelta(hours=24)
SUSPEND_AFTER_DAYS = (1, 30)
DEFAULT_SUSPEND_AFTER_DAYS = 7
SUSPENSION_NOTICE = dt.timedelta(days=2)
MACHINE = "identity provider"


class ProviderStatus(StrEnum):
    OFF = "off"
    ON = "on"
    REMOVED = "removed"


class SettingsUnderTest(StrEnum):
    LIVE = "live"
    STAGED = "staged"


class SecretField(StrEnum):
    """The field a client secret is sealed under; the secret store binds the ciphertext to it (associated data), so
    a ciphertext opens only under the field it was sealed for."""

    CLIENT_SECRET = "client_secret"  # noqa: S105 - a field name, not a secret
    STAGED_CLIENT_SECRET = "staged_client_secret"  # noqa: S105 - a field name, not a secret


class SecretUnreadable(Exception):  # noqa: N818 - a refusal, not a programming error
    """The sealed secret does not open: a wrong row or field, an unknown key, or a changed ciphertext."""


class NoKeyRing(Exception):  # noqa: N818 - the deployment has no key ring (the dev and test profiles may run without)
    pass


@dataclass(frozen=True, slots=True)
class SealedSecret(ValueObject):
    """A client secret as the secret store sealed it: ciphertext, nonce and key id, plus what answers may show.

    ``field`` is the field it was sealed under. Staged settings that keep the live secret carry the live ciphertext
    under ``client_secret``; a new staged secret is sealed under ``staged_client_secret``. Opening and sealing again
    always use the secret's own field, so a staged change that keeps the secret opens and applies like any other."""

    ciphertext: bytes = field(repr=False)
    nonce: bytes = field(repr=False)
    key_id: str
    last4: str
    ends_on: dt.date | None
    set_at: dt.datetime
    field: SecretField

    @property
    def live_field(self) -> bool:
        return self.field is SecretField.CLIENT_SECRET


@dataclass(frozen=True, slots=True)
class Connection(ValueObject):
    """What reaches the provider: its settings and its sealed secret."""

    settings: ProviderSettings
    secret: SealedSecret


@dataclass(frozen=True, slots=True)
class ChangeOutcome(ValueObject):
    staged: bool
    """The connection change waits for a passing test (the provider is on)."""
    voided_test: bool


@dataclass(slots=True, eq=False)
class IdentityProvider(AggregateRoot[uuid.UUID]):
    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored provider has its id
    name: str
    status: ProviderStatus
    live: Connection | None
    """None only once removed (the secret is wiped; the settings stay readable in history)."""
    version: int = 1
    staged: Connection | None = None
    staged_at: dt.datetime | None = None
    staged_version: int | None = None
    passed_test_id: uuid.UUID | None = None
    turn_on_until: dt.datetime | None = None
    turned_on_at: dt.datetime | None = None
    removed_at: dt.datetime | None = None
    reseal_staged_secret: bool = False
    """Set when staged settings with a secret of their own became live: the store seals that secret again under the
    live field in the same transaction, before the provider is saved (its associated data names the field)."""

    def _refuse(self, event: str, allowed: list[str]) -> TransitionNotAllowed:
        return TransitionNotAllowed(MACHINE, self.status.value, event, allowed)

    def _allowed(self) -> list[str]:
        return {
            ProviderStatus.OFF: ["change", "test", "turn_on", "remove"],
            ProviderStatus.ON: ["change", "test", "turn_off"],
            ProviderStatus.REMOVED: [],
        }[self.status]

    def _void_test(self) -> bool:
        voided = self.passed_test_id is not None or self.turn_on_until is not None
        self.passed_test_id = None
        self.turn_on_until = None
        return voided

    def change(
        self, *, now: dt.datetime, name: str | None = None, connection: Connection | None = None
    ) -> ChangeOutcome:
        """Save a change: the name at once; the connection at once while off (voiding the last test), else staged."""
        if self.status is ProviderStatus.REMOVED:
            raise self._refuse("change", [])
        if connection is not None and self.live is not None and connection.settings.kind is not self.live.settings.kind:
            raise ValidationFailed(
                "A provider's kind cannot change; remove it and add another.", errors=[("/kind", "fixed")]
            )
        if name is not None:
            self.name = provider_name(name)
        self.version += 1
        if connection is None:
            return ChangeOutcome(staged=False, voided_test=self.status is ProviderStatus.OFF and self._void_test())
        if self.status is ProviderStatus.OFF:
            self.live = connection
            self.staged = self.staged_at = self.staged_version = None
            return ChangeOutcome(staged=False, voided_test=self._void_test())
        self.staged = connection
        self.staged_at = now
        self.staged_version = self.version
        return ChangeOutcome(staged=True, voided_test=False)

    def test_passed(self, *, test_id: uuid.UUID, of: SettingsUnderTest, tested_version: int, now: dt.datetime) -> bool:
        """Record a passing test; answers whether it applied staged settings. A test of the live settings counts only
        at the version it started at; a test of staged settings applies them only if they are still the ones saved
        at ``tested_version``."""
        if self.status is ProviderStatus.REMOVED:
            return False
        if of is SettingsUnderTest.STAGED:
            if self.staged is None or self.staged_version != tested_version:
                return False
            self._apply_staged()
            self.version += 1
            self.passed_test_id = test_id
            self.turn_on_until = now + TURN_ON_WITHIN
            return True
        if tested_version == self.version:
            self.passed_test_id = test_id
            self.turn_on_until = now + TURN_ON_WITHIN
        return False

    def _apply_staged(self) -> None:
        self.live = self.staged
        self.staged = self.staged_at = self.staged_version = None
        self.reseal_staged_secret = self.live is not None and not self.live.secret.live_field

    def reseal_secrets(self, sealed_again: Callable[[SealedSecret], SealedSecret | None]) -> tuple[SecretField, ...]:
        """The stored secrets sealed again after a key rotation; answers the fields sealed again, sorted.

        ``sealed_again`` answers a secret under the active key, or None to keep it as stored (already under the
        active key, or it does not open). The live secret and a staged secret of its own are each offered once;
        staged settings that keep the live secret take the live secret's new ciphertext, so they stay exactly the
        live secret. Nothing an admin sees changes (the last 4 characters, the end date, when it was set), and
        neither does the version, so an admin's pending change and a running test still hold."""
        live = self.live
        if self.status is ProviderStatus.REMOVED or live is None:
            return ()
        fields: list[SecretField] = []
        new_live = sealed_again(live.secret)
        if new_live is not None:
            self.live = replace(live, secret=new_live)
            fields.append(SecretField.CLIENT_SECRET)
        staged = self.staged
        if staged is not None and staged.secret.live_field:
            if new_live is not None:
                kept = replace(
                    staged.secret, ciphertext=new_live.ciphertext, nonce=new_live.nonce, key_id=new_live.key_id
                )
                self.staged = replace(staged, secret=kept)
        elif staged is not None:
            new_staged = sealed_again(staged.secret)
            if new_staged is not None:
                self.staged = replace(staged, secret=new_staged)
                fields.append(SecretField.STAGED_CLIENT_SECRET)
        return tuple(sorted(fields))

    def turn_on(self, now: dt.datetime) -> None:
        """Only after a passing test of the live settings within 24 hours (D299)."""
        if self.status is not ProviderStatus.OFF:
            raise self._refuse("turn_on", self._allowed())
        if self.passed_test_id is None or self.turn_on_until is None or now >= self.turn_on_until:
            raise self._refuse("turn_on", ["test"])
        self.status = ProviderStatus.ON
        self.turned_on_at = now
        self.version += 1

    def turn_off(self, *, required: bool) -> None:
        """Sends the organization's people back to the deployment provider; refused while it is required."""
        if self.status is not ProviderStatus.ON:
            raise self._refuse("turn_off", self._allowed())
        if required:
            raise self._refuse("turn_off", ["change", "test"])
        self.status = ProviderStatus.OFF
        if self.staged is not None:
            self._apply_staged()
        self._void_test()
        self.version += 1

    def remove(self, now: dt.datetime) -> None:
        """Only while off: wipes the secrets and keeps the record for the journal and history."""
        if self.status is not ProviderStatus.OFF:
            raise self._refuse("remove", self._allowed())
        self.status = ProviderStatus.REMOVED
        self.live = None
        self.staged = self.staged_at = self.staged_version = None
        self._void_test()
        self.removed_at = now
        self.version += 1


def provider_name(value: str) -> str:
    """What the sign-in button names: 1 to 80 characters, runs of white space as one space."""
    cleaned = " ".join(value.split())
    if not 1 <= len(cleaned) <= 80:
        raise ValidationFailed("A provider's name is 1 to 80 characters.", errors=[("/name", "length")])
    return cleaned


def suspend_after_days(value: int) -> int:
    low, high = SUSPEND_AFTER_DAYS
    if isinstance(value, bool) or not low <= value <= high:
        raise ValidationFailed("The suspension window is 1 to 30 days.", errors=[("/suspend_after_days", "range")])
    return value


@dataclass(frozen=True, slots=True)
class ProviderIdentityTimes(ValueObject):
    """A member's identities that the window reads: the organization provider's and the deployment provider's."""

    provider_last_sign_in_at: dt.datetime | None
    provider_linked_at: dt.datetime
    deployment_last_sign_in_at: dt.datetime | None = None


@dataclass(frozen=True, slots=True)
class Suspension(ValueObject):
    applies: bool
    suspended: bool = False
    ends_at: dt.datetime | None = None
    """When the member's credentials stop (or stopped) without another accepted sign-in."""
    notice_due: bool = False


def suspension(
    times: ProviderIdentityTimes | None,
    *,
    turned_on_at: dt.datetime | None,
    required_since: dt.datetime | None,
    window_days: int,
    service_account: bool,
    now: dt.datetime,
) -> Suspension:
    """Whether a member's tokens are suspended under the window (D303, D328). ``times`` is None when the member holds
    no identity at the organization's provider: baton cannot tell that they left, so today's rules apply;
    ``turned_on_at`` None means the provider is off.

    The window never starts before the provider was turned on; a deployment provider sign-in counts while the
    organization does not require its provider, and once it does, only up to when the requirement started, so
    requiring neither suspends anyone at once nor gives a suspended member time back."""
    if times is None or turned_on_at is None or service_account:
        return Suspension(applies=False)
    window = dt.timedelta(days=suspend_after_days(window_days))
    accepted = [times.provider_last_sign_in_at or times.provider_linked_at, turned_on_at]
    if times.deployment_last_sign_in_at is not None:
        accepted.append(
            times.deployment_last_sign_in_at
            if required_since is None
            else min(times.deployment_last_sign_in_at, required_since)
        )
    ends_at = max(accepted) + window
    return Suspension(
        applies=True,
        suspended=now >= ends_at,
        ends_at=ends_at,
        notice_due=ends_at - SUSPENSION_NOTICE <= now < ends_at,
    )
