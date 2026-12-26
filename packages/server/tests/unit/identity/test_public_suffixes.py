"""A claimed domain is a name registrable under a public suffix, never a suffix itself, by the vendored copy of
Mozilla's list (ADR 0049 decision 14, D361); the copy is at most 90 days old; and the daily lookup moves a verified
domain to failing, back, and to lapsed after 7 days (EC-132)."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from baton_server.identity.adapters.dns.names import VendoredDomainNames
from baton_server.identity.adapters.dns.suffixes import MAX_AGE, PublicSuffixes, vendored
from baton_server.identity.application.domains import checked
from baton_server.identity.application.ports import DomainStatus, VerifiedDomain
from baton_server.shared.kernel.errors import ValidationFailed

LIST = """// VERSION: 2026-12-21_22-43-41_UTC
// ===BEGIN ICANN DOMAINS===
uk
co.uk
// ck : a wildcard with an exception
*.ck
!www.ck
// jp
jp
*.kawasaki.jp
!city.kawasaki.jp
рф
// ===BEGIN PRIVATE DOMAINS===
github.io
"""
PUBLISHED = dt.datetime(2026, 12, 21, 22, 43, 41, tzinfo=dt.UTC)


@pytest.mark.parametrize(
    ("domain", "registrable"),
    [
        ("acme.example", True),  # no rule: the last label is the suffix
        ("example", False),
        ("co.uk", False),
        ("acme.co.uk", True),
        ("eu.acme.co.uk", True),
        ("github.io", False),  # a private suffix counts as one
        ("acme.github.io", True),
        ("acme.ck", False),  # *.ck: every name under ck is a suffix
        ("www.ck", True),  # !www.ck: the exception's parent is the suffix
        ("test.kawasaki.jp", False),
        ("city.kawasaki.jp", True),
        ("xn--p1ai", False),  # рф, kept as its A-label
        ("xn--80ak6aa92e.xn--p1ai", True),
    ],
)
def test_a_name_is_registrable_only_below_its_public_suffix(domain: str, registrable: bool) -> None:
    assert PublicSuffixes.parse(LIST).registrable(domain) is registrable


def test_the_copy_is_stale_after_90_days_or_without_a_date() -> None:
    suffixes = PublicSuffixes.parse(LIST)

    assert suffixes.published_at == PUBLISHED
    assert suffixes.stale(PUBLISHED + MAX_AGE) is False
    assert suffixes.stale(PUBLISHED + MAX_AGE + dt.timedelta(seconds=1)) is True
    assert PublicSuffixes.parse("co.uk\n").stale(PUBLISHED) is True


def test_the_vendored_list_is_at_most_90_days_old() -> None:
    """The update check: this fails once the copy beside suffixes.py is older than 90 days; refresh it from
    https://publicsuffix.org/list/public_suffix_list.dat (the command is in suffixes.py)."""
    suffixes = vendored()

    assert suffixes.published_at is not None
    assert not suffixes.stale(dt.datetime.now(dt.UTC)), f"the public suffix list is from {suffixes.published_at}"
    assert {"co.uk", "github.io"} <= suffixes.rules


@pytest.mark.parametrize("typed", ["co.uk", "GitHub.io", "test.kawasaki.jp", "acme.ck"])
def test_a_public_suffix_cannot_be_claimed(typed: str) -> None:
    names = VendoredDomainNames(PublicSuffixes.parse(LIST))

    with pytest.raises(ValidationFailed) as refused:
        names.claimable(typed)

    assert refused.value.extensions["errors"] == [{"pointer": "/domain", "message": "a public suffix"}]


def test_a_claimed_domain_is_kept_as_its_lowercase_a_label() -> None:
    names = VendoredDomainNames(PublicSuffixes.parse(LIST))

    assert names.claimable("Acme.Co.UK") == "acme.co.uk"
    assert names.claimable("пример.рф") == "xn--e1afmkfd.xn--p1ai"


NOW = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)


def domain(status: DomainStatus, failing_since: dt.datetime | None = None) -> VerifiedDomain:
    return VerifiedDomain(
        org_id=uuid.uuid4(),
        id=uuid.uuid4(),
        domain="acme.example",
        challenge="a" * 43,
        status=status,
        failing_since=failing_since,
    )


def test_a_verified_domain_whose_record_is_gone_is_failing_from_now() -> None:
    after, entry = checked(domain(DomainStatus.VERIFIED), False, NOW)

    assert (after.status, after.failing_since, entry) == (DomainStatus.FAILING, NOW, "domain.failing")


def test_a_failing_domain_whose_record_is_back_is_verified_again() -> None:
    after, entry = checked(domain(DomainStatus.FAILING, NOW - dt.timedelta(days=3)), True, NOW)

    assert (after.status, after.failing_since, entry) == (DomainStatus.VERIFIED, None, "domain.verified")


def test_a_failing_domain_lapses_after_7_days_without_its_record() -> None:
    six_days = checked(domain(DomainStatus.FAILING, NOW - dt.timedelta(days=7) + dt.timedelta(seconds=1)), False, NOW)
    seven_days = checked(domain(DomainStatus.FAILING, NOW - dt.timedelta(days=7)), False, NOW)

    assert (six_days[0].status, six_days[1]) == (DomainStatus.FAILING, None)
    assert (seven_days[0].status, seven_days[0].failing_since, seven_days[1]) == (
        DomainStatus.LAPSED,
        None,
        "domain.lapsed",
    )


@pytest.mark.parametrize("status", [DomainStatus.PENDING, DomainStatus.LAPSED])
def test_the_daily_lookup_never_verifies_a_pending_or_lapsed_domain(status: DomainStatus) -> None:
    before = domain(status)

    assert checked(before, True, NOW) == (before, None)
