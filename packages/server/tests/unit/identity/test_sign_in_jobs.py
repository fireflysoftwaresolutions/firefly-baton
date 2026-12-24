"""The sign-in jobs' notices (ADR 0049 decisions 8 and 10, D297, D303, EC-134).

- the hourly run tells a member whose window ends 2 days after the hour that ended, once, and journals
  ``member.sign_in_suspended`` once for a window that ended in that hour;
- a change that shortens the window warns at once those it brings within 2 days of their end and journals those it
  stops, and tells nobody twice;
- the daily run tells every admin 30 days before the client secret's end date and on it, and nothing on other days.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping
from typing import Any

import structlog

from baton_server.identity.application.ports import SignInPolicy, StoredProvider
from baton_server.identity.application.sign_in_jobs import SecretEndingNotices
from baton_server.identity.application.window_notices import WindowNotices
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus, Organization
from baton_server.identity.domain.providers import ProviderKind, ProviderSettings
from baton_server.identity.domain.sign_in_policy import (
    Connection,
    IdentityProvider,
    ProviderIdentityTimes,
    ProviderStatus,
    SealedSecret,
    SecretField,
)
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import FixedClock

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000a1")
PROVIDER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000d1")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
ADMIN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000adad")
TURNED_ON = dt.datetime(2026, 12, 1, 9, 0, tzinfo=dt.UTC)
KIND = ProviderKind.ENTRA_ID


def provider(ends_on: dt.date | None = None) -> IdentityProvider:
    sealed = SealedSecret(b"x", bytes(12), "k1", "abcd", ends_on, TURNED_ON, SecretField.CLIENT_SECRET)
    return IdentityProvider(
        org_id=ORG,
        id=PROVIDER,
        name="Acme Entra ID",
        status=ProviderStatus.ON,
        live=Connection(
            ProviderSettings.entra(tenant_id="0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f", client_id="a"), sealed
        ),
        turned_on_at=TURNED_ON,
    )


class Providers:
    def __init__(self, current: IdentityProvider) -> None:
        self.provider = current

    async def current(self, org_id: uuid.UUID) -> StoredProvider | None:
        return StoredProvider(self.provider, ADMIN, TURNED_ON, 1)


class Policies:
    def __init__(self, days: int) -> None:
        self.policy = SignInPolicy(required=False, suspend_after_days=days, version=1, required_since=None)

    async def get(self, org_id: uuid.UUID, *, moment: Any = None) -> SignInPolicy | None:
        return self.policy


class Identities:
    def __init__(self, last_sign_in: dt.datetime) -> None:
        self.last = last_sign_in

    async def provider_times(
        self, org_id: uuid.UUID, provider_id: uuid.UUID, *, member_ids: Any = None
    ) -> Mapping[uuid.UUID, ProviderIdentityTimes]:
        return {ANA: ProviderIdentityTimes(provider_last_sign_in_at=self.last, provider_linked_at=TURNED_ON)}


class Members:
    async def get_many(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Member]:
        ana = Member(ORG, ANA, MemberKind.PERSON, MemberStatus.ACTIVE, OrgRole.MEMBER, "Ana Ruiz", TURNED_ON)
        return {ANA: ana} if ANA in member_ids else {}

    async def active_admin_ids(self, org_id: uuid.UUID) -> list[uuid.UUID]:
        return [ADMIN]


class Organizations:
    """Acme, whose name the secret's notices say, until ``gone``."""

    def __init__(self) -> None:
        self.gone = False

    async def get(self, org_id: uuid.UUID, *, moment: Any = None) -> Organization | None:
        if self.gone:
            return None
        acme, _ = Organization.found(org_id=ORG, slug="acme", name="Acme", default_team_id=uuid.uuid4(), now=TURNED_ON)
        return acme


class Told:
    def __init__(self) -> None:
        self.notices: list[tuple[tuple[uuid.UUID, ...], str]] = []

    async def tell(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], *, summary: str, ref_type: str, ref_id: str
    ) -> None:
        self.notices.append((tuple(member_ids), summary))


class Jobs:
    def __init__(self, *, now: dt.datetime, last_sign_in: dt.datetime, days: int = 7) -> None:
        self.clock = FixedClock(now)
        self.store = MemoryJournal()
        journal = Journal(self.store, self.clock, reader=self.store, texts=self.store, text_writer=self.store)
        self.told = Told()
        self.policies = Policies(days)
        self.providers = Providers(provider())
        self.windows = WindowNotices(
            self.providers,  # type: ignore[arg-type]
            self.policies,  # type: ignore[arg-type]
            Identities(last_sign_in),  # type: ignore[arg-type]
            Members(),  # type: ignore[arg-type]
            self.told,
            journal,
            self.clock,
        )
        self.organizations = Organizations()
        self.secrets = SecretEndingNotices(
            self.organizations,  # type: ignore[arg-type]
            self.providers,  # type: ignore[arg-type]
            Members(),  # type: ignore[arg-type]
            self.told,
            journal,
            self.clock,
        )

    def journaled(self) -> list[tuple[str, dict[str, Any]]]:
        return [
            (entry.type, dict(entry.payload)) for entries in self.store.entries_by_chain.values() for entry in entries
        ]


