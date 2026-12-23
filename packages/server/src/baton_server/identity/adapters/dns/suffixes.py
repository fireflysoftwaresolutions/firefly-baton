"""The public suffix list a claimed domain is checked against (ADR 0049 decision 14, D361).

``public_suffix_list.dat`` beside this module is a copy of Mozilla's Public Suffix List, vendored as published at
https://publicsuffix.org/list/public_suffix_list.dat (MPL 2.0, its header kept). Both of its sections count: the
ICANN suffixes (``co.uk``) and the private ones (``github.io``), so an organization can neither claim a suffix
under which strangers register names nor route every address under it to its provider. A claimed domain must be a
registrable name: not a suffix itself, with at least one label under one.

The list changes every week. Its ``// VERSION:`` header says when the copy was published; a copy older than
``MAX_AGE`` (90 days) is stale: the server logs a warning when it loads one, and the unit suite fails on it, so a
release never ships an old list. Refresh it with::

    curl -fsSo packages/server/src/baton_server/identity/adapters/dns/public_suffix_list.dat \
        https://publicsuffix.org/list/public_suffix_list.dat

Rules are matched as the list's algorithm says (https://publicsuffix.org/list/): the longest matching rule wins, a
``*.`` rule matches one label, a ``!`` exception rule makes its parent the suffix, and a name no rule matches has its
last label as its suffix. Rules are kept in the form domains are kept in (lowercase IDNA A-labels), so the check
compares like with like.
"""

from __future__ import annotations

import datetime as dt
import functools
import re
from dataclasses import dataclass
from pathlib import Path

import idna
from pyfly.logging import get_logger

LIST_FILE = Path(__file__).with_name("public_suffix_list.dat")
MAX_AGE = dt.timedelta(days=90)
_VERSION = re.compile(r"^// VERSION: (\d{4}-\d{2}-\d{2})_(\d{2})-(\d{2})-(\d{2})_UTC$")

_log = get_logger(__name__)


def _a_label(rule: str) -> str | None:
    """A rule's labels as lowercase A-labels; None for a rule neither IDNA 2008 nor IDNA 2003 can encode."""
    try:
        return idna.encode(rule, uts46=True, transitional=False).decode("ascii").lower()
    except (idna.IDNAError, UnicodeError):
        pass
    try:
        return rule.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return None


@dataclass(frozen=True, slots=True)
class PublicSuffixes:
    """The parsed list: exact rules, the parents of wildcard rules, the exception rules, and the copy's date."""

    rules: frozenset[str]
    wildcards: frozenset[str]
    exceptions: frozenset[str]
    published_at: dt.datetime | None

    @classmethod
    def parse(cls, text: str) -> PublicSuffixes:
        rules: set[str] = set()
        wildcards: set[str] = set()
        exceptions: set[str] = set()
        published_at = None
        for line in text.splitlines():
            stripped = line.strip()
            version = _VERSION.match(stripped)
            if version is not None and published_at is None:
                day, hour, minute, second = version.groups()
                published_at = dt.datetime.fromisoformat(f"{day}T{hour}:{minute}:{second}+00:00")
                continue
            if not stripped or stripped.startswith("//"):
                continue
            rule = stripped.split()[0]
            if rule.startswith("!"):
                target, name = exceptions, rule[1:]
            elif rule.startswith("*."):
                target, name = wildcards, rule[2:]
            else:
                target, name = rules, rule
            encoded = _a_label(name)
            if encoded:
                target.add(encoded)
        return cls(frozenset(rules), frozenset(wildcards), frozenset(exceptions), published_at)

    def suffix_labels(self, domain: str) -> int:
        """How many of ``domain``'s last labels are its public suffix (``domain`` lowercase A-labels)."""
        labels = domain.split(".")
        for index in range(len(labels)):
            name = ".".join(labels[index:])
            if name in self.exceptions:
                return len(labels) - index - 1
            if name in self.rules:
                return len(labels) - index
            if index + 1 < len(labels) and ".".join(labels[index + 1 :]) in self.wildcards:
                return len(labels) - index
        return 1

    def registrable(self, domain: str) -> bool:
        """Whether ``domain`` has at least one label under its public suffix (it is not a suffix itself)."""
        return self.suffix_labels(domain) < len(domain.split("."))

    def age(self, now: dt.datetime) -> dt.timedelta | None:
        return now - self.published_at if self.published_at is not None else None

    def stale(self, now: dt.datetime) -> bool:
        """A copy whose date is unknown or older than ``MAX_AGE``."""
        age = self.age(now)
        return age is None or age > MAX_AGE


@functools.cache
def vendored() -> PublicSuffixes:
    """The vendored copy, parsed once per process; a stale one is logged at the first load."""
    suffixes = PublicSuffixes.parse(LIST_FILE.read_text(encoding="utf-8"))
    if suffixes.stale(dt.datetime.now(dt.UTC)):
        published = suffixes.published_at.isoformat() if suffixes.published_at is not None else "unknown"
        _log.warning("the vendored public suffix list is older than 90 days", published_at=published)
    return suffixes
