"""The form verified domains are kept and compared in, and their TXT challenge (ADR 0049 decision 14, R61.5).

A domain an admin adds is normalized once: NFC, then IDNA 2008 with the UTS 46 mapping, non-transitional (``ß`` and
``ς`` stay themselves), to a lowercase A-label (``xn--…``). Every comparison, routing and joining included, uses that
form; ``identity.domain.joining.email_domain`` gives an email's domain the same form for lowercase input and refuses
to conflate anything else. A claimed domain must also be registrable under a public suffix (``suffixes``): never a
suffix itself.

The challenge is the TXT record ``_baton-challenge.<domain>`` with the value ``baton-domain-verification=<43 base62
characters>``, about 256 random bits drawn anew for each organization and domain.
"""

from __future__ import annotations

import re
import secrets
import string
import unicodedata

import idna
from pyfly.container import component

from baton_server.identity.adapters.dns.suffixes import PublicSuffixes, vendored
from baton_server.identity.application.outbound import DomainNames
from baton_server.shared.kernel.errors import ValidationFailed

CHALLENGE_LABEL = "_baton-challenge"
CHALLENGE_PREFIX = "baton-domain-verification="
CHALLENGE_LENGTH = 43
_BASE62 = string.digits + string.ascii_letters
_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_CHALLENGE = re.compile(r"^[0-9A-Za-z]{43}$")


def _refused(reason: str) -> ValidationFailed:
    return ValidationFailed("A domain is a name such as acme.example.", errors=[("/domain", reason)])


def domain_form(value: str) -> str:
    """The kept form of a domain an admin typed (422 ``/domain`` when it is not a domain name)."""
    text = unicodedata.normalize("NFC", value.strip()).rstrip(".")
    if not text or len(text) > 253 or "@" in text or "/" in text or ":" in text:
        raise _refused("format")
    try:
        form = idna.encode(text, uts46=True, transitional=False).decode("ascii").lower()
    except (idna.IDNAError, UnicodeError):
        raise _refused("not an internationalized domain name") from None
    labels = form.split(".")
    if len(labels) < 2 or len(form) > 253 or not all(_LABEL.fullmatch(label) for label in labels):
        raise _refused("format")
    if labels[-1].isdigit():
        raise _refused("an address, not a name")
    return form


def challenge_name(domain: str) -> str:
    return f"{CHALLENGE_LABEL}.{domain}"


def new_challenge() -> str:
    """43 base62 characters: log2(62) x 43 is about 256 bits."""
    return "".join(secrets.choice(_BASE62) for _ in range(CHALLENGE_LENGTH))


def challenge_value(challenge: str) -> str:
    if not _CHALLENGE.fullmatch(challenge):
        raise ValueError("a challenge is 43 base62 characters")
    return CHALLENGE_PREFIX + challenge


def challenge_found(records: tuple[str, ...], challenge: str) -> bool:
    """Whether one TXT record of the challenge name is exactly the value (surrounding spaces ignored)."""
    expected = challenge_value(challenge)
    return any(record.strip() == expected for record in records)


@component
class VendoredDomainNames(DomainNames):
    """``DomainNames`` with the vendored public suffix list (D361)."""

    def __init__(self, suffixes: PublicSuffixes | None = None) -> None:
        self._suffixes = suffixes

    def claimable(self, typed: str) -> str:
        form = domain_form(typed)
        suffixes = self._suffixes if self._suffixes is not None else vendored()
        if not suffixes.registrable(form):
            raise ValidationFailed(
                "A public suffix such as co.uk or github.io cannot be claimed; claim a name registered under it.",
                errors=[("/domain", "a public suffix")],
            )
        return form

    def new_challenge(self) -> str:
        return new_challenge()

    def record(self, domain: str, challenge: str) -> tuple[str, str]:
        return challenge_name(domain), challenge_value(challenge)

    def found(self, records: tuple[str, ...], challenge: str) -> bool:
        return challenge_found(records, challenge)