SIGNED_IN = dt.datetime(2026, 12, 10, 8, 30, tzinfo=dt.UTC)


async def test_the_notice_goes_out_once_in_the_hour_two_days_before_the_end() -> None:
    jobs = Jobs(now=dt.datetime(2026, 12, 15, 9, 10, tzinfo=dt.UTC), last_sign_in=SIGNED_IN)

    first = await jobs.windows.hourly(ORG)
    jobs.clock.advance(hours=1)
    second = await jobs.windows.hourly(ORG)

    assert (first, second) == (1, 0)
    assert jobs.told.notices == [((ANA,), "Sign in through Microsoft Entra ID by Dec 17 so your agents keep working.")]
    assert jobs.journaled() == []


async def test_the_suspension_is_journaled_once_in_the_hour_the_window_ends() -> None:
    jobs = Jobs(now=dt.datetime(2026, 12, 17, 9, 10, tzinfo=dt.UTC), last_sign_in=SIGNED_IN)

    await jobs.windows.hourly(ORG)
    jobs.clock.advance(hours=1)
    await jobs.windows.hourly(ORG)

    assert jobs.journaled() == [
        ("member.sign_in_suspended", {"provider": str(PROVIDER), "since": "2026-12-17T08:30:00.000000Z"})
    ]


async def test_a_shorter_window_warns_and_stops_at_once_and_tells_nobody_twice() -> None:
    now = dt.datetime(2026, 12, 12, 9, 0, tzinfo=dt.UTC)  # 2 days after the sign-in, 5 before the end
    jobs = Jobs(now=now, last_sign_in=SIGNED_IN)
    before = await jobs.windows.suspensions(ORG, jobs.providers.provider, jobs.policies.policy, now)

    jobs.policies.policy = SignInPolicy(required=False, suspend_after_days=3, version=2, required_since=None)
    warned = await jobs.windows.changed(ORG, jobs.providers.provider, KIND, before, jobs.policies.policy)
    again = await jobs.windows.changed(
        ORG,
        jobs.providers.provider,
        KIND,
        await jobs.windows.suspensions(ORG, jobs.providers.provider, jobs.policies.policy, now),
        jobs.policies.policy,
    )
    jobs.policies.policy = SignInPolicy(required=False, suspend_after_days=1, version=3, required_since=None)
    stopped = await jobs.windows.changed(
        ORG,
        jobs.providers.provider,
        KIND,
        await jobs.windows.suspensions(ORG, jobs.providers.provider, Policies(3).policy, now),
        jobs.policies.policy,
    )
    stopped_again = await jobs.windows.changed(
        ORG,
        jobs.providers.provider,
        KIND,
        await jobs.windows.suspensions(ORG, jobs.providers.provider, jobs.policies.policy, now),
        jobs.policies.policy,
    )

    assert (warned, again, stopped_again) == (1, 0, 0)
    assert jobs.told.notices == [((ANA,), "Sign in through Microsoft Entra ID by Dec 13 so your agents keep working.")]
    assert stopped == 1
    assert jobs.journaled() == [
        ("member.sign_in_suspended", {"provider": str(PROVIDER), "since": "2026-12-11T08:30:00.000000Z"})
    ]


async def test_the_secret_notice_goes_out_30_days_before_the_end_and_on_it_only() -> None:
    ends_on = dt.date(2027, 3, 1)
    jobs = Jobs(now=dt.datetime(2027, 1, 30, 6, 7, tzinfo=dt.UTC), last_sign_in=SIGNED_IN)
    jobs.providers.provider = provider(ends_on)

    ahead = await jobs.secrets.today(ORG)
    jobs.clock.advance(days=1)
    between = await jobs.secrets.today(ORG)
    jobs.clock.current = dt.datetime(2027, 3, 1, 6, 7, tzinfo=dt.UTC)
    on_the_day = await jobs.secrets.today(ORG)

    assert (ahead, between, on_the_day) == (1, 0, 1)
    assert jobs.journaled() == [
        ("identity_provider.secret_ending", {"ends_on": "2027-03-01", "ended": False}),
        ("identity_provider.secret_ending", {"ends_on": "2027-03-01", "ended": True}),
    ]
    assert jobs.told.notices == [
        ((ADMIN,), "Acme's Entra ID secret ends Mar 1, 2027. Sign-in through Entra ID stops then."),
        (
            (ADMIN,),
            "Acme's Entra ID secret ends today. Sign-in through Entra ID stops tomorrow until an admin enters a new "
            "one.",
        ),
    ]


async def test_a_secret_notice_whose_organization_is_gone_is_a_warning_that_names_only_its_id() -> None:
    jobs = Jobs(now=dt.datetime(2027, 1, 30, 6, 7, tzinfo=dt.UTC), last_sign_in=SIGNED_IN)
    jobs.providers.provider = provider(dt.date(2027, 3, 1))
    jobs.organizations.gone = True

    with structlog.testing.capture_logs() as logs:
        written = await jobs.secrets.today(ORG)

    assert (written, jobs.journaled(), jobs.told.notices) == (0, [], [])
    assert logs == [
        {"event": "client secret notice skipped: no such organization", "log_level": "warning", "org_id": str(ORG)}
    ]
