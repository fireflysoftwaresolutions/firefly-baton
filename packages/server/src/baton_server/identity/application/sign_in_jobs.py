"""The sign-in jobs (ADR 0049 decisions 3, 8 and 10, ADR 0051 decision 1, D297, D303, D326, D381).

Each runs on one replica at a time (pyfly's cluster lock), one organization per unit, and announces what falls in a
window of time consecutive runs do not overlap, so each notice and entry is written once while the job runs.

- **Refused sign-ins past 60 an hour** (hourly): each organization's counts of the hours that ended, journaled as one
  ``sign_in.refusals_counted`` per hour that went over (``from``, ``until``, ``counts`` by reason, and the
  organization providers named, sorted), and removed in the same unit (``sign_in_refusal_counts``, revision 0051).
  A slice without the counts store (``refusal_counts`` None) only logs the refusals past 60.
- **The suspension window** (hourly): a member whose window ends 2 days after the hour that just ended gets the inbox
  notice "Sign in through … by … so your agents keep working."; one whose window ended in that hour is journaled
  ``member.sign_in_suspended`` with ``since``, once per suspension. A policy change that shortens the window, or a
  turn-on, warns and journals at once those it brings within 2 days or past the end (``WindowNotices.changed``).
- **Identity links** (hourly): the open links past their 7 days become expired (``identity_link.expired``).
- **Provider tests** (hourly): a test whose sign-in did not come back within 10 minutes ends expired
  (``identity_provider.tested``, outcome expired, by the system).
- **Once-a-day notice marks** (hourly): the marks of the admins' sign-in notices older than yesterday go
  (``sign_in_notices_sent``, revision 0053).
- **Client secrets** (daily): 30 days before the secret's end date and on it, ``identity_provider.secret_ending``
  and a notice to every admin.
- **Client secrets sealed again** (hourly, at :50): after a key rotation, each stored client secret that names
  another key is sealed again under the active key, ``identity_provider.secret_resealed`` (``SecretReseal``).
- **Identity link retention** (nightly, 03:25): the links whose 7 days ended before the organization's journal
  retention go, used, revoked or expired, each batch journaled as ``retention.state_removed`` (a link is tracked: its
  last version stays in history) with the reasons the admins wrote erased (the commitments kept); a legal hold keeps
  them. An organization whose batch fails keeps them for the next night while the others run, and the run then ends
  failed (``IdentityLinkRetentionError``).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from pyfly.container import service
from pyfly.logging import get_logger
from pyfly.scheduling import scheduled

from baton_protocol.ids import encode
from baton_server.identity.application.authentication import _in_unit
from baton_server.identity.application.identity_links import IdentityLinkService
from baton_server.identity.application.org_sign_in import RefusalCount, SignInNoticeMarks, SignInRefusalCounts
from baton_server.identity.application.outbound import SecretSealer
from baton_server.identity.application.ports import (
    IdentityProviderRepository,
    MemberNotices,
    MemberRepository,
    OrganizationRepository,
)
from baton_server.identity.application.sign_in_settings import SignInSettingsService
from baton_server.identity.application.window_notices import WindowNotices
from baton_server.identity.domain.providers import SecretNotice
from baton_server.identity.domain.sign_in_policy import SealedSecret, SecretUnreadable
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.maintenance import EndedIdentityLinks
from baton_server.shared.persistence.retryable import sqlstate

HOUR = dt.timedelta(hours=1)
SECRET_NOTICE_DAYS = 30
REQUEST_ID = "job-sign-in-refusals"
WINDOW_REQUEST_ID = "job-sign-in-window"
SECRET_REQUEST_ID = "job-sign-in-secrets"  # noqa: S105 - a request id, not a secret
RESEAL_REQUEST_ID = "job-secret-reseal"
RESEAL_PER_RUN = 200
"""At most 200 providers written a run; the rest are sealed again by the next runs, an hour apart."""
LINK_RETENTION_REQUEST_ID = "job-identity-link-retention"
LINK_RETENTION_BATCH = 1000
LINK_RETENTION_BATCHES_PER_RUN = 100
"""At most 100,000 links a night per organization; a backlog past it goes on the next night."""

_log = get_logger(__name__)


def counted_entries(org_id: uuid.UUID, counts: list[RefusalCount]) -> list[EntryDraft]:
    """One ``sign_in.refusals_counted`` per hour, in hour order (the subject is the organization)."""
    by_hour: dict[dt.datetime, list[RefusalCount]] = defaultdict(list)
    for count in counts:
        by_hour[count.hour].append(count)
    entries: list[EntryDraft] = []
    for hour in sorted(by_hour):
        reasons: dict[str, int] = defaultdict(int)
        for count in by_hour[hour]:
            reasons[count.reason.value] += count.count
        providers = sorted({str(count.provider_id) for count in by_hour[hour] if count.provider_id is not None})
        payload: dict[str, Any] = {
            "from": hour,
            "until": hour + HOUR,
            "counts": dict(sorted(reasons.items())),
            "providers": providers,
        }
        entries.append(EntryDraft("sign_in.refusals_counted", "org", org_id, payload))
    return entries


@service
class SignInRefusalsCounted:
    def __init__(
        self,
        organizations: OrganizationRepository,
        journal: Journal,
        clock: DatabaseClock,
        refusal_counts: SignInRefusalCounts | None = None,
    ) -> None:
        self._organizations = organizations
        self._journal = journal
        self._clock = clock
        self._counts = refusal_counts

    @scheduled(cron="5 * * * *", lock="baton.sign-in-refusals", lock_ttl=dt.timedelta(minutes=50))
    async def run(self) -> int:
        """Journal the counted hours of every organization; returns how many entries."""
        if self._counts is None:
            return 0
        organizations = await _in_unit(
            TransactionSettings.resolver(REQUEST_ID), self._organizations.list_ids, read_only=True
        )
        written = 0
        for org_id in organizations:
            try:
                written += await self.record(org_id)
            except Exception:
                _log.exception("sign-in refusal counts failed", org_id=str(org_id))
        return written

    async def record(self, org_id: uuid.UUID) -> int:
        """One organization, in one unit: the counts of the hours that ended, journaled and removed."""
        counts = self._counts
        if counts is None:
            return 0

        async def work() -> int:
            now = await self._clock.now()
            this_hour = now.replace(minute=0, second=0, microsecond=0)
            entries = counted_entries(org_id, list(await counts.take(org_id, before=this_hour)))
            if entries:
                await self._journal.record(org_id, ChainRef.organization(org_id), entries, Attribution.system(org_id))
            return len(entries)

        return await _in_unit(TransactionSettings.system(org_id, REQUEST_ID), work)


# -- the suspension window and identity links (hourly) ---------------------------------------------------------------


@service
class SignInHourly:
    """The suspension window's notices, the expiry of identity links and of provider tests, every hour."""

    def __init__(
        self,
        organizations: OrganizationRepository,
        windows: WindowNotices,
        links: IdentityLinkService,
        clock: DatabaseClock,
        notice_marks: SignInNoticeMarks | None = None,
        tests: SignInSettingsService | None = None,
    ) -> None:
        """``tests`` expires the provider tests whose sign-in did not come back; a slice without it leaves them."""
        self._organizations = organizations
        self._windows = windows
        self._links = links
        self._clock = clock
        self._notice_marks = notice_marks
        self._tests = tests

    @scheduled(cron="10 * * * *", lock="baton.sign-in-hourly", lock_ttl=dt.timedelta(minutes=50))
    async def run(self) -> int:
        organizations = await _in_unit(
            TransactionSettings.resolver(WINDOW_REQUEST_ID), self._organizations.list_ids, read_only=True
        )
        written = 0
        for org_id in organizations:
            try:
                written += await self.once(org_id)
            except Exception:
                _log.exception("sign-in hourly job failed", org_id=str(org_id))
        return written

    async def once(self, org_id: uuid.UUID) -> int:
        async def work() -> int:
            written = await self._windows.hourly(org_id) + await self._links.expire(org_id)
            if self._tests is not None:
                written += await self._tests.expire_tests(org_id)
            if self._notice_marks is not None:
                # Marks are kept per UTC day, so only today's decides a notice; yesterday's stays for a unit whose
                # database time (its transaction's start) is still yesterday's when it commits after this delete.
                today = (await self._clock.now()).astimezone(dt.UTC).date()
                await self._notice_marks.forget_before(org_id, day=today - dt.timedelta(days=1))
            return written

        return await _in_unit(TransactionSettings.system(org_id, WINDOW_REQUEST_ID), work)


