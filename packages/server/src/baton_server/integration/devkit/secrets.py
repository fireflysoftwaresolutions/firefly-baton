"""Secret redaction for what an import batch carries (R32.10, C-MG-03): the server's second scan.

The rules follow the high-confidence rules of gitleaks, the scanner this repository's pre-commit configuration runs,
for the credentials a developer's notes and agents' text are likely to hold. A match becomes
``[redacted:<rule>]``; a text already redacted is never matched again, so redacting twice changes nothing. The
importer ran these rules before sending (``baton_import.secrets``); the server runs them again, so a record that
reached it unredacted is stored redacted all the same. ``markers`` counts, rule by rule, what the importer already
redacted, so the report counts and names both. The contract tests check that both rule sets stay the same.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

# (rule id, pattern). Each runs in linear time: bounded quantifiers, no nested repetition.
RULES: tuple[tuple[str, str], ...] = (
    (
        "private-key",
        r"-----BEGIN[ A-Z0-9_-]{0,100}PRIVATE KEY(?: BLOCK)?-----"
        r"[\s\S]{1,8192}?-----END[ A-Z0-9_-]{0,100}PRIVATE KEY(?: BLOCK)?-----",
    ),
    ("aws-access-token", r"\b(?:A3T[A-Z0-9]|AKIA|ASIA|ABIA|ACCA)[A-Z2-7]{16}\b"),
    ("github-pat", r"\bghp_[0-9A-Za-z]{36}\b"),
    ("github-fine-grained-pat", r"\bgithub_pat_[0-9A-Za-z_]{82}\b"),
    ("github-oauth", r"\bgho_[0-9A-Za-z]{36}\b"),
    ("github-app-token", r"\b(?:ghu|ghs)_[0-9A-Za-z]{36}\b"),
    ("gitlab-pat", r"\bglpat-[0-9A-Za-z_-]{20}\b"),
    ("slack-token", r"\bxox[abposr]-[0-9A-Za-z-]{10,250}"),
    ("stripe-access-token", r"\b(?:sk|rk)_(?:test|live|prod)_[0-9A-Za-z]{10,99}\b"),
    ("gcp-api-key", r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ("anthropic-api-key", r"\bsk-ant-(?:api|admin)\d{2}-[0-9A-Za-z_-]{80,120}"),
    ("openai-api-key", r"\bsk-(?:proj|svcacct|admin)-[0-9A-Za-z_-]{20,200}"),
    ("jwt", r"\beyJ[0-9A-Za-z_-]{10,2000}\.eyJ[0-9A-Za-z_-]{10,4000}\.[0-9A-Za-z_-]{10,1000}"),
    ("baton-token", r"\bbtn_[a-z]{2,12}_[0-9A-Za-z]{20,200}"),
    (
        "generic-api-key",
        r"(?i)\b(?:api[_-]?key|secret|token|passw(?:or)?d|client[_-]?secret|access[_-]?key)[\w.-]{0,20}"
        r"[ \t]{0,5}[:=][ \t]{0,5}[\"']?(?!\[redacted)(?P<value>[0-9A-Za-z+_.=-]{16,200})[\"']?",
    ),
)
_COMPILED = tuple((rule, re.compile(pattern)) for rule, pattern in RULES)
# gitleaks' generic rule keeps a match only when the value looks random; names such as ``token-budget-default``
# do not.
GENERIC_MIN_ENTROPY = 3.5


def entropy(value: str) -> float:
    """Shannon entropy in bits per character."""
    counts = Counter(value)
    return -sum(n / len(value) * math.log2(n / len(value)) for n in counts.values())


def _random(match: re.Match[str]) -> bool:
    value = match.groupdict().get("value")
    if value is None:
        return True
    has_digit = any(c.isdigit() for c in value)
    has_letter = any(c.isalpha() for c in value)
    return has_digit and has_letter and entropy(value) >= GENERIC_MIN_ENTROPY


@dataclass
class Redactor:
    """Redacts text and counts what it found per rule."""

    found: Counter[str] = field(default_factory=Counter[str])

    @property
    def total(self) -> int:
        return sum(self.found.values())

    def text(self, value: str) -> str:
        for rule, pattern in _COMPILED:
            marker = f"[redacted:{rule}]"

            def replace(match: re.Match[str], marker: str = marker, rule: str = rule) -> str:
                if not _random(match):
                    return match.group(0)
                self.found[rule] += 1
                if match.groupdict().get("value") is None:
                    return marker
                start, end = match.span("value")
                whole, offset = match.group(0), match.start()
                return whole[: start - offset] + marker + whole[end - offset :]

            value = pattern.sub(replace, value)
        return value

    def value(self, value: Any) -> Any:
        """Every string inside a JSON value, keys aside."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, Mapping):
            return {key: self.value(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.value(item) for item in value]
        return value


_MARKER = re.compile(r"\[redacted:([a-z0-9-]{1,40})\]")


def markers(value: Any, found: Counter[str] | None = None) -> Counter[str]:
    """The redactions the importer made in a JSON value, keys aside, by the rule each marker names."""
    found = Counter[str]() if found is None else found
    if isinstance(value, str):
        found.update(_MARKER.findall(value))
    elif isinstance(value, Mapping):
        for item in value.values():
            markers(item, found)
    elif isinstance(value, list):
        for item in value:
            markers(item, found)
    return found


def findings(value: str) -> Iterator[str]:
    """The rule of each secret in ``value``, without changing it."""
    for rule, pattern in _COMPILED:
        for match in pattern.finditer(value):
            if _random(match):
                yield rule
