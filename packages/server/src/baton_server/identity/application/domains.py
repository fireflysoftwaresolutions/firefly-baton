"""An organization's verified email domains (ADR 0049 decision 14, R61.5, R61.6, EC-132).

**Claiming.** ``addVerifiedDomain`` keeps the domain in one form (NFC, then a lowercase IDNA A-label) and refuses a
public suffix itself (``DomainNames.claimable``, D361); the domain is pending with a TXT record of about 256 random
bits, drawn anew for each organization and domain. A domain another organization verified is accepted as pending and
refused at verification (409 ``domain-taken``, naming no organization). At most ``DOMAINS_PER_ORGANIZATION`` are
claimed at a time, which bounds the daily lookups an organization can make baton send.

**Who.** Adding, changing and removing a domain change who can sign in and join: an admin's console session signed in
within 15 minutes, a reason journaled in ``texts``, and never an admin token or a token an agent holds.
``verifyDomain`` only confirms what the DNS says: an admin from the console session, at most one lookup per domain per
minute.

**Lookups.** A lookup is a network call, so it never runs inside a unit: ``prepare_verify`` reads the domain and the
rights in a read-only unit, the controller looks the record up, and ``verify`` writes the outcome in the command's
unit. The daily check (``DomainChecks``) does the same per domain.

**The daily check.** Every hour, on one replica, the domains not looked up for 24 hours are looked up again: a
verified domain whose record is gone is ``failing`` (journaled ``domain.failing``, the admins told the first day);
after 7 days without it the domain lapses, stops routing and joining, and the admins are told again
(``domain.lapsed``); a failing domain whose record is back is verified again. A lookup no resolver answered changes
nothing and is tried again the next hour.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace

from pyfly.container import service
from pyfly.logging import get_logger
from pyfly.scheduling import scheduled

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.identity.application.authentication import _in_unit
from baton_server.identity.application.outbound import DomainNames, RateLimiter, TxtLookup
from baton_server.identity.application.ports import (
    DomainStatus,
    MemberNotices,
    MemberRepository,
    OrganizationRepository,
    VerifiedDomain,
    VerifiedDomainRepository,
)
from baton_server.identity.application.sign_in_settings import reason_text, require_admin, require_sign_in_write
from baton_server.journal.application.api import AsOf, Journal
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import (
    Forbidden,
    NotFound,
    RateLimited,
    TransitionNotAllowed,
    Unavailable,
    ValidationFailed,
)
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.text import sanitize_inline
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.kernel.versions import require_version

DOMAINS_PER_ORGANIZATION = 50
LOOKUPS_PER_MINUTE = 1
CHECK_EVERY = dt.timedelta(hours=24)
LAPSE_AFTER = dt.timedelta(days=7)
_MINUTE = dt.timedelta(minutes=1)
REQUEST_ID = "job-domain-checks"

_log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class DomainView:
    """A domain with the TXT record that proves it (``VerifiedDomain``)."""

    domain: VerifiedDomain
    record_name: str
    record_value: str


@dataclass(frozen=True, slots=True)
class DomainCheck:
    """What ``prepare_verify`` read: the domain to look up and the name to look up."""

    domain_id: uuid.UUID
    name: str


def checked(domain: VerifiedDomain, found: bool, now: dt.datetime) -> tuple[VerifiedDomain, str | None]:
    """The domain after a daily lookup that found the record or not, and the entry it journals (None: none). A
    pending or lapsed domain is not changed by the job: only ``verifyDomain`` verifies."""
    if domain.status is DomainStatus.VERIFIED and not found:
        return replace(domain, status=DomainStatus.FAILING, failing_since=now), "domain.failing"
    if domain.status is DomainStatus.FAILING and found:
        return replace(domain, status=DomainStatus.VERIFIED, failing_since=None), "domain.verified"
    if (
        domain.status is DomainStatus.FAILING
        and not found
        and domain.failing_since is not None
        and now - domain.failing_since >= LAPSE_AFTER
    ):
        return replace(domain, status=DomainStatus.LAPSED, failing_since=None), "domain.lapsed"
    return domain, None


def _notice(entry: str, domain: VerifiedDomain) -> str | None:
    name = sanitize_inline(domain.domain)
    if entry == "domain.failing":
        if domain.failing_since is None:
            return None
        until = domain.failing_since + LAPSE_AFTER
        return (
            f"baton no longer finds the TXT record of {name}. Publish it again by {until:%b} {until.day}, or the "
            "domain stops routing sign-ins and joining."
        )
    if entry == "domain.lapsed":
        return f"{name} lapsed after 7 days without its TXT record: it no longer routes sign-ins or lets people join."
    return None


@service
class VerifiedDomainService:
    def __init__(
        self,
        domains: VerifiedDomainRepository,
        names: DomainNames,
        members: MemberRepository,
        notices: MemberNotices,
        limiter: RateLimiter,
        journal: Journal,
        clock: DatabaseClock,
    ) -> None:
        self._domains = domains
        self._names = names
        self._members = members
        self._notices = notices
        self._limiter = limiter
        self._journal = journal
        self._clock = clock

    def view(self, domain: VerifiedDomain) -> DomainView:
        name, value = self._names.record(domain.domain, domain.challenge)
        return DomainView(domain, name, value)

    async def _record(self, principal: Principal, events: Sequence[EntryDraft]) -> None:
        await self._journal.record(
            principal.org_id, ChainRef.organization(principal.org_id), events, principal.attribution()
        )

    async def _live(self, org_id: uuid.UUID, domain_id: uuid.UUID) -> VerifiedDomain:
        found = await self._domains.get(org_id, domain_id)
        if found is None or found.removed_at is not None:
            raise NotFound("domain")
        return found

    # -- reads ---------------------------------------------------------------------------------------------------

    async def list(self, principal: Principal, page: PageRequest, *, moment: AsOf | None = None) -> Page[DomainView]:
        require_admin(principal)
        found = await self._domains.list(principal.org_id, page, moment=moment)
        return Page([self.view(domain) for domain in found.items], found.next_cursor)

    async def first(self, org_id: uuid.UUID, *, moment: AsOf | None = None) -> list[DomainView]:
        """The settings page's domains: the first ``DOMAINS_PER_ORGANIZATION`` by domain."""
        found = await self._domains.list(org_id, PageRequest(limit=DOMAINS_PER_ORGANIZATION), moment=moment)
        return [self.view(domain) for domain in found.items]

    # -- writes --------------------------------------------------------------------------------------------------

    async def add(self, principal: Principal, *, domain: str, join: bool, reason: str) -> DomainView:
        now = await self._clock.now()
        require_sign_in_write(principal, now)
        texts = reason_text(principal, reason)
        form = self._names.claimable(domain)
        claimed = await self._domains.list(principal.org_id, PageRequest(limit=DOMAINS_PER_ORGANIZATION))
        if len(claimed.items) >= DOMAINS_PER_ORGANIZATION:
            raise TransitionNotAllowed("domain", "claimed", "add", [f"remove one of the {DOMAINS_PER_ORGANIZATION}"])
        added = VerifiedDomain(
            org_id=principal.org_id, id=uuid7(), domain=form, challenge=self._names.new_challenge(), join=join
        )
        await self._domains.add(added)
        await self._record(
            principal, [EntryDraft("domain.added", "domain", added.id, {"domain": form, "join": join}, texts)]
        )
        return self.view(await self._live(principal.org_id, added.id))

    async def update(
        self, principal: Principal, domain_id: uuid.UUID, *, based_on: int | None, join: bool, reason: str
    ) -> DomainView:
        now = await self._clock.now()
        require_sign_in_write(principal, now)
        texts = reason_text(principal, reason)
        current = await self._live(principal.org_id, domain_id)
        version = require_version(current.version, based_on)
        changed = replace(current, join=join, version=version)
        await self._domains.save(changed, current.version)
        await self._record(
            principal,
            [EntryDraft("domain.changed", "domain", domain_id, {"domain": current.domain, "join": join}, texts)],
        )
        return self.view(await self._live(principal.org_id, domain_id))

    async def remove(self, principal: Principal, domain_id: uuid.UUID, *, reason: str) -> None:
        """The domain stops routing and joining at once; its record is kept, marked removed."""
        now = await self._clock.now()
        require_sign_in_write(principal, now)
        texts = reason_text(principal, reason)
        current = await self._live(principal.org_id, domain_id)
        removed = replace(current, removed_at=now, join=False, version=current.version + 1)
        await self._domains.save(removed, current.version)
        await self._record(
            principal, [EntryDraft("domain.removed", "domain", domain_id, {"domain": current.domain}, texts)]
        )

    async def prepare_verify(self, principal: Principal, domain_id: uuid.UUID) -> DomainCheck:
        """Read only: an admin from the console, the domain, and the minute's one lookup."""
        _require_console_admin(principal)
        current = await self._live(principal.org_id, domain_id)
        wait = await self._limiter.allow(f"domain-lookup:{domain_id}", limit=LOOKUPS_PER_MINUTE, per=_MINUTE)
        if wait is not None:
            raise RateLimited(wait, detail="A domain is looked up at most once a minute; try again later.")
        name, _ = self._names.record(current.domain, current.challenge)
        return DomainCheck(domain_id, name)

    async def verify(self, principal: Principal, domain_id: uuid.UUID, records: tuple[str, ...] | None) -> DomainView:
        """The lookup's outcome: found, verified (``domain.verified``); not found, 422 ``domain-unverified`` naming
        what was looked up; verified by another organization, 409 ``domain-taken``; no resolver answered, 503."""
        _require_console_admin(principal)
        current = await self._live(principal.org_id, domain_id)
        name, _ = self._names.record(current.domain, current.challenge)
        if records is None:
            raise Unavailable("No DNS resolver answered; try again in a minute.", retry_after_seconds=60)
        await self._domains.record_check(principal.org_id, domain_id)
        if not self._names.found(records, current.challenge):
            raise ValidationFailed(
                f"baton looked up the TXT records of {name} and found no baton-domain-verification value.",
                errors=[("/domain", f"no TXT record at {name}")],
                slug=ProblemType.DOMAIN_UNVERIFIED,
            )
        if current.status is not DomainStatus.VERIFIED:
            now = await self._clock.now()
            verified = replace(
                current, status=DomainStatus.VERIFIED, verified_at=now, failing_since=None, version=current.version + 1
            )
            await self._domains.save(verified, current.version)
            await self._record(
                principal, [EntryDraft("domain.verified", "domain", domain_id, {"domain": current.domain})]
            )
        return self.view(await self._live(principal.org_id, domain_id))

    # -- the daily check -----------------------------------------------------------------------------------------

    async def due(self, org_id: uuid.UUID) -> Sequence[VerifiedDomain]:
        """The domains not looked up for 24 hours; pending and lapsed ones are marked looked up without a lookup."""
        now = await self._clock.now()
        found = await self._domains.due(org_id, now - CHECK_EVERY)
        wanted: list[VerifiedDomain] = []
        for domain in found:
            if domain.status in (DomainStatus.VERIFIED, DomainStatus.FAILING):
                wanted.append(domain)
            else:
                await self._domains.record_check(org_id, domain.id)
        return wanted

    async def apply_check(self, org_id: uuid.UUID, domain_id: uuid.UUID, records: tuple[str, ...]) -> str | None:
        """One domain's daily outcome, against its row as it is now; answers the entry journaled, if any."""
        current = await self._domains.get(org_id, domain_id)
        if current is None or current.removed_at is not None:
            return None
        await self._domains.record_check(org_id, domain_id)
        now = await self._clock.now()
        after, entry = checked(current, self._names.found(records, current.challenge), now)
        if entry is None:
            return None
        await self._domains.save(replace(after, version=current.version + 1), current.version)
        await self._journal.record(
            org_id,
            ChainRef.organization(org_id),
            [EntryDraft(entry, "domain", domain_id, {"domain": current.domain})],
            Attribution.system(org_id),
        )
        summary = _notice(entry, after)
        if summary is not None:
            await self._notices.tell(
                org_id,
                await self._members.active_admin_ids(org_id),
                summary=summary,
                ref_type="domain",
                ref_id=encode("dom", domain_id),
            )
        return entry