# -- client secrets (daily) --------------------------------------------------------------------------------------------


@service
class SecretEndingNotices:
    """30 days before a client secret's end date, and on it: ``identity_provider.secret_ending`` and every admin told
    (ADR 0049 decision 8, EC-134)."""

    def __init__(
        self,
        organizations: OrganizationRepository,
        providers: IdentityProviderRepository,
        members: MemberRepository,
        notices: MemberNotices,
        journal: Journal,
        clock: DatabaseClock,
    ) -> None:
        self._organizations = organizations
        self._providers = providers
        self._members = members
        self._notices = notices
        self._journal = journal
        self._clock = clock

    @scheduled(cron="7 6 * * *", lock="baton.sign-in-secrets", lock_ttl=dt.timedelta(hours=20))
    async def run(self) -> int:
        organizations = await _in_unit(
            TransactionSettings.resolver(SECRET_REQUEST_ID), self._organizations.list_ids, read_only=True
        )
        written = 0
        for org_id in organizations:
            try:
                written += await _in_unit(
                    TransactionSettings.system(org_id, SECRET_REQUEST_ID), lambda org_id=org_id: self.today(org_id)
                )
            except Exception:
                _log.exception("client secret notices failed", org_id=str(org_id))
        return written

    async def today(self, org_id: uuid.UUID) -> int:
        """In the organization's unit: today's notice, if today is 30 days before the end date or the end date."""
        stored = await self._providers.current(org_id)
        live = stored.provider.live if stored is not None else None
        if stored is None or live is None or live.secret.ends_on is None:
            return 0
        today = (await self._clock.now()).date()
        ends_on = live.secret.ends_on
        if today == ends_on:
            ended = True
        elif today == ends_on - dt.timedelta(days=SECRET_NOTICE_DAYS):
            ended = False
        else:
            return 0
        organization = await self._organizations.get(org_id)
        if organization is None:
            _log.warning("client secret notice skipped: no such organization", org_id=str(org_id))
            return 0
        provider = stored.provider
        await self._journal.record(
            org_id,
            ChainRef.organization(org_id),
            [
                EntryDraft(
                    "identity_provider.secret_ending",
                    "identity_provider",
                    provider.id,
                    {"ends_on": ends_on.isoformat(), "ended": ended},
                )
            ],
            Attribution.system(org_id),
        )
        words = SecretNotice(organization.name, live.settings.kind, provider.name)
        summary = words.ends_today() if ended else words.ending(ends_on)
        await self._notices.tell(
            org_id,
            await self._members.active_admin_ids(org_id),
            summary=summary,
            ref_type="identity_provider",
            ref_id=encode("idp", provider.id),
        )
        return 1


