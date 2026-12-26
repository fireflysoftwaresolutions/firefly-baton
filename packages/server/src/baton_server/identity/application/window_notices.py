"""The suspension window's notice 2 days before its end and its ``member.sign_in_suspended`` (ADR 0049 decision 10,
D297, D303, D328): announced hourly by ``SignInHourly`` for the hour that ended, and at once by a change to the
window (a shorter window, a turn-on) for those it brings within 2 days of their end or past it."""

from __future__ import annotations

import datetime as dt
import uuid

from pyfly.container import service

from baton_protocol.ids import encode
from baton_server.identity.application.ports import (
    IdentityProviderRepository,
    MemberIdentityRepository,
    MemberNotices,
    MemberRepository,
    SignInPolicy,
    SignInPolicyRepository,
)
from baton_server.identity.domain.organization import MemberKind
from baton_server.identity.domain.providers import ProviderKind
from baton_server.identity.domain.sign_in_policy import (
    DEFAULT_SUSPEND_AFTER_DAYS,
    SUSPENSION_NOTICE,
    IdentityProvider,
    ProviderStatus,
    Suspension,
    suspension,
)
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.text import sanitize_inline

HOUR = dt.timedelta(hours=1)


def last_hour(now: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    """The whole hour that ended before ``now``: what the run at ``now`` announces."""
    slot = now.replace(minute=0, second=0, microsecond=0)
    return slot - HOUR, slot


def through(provider: IdentityProvider, kind: ProviderKind) -> str:
    """How a notice names the provider: the kind's name, or the admins' own name for another OIDC provider."""
    return sanitize_inline(provider.name) if kind is ProviderKind.OIDC else kind.label


def _day(moment: dt.datetime) -> str:
    return f"{moment:%b} {moment.day}"


@service
class WindowNotices:
    """The suspension window's notice 2 days before and its ``member.sign_in_suspended`` (D297, D303, D328)."""

    def __init__(
        self,
        providers: IdentityProviderRepository,
        policies: SignInPolicyRepository,
        identities: MemberIdentityRepository,
        members: MemberRepository,
        notices: MemberNotices,
        journal: Journal,
        clock: DatabaseClock,
    ) -> None:
        self._providers = providers
        self._policies = policies
        self._identities = identities
        self._members = members
        self._notices = notices
        self._journal = journal
        self._clock = clock

    async def suspensions(
        self, org_id: uuid.UUID, provider: IdentityProvider, policy: SignInPolicy | None, now: dt.datetime
    ) -> dict[uuid.UUID, Suspension]:
        """Each active person's window at the provider, for ``policy`` (None: the default window)."""
        if provider.status is not ProviderStatus.ON:
            return {}
        times = await self._identities.provider_times(org_id, provider.id)
        members = await self._members.get_many(org_id, list(times))
        found: dict[uuid.UUID, Suspension] = {}
        for member_id, member_times in times.items():
            member = members.get(member_id)
            if member is None or not member.active or member.kind is not MemberKind.PERSON:
                continue
            found[member_id] = suspension(
                member_times,
                turned_on_at=provider.turned_on_at,
                required_since=policy.required_since if policy is not None else None,
                window_days=policy.suspend_after_days if policy is not None else DEFAULT_SUSPEND_AFTER_DAYS,
                service_account=False,
                now=now,
            )
        return found

    async def _announce(
        self,
        org_id: uuid.UUID,
        provider: IdentityProvider,
        kind: ProviderKind,
        warned: list[tuple[uuid.UUID, dt.datetime]],
        stopped: list[tuple[uuid.UUID, dt.datetime]],
    ) -> int:
        name = through(provider, kind)
        for member_id, ends_at in sorted(warned, key=lambda item: str(item[0])):
            await self._notices.tell(
                org_id,
                [member_id],
                summary=f"Sign in through {name} by {_day(ends_at)} so your agents keep working.",
                ref_type="member",
                ref_id=encode("mbr", member_id),
            )
        events = [
            EntryDraft(
                "member.sign_in_suspended", "member", member_id, {"provider": str(provider.id), "since": ends_at}
            )
            for member_id, ends_at in sorted(stopped, key=lambda item: str(item[0]))
        ]
        if events:
            await self._journal.record(org_id, ChainRef.organization(org_id), events, Attribution.system(org_id))
        return len(warned) + len(events)

    async def hourly(self, org_id: uuid.UUID) -> int:
        """In the organization's unit: the windows whose notice time, or whose end, fell in the hour that ended."""
        stored = await self._providers.current(org_id)
        if stored is None or stored.provider.status is not ProviderStatus.ON:
            return 0
        now = await self._clock.now()
        start, end = last_hour(now)
        policy = await self._policies.get(org_id)
        warned: list[tuple[uuid.UUID, dt.datetime]] = []
        stopped: list[tuple[uuid.UUID, dt.datetime]] = []
        for member_id, window in (await self.suspensions(org_id, stored.provider, policy, now)).items():
            if window.ends_at is None:
                continue
            if start <= window.ends_at - SUSPENSION_NOTICE < end and now < window.ends_at:
                warned.append((member_id, window.ends_at))
            if start <= window.ends_at < end:
                stopped.append((member_id, window.ends_at))
        return await self._announce(org_id, stored.provider, stored.kind, warned, stopped)

    async def changed(
        self,
        org_id: uuid.UUID,
        provider: IdentityProvider,
        kind: ProviderKind,
        before: dict[uuid.UUID, Suspension],
        policy: SignInPolicy | None,
    ) -> int:
        """In the unit of a change to the window (a shorter window, a turn-on): the members it brings within 2 days
        of their end get the notice at once, and those it suspends are journaled, each once."""
        now = await self._clock.now()
        warned: list[tuple[uuid.UUID, dt.datetime]] = []
        stopped: list[tuple[uuid.UUID, dt.datetime]] = []
        for member_id, window in (await self.suspensions(org_id, provider, policy, now)).items():
            earlier = before.get(member_id)
            if window.ends_at is None:
                continue
            if window.notice_due and not (earlier is not None and (earlier.notice_due or earlier.suspended)):
                warned.append((member_id, window.ends_at))
            if window.suspended and not (earlier is not None and earlier.suspended):
                stopped.append((member_id, window.ends_at))
        return await self._announce(org_id, provider, kind, warned, stopped)