def _require_console_admin(principal: Principal) -> None:
    require_admin(principal)
    if principal.console_session_id is None or principal.agent_id is not None:
        raise Forbidden("Verify a domain from the console.")


@service
class DomainChecks:
    def __init__(
        self,
        organizations: OrganizationRepository,
        domains: VerifiedDomainService,
        names: DomainNames,
        lookup: TxtLookup,
    ) -> None:
        self._organizations = organizations
        self._domains = domains
        self._names = names
        self._lookup = lookup

    @scheduled(cron="41 * * * *", lock="baton.domain-checks", lock_ttl=dt.timedelta(minutes=50))
    async def run(self) -> int:
        """Look up every organization's due domains; answers how many entries were journaled."""
        organizations = await _in_unit(
            TransactionSettings.resolver(REQUEST_ID), self._organizations.list_ids, read_only=True
        )
        written = 0
        for org_id in organizations:
            try:
                written += await self.check(org_id)
            except Exception:
                _log.exception("domain checks failed", org_id=str(org_id))
        return written

    async def check(self, org_id: uuid.UUID) -> int:
        settings = TransactionSettings.system(org_id, REQUEST_ID)
        due = await _in_unit(settings, lambda: self._domains.due(org_id))
        written = 0
        for domain in due:
            name, _ = self._names.record(domain.domain, domain.challenge)
            records = await self._lookup.txt(name)
            if records is None:
                continue

            async def apply(domain_id: uuid.UUID = domain.id, found: tuple[str, ...] = records) -> str | None:
                return await self._domains.apply_check(org_id, domain_id, found)

            entry = await _in_unit(settings, apply)
            written += entry is not None
        return written