# -- client secrets sealed again after a key rotation (hourly) --------------------------------------------------------


@service
class SecretReseal:
    """Seals each stored client secret that names another key again under the active key (ADR 0049 decision 8,
    D822), so the old key can leave the ring.

    One organization per unit: its provider is read, and only when a secret names another key is its row locked
    ``FOR UPDATE``, each secret opened and sealed again (``SecretSealer.reseal``, the same field, end date and time
    set), the row saved against the version it was read at (the version stays: nothing an admin sees changes), and
    ``identity_provider.secret_resealed`` journaled in the same unit with the fields and the key id, never the secret,
    its last 4 characters or a ciphertext. A secret already under the active key is left alone, so a second run
    writes nothing. A secret that does not open (its key left the ring) stays as stored and is logged by provider,
    field and key id; the runbook's check still finds it. A run writes at most ``per_run`` providers; the next run
    goes on. ``baton-server job run SecretReseal.run`` runs it at once after a rotation."""

    per_run = RESEAL_PER_RUN

    def __init__(
        self,
        organizations: OrganizationRepository,
        providers: IdentityProviderRepository,
        sealer: SecretSealer,
        journal: Journal,
    ) -> None:
        self._organizations = organizations
        self._providers = providers
        self._sealer = sealer
        self._journal = journal

    @scheduled(cron="50 * * * *", lock="baton.secret-reseal", lock_ttl=dt.timedelta(minutes=50))
    async def run(self) -> int:
        """Every organization, oldest id first; returns how many providers were sealed again."""
        if self._sealer.active_key is None:
            return 0
        organizations = await _in_unit(
            TransactionSettings.resolver(RESEAL_REQUEST_ID), self._organizations.list_ids, read_only=True
        )

        async def unit(org_id: uuid.UUID) -> int:
            return await _in_unit(TransactionSettings.system(org_id, RESEAL_REQUEST_ID), lambda: self.once(org_id))

        return await self.sweep(organizations, unit)

    async def sweep(self, org_ids: Sequence[uuid.UUID], unit: Callable[[uuid.UUID], Awaitable[int]]) -> int:
        """``unit`` for each organization until ``per_run`` providers were written. A failure in one organization is
        logged by its class and SQLSTATE only (a driver's message or a traceback can carry column values, D816) and
        the sweep goes on."""
        written = 0
        for org_id in org_ids:
            if written >= self.per_run:
                break
            try:
                written += await unit(org_id)
            except Exception as error:
                _log.error(
                    "client secret reseal failed",
                    org_id=str(org_id),
                    error=type(error).__name__,
                    sqlstate=sqlstate(error),
                )
        return written

    def _stale(self, secret: SealedSecret | None) -> bool:
        return secret is not None and self._sealer.needs_rotation(secret)

    async def once(self, org_id: uuid.UUID) -> int:
        """In the organization's unit: its provider's secrets sealed again and journaled; 1 when it was written."""
        stored = await self._providers.current(org_id)
        found = stored.provider if stored is not None else None
        if found is None or found.live is None:
            return 0
        staged = found.staged.secret if found.staged is not None else None
        if not (self._stale(found.live.secret) or self._stale(staged)):
            return 0
        locked = await self._providers.lock(org_id, found.id)
        if locked is None:
            return 0
        provider = locked.provider
        based_on = provider.version

        def sealed_again(secret: SealedSecret) -> SealedSecret | None:
            if not self._sealer.needs_rotation(secret):
                return None
            try:
                return self._sealer.reseal(secret, org_id=org_id, provider_id=provider.id)
            except SecretUnreadable:
                _log.warning(
                    "stored client secret does not open; an admin enters it again",
                    org_id=str(org_id),
                    provider_id=str(provider.id),
                    field=secret.field.value,
                    key_id=secret.key_id,
                )
                return None

        fields = provider.reseal_secrets(sealed_again)
        if not fields:
            return 0
        await self._providers.save(provider, based_on)
        payload: dict[str, Any] = {"fields": [field.value for field in fields], "key_id": self._sealer.active_key}
        await self._journal.record(
            org_id,
            ChainRef.organization(org_id),
            [EntryDraft("identity_provider.secret_resealed", "identity_provider", provider.id, payload)],
            Attribution.system(org_id),
        )
        return 1


# -- identity link retention (nightly) ---------------------------------------------------------------------------------


class IdentityLinkRetentionError(RuntimeError):
    """The night's identity link retention failed for some organizations: each kept its ended links for the next
    night, the others' past their retention were removed. Raised once every organization ran, so the scheduler logs
    the run as failed."""

    def __init__(self, failed: Sequence[uuid.UUID], organizations: int, removed: int) -> None:
        super().__init__(
            f"identity link retention failed for {len(failed)} of {organizations} organizations "
            f"({removed} links removed from the others): {', '.join(str(org_id) for org_id in failed)}"
        )
        self.failed = tuple(failed)
        self.removed = removed


@service
class IdentityLinkRetention:
    """The links whose 7 days ended before each organization's journal retention go, used, revoked or expired, in
    batches of ``LINK_RETENTION_BATCH``, each journaled as ``retention.state_removed`` in its own unit, with their
    reasons erased (body and salt cleared, the commitment kept); a legal hold keeps them."""

    def __init__(self, links: EndedIdentityLinks, journal: Journal) -> None:
        self._links = links
        self._journal = journal

    @scheduled(cron="25 3 * * *", lock="baton.identity-link-retention", lock_ttl=dt.timedelta(minutes=30))
    async def remove_past_retention(self) -> int:
        """The night's removal, after the journal's own retention; returns the links removed. An organization holds
        a few links per member, so a night's batches are a handful of index probes on ``identity_links_age_ix``.

        An organization whose batch fails is logged and keeps its links for the next night while the others run; once
        they all ran, :class:`IdentityLinkRetentionError` names the organizations that failed, so the scheduler
        reports the run as failed and a night where every organization failed never reads as a success."""
        organizations = await _in_unit(
            TransactionSettings.resolver(LINK_RETENTION_REQUEST_ID), self._links.organizations, read_only=True
        )
        removed = 0
        failed: list[uuid.UUID] = []
        for org_id in organizations:
            settings = TransactionSettings.system(org_id, LINK_RETENTION_REQUEST_ID)
            finished = 0
            try:
                for _ in range(LINK_RETENTION_BATCHES_PER_RUN):
                    batch = await _in_unit(settings, lambda org_id=org_id: self.batch(org_id))
                    finished += batch
                    if batch < LINK_RETENTION_BATCH:
                        break
            except Exception:
                _log.exception("identity link retention failed", org_id=str(org_id))
                failed.append(org_id)
            else:
                removed += finished  # what the organizations it finished lost, as the error names them
        if failed:
            raise IdentityLinkRetentionError(failed, len(organizations), removed)
        return removed

    async def batch(self, org_id: uuid.UUID) -> int:
        """In the organization's unit: one batch and its journal entry, committed together."""
        removed, cutoff = await self._links.remove_past_retention(org_id, LINK_RETENTION_BATCH)
        if removed:
            entry = EntryDraft(
                "retention.state_removed", "org", org_id, {"table": "identity_links", "rows": removed, "cutoff": cutoff}
            )
            await self._journal.record(org_id, ChainRef.organization(org_id), [entry], Attribution.system(org_id))
        return removed
