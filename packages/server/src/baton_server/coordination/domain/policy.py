"""The coordination values of a project's effective policy (R8.1) and the limits of claims.md."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from enum import StrEnum

from baton_protocol.paths import Pattern, parse_pattern
from baton_server.coordination.domain.claims import Mode

MAX_PATTERNS = 100
MAX_PATHS_PER_CHECK = 10_000
MAX_WAITERS = 50
MIN_WAIT = dt.timedelta(minutes=1)
MAX_WAIT = dt.timedelta(hours=8)
DEFAULT_WAIT = dt.timedelta(minutes=30)
BREAK_REASON = (10, 500)
MAX_HOLD_WARNING = dt.timedelta(minutes=10)
# A work item lock is renewed only once it would gain more than this (P4), and its holder hears an hour ahead.
RENEW_MARGIN = dt.timedelta(minutes=5)
LOCK_EXPIRING_NOTICE = dt.timedelta(hours=1)

DEFAULT_EXEMPT = (
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "uv.lock", "poetry.lock", "Pipfile.lock", "Cargo.lock",
    "go.sum", "composer.lock", "Gemfile.lock", "**/node_modules/**", "**/dist/**", "**/build/**", "**/.venv/**",
    "**/__pycache__/**", "**/*.min.js", "**/*.map",
)  # fmt: skip
"""The default exempt list of a new project (R8.6, OQ-19)."""
DEFAULT_CONNECTOR_LEASE = dt.timedelta(minutes=60)


class Enforcement(StrEnum):
    ADVISE = "advise"
    ENFORCE = "enforce"


@dataclass(frozen=True, slots=True)
class CoordinationPolicy:
    lease_time: dt.timedelta = dt.timedelta(minutes=10)
    max_hold: dt.timedelta = dt.timedelta(hours=8)
    lock_time: dt.timedelta = dt.timedelta(hours=8)
    connector_claim_lease: dt.timedelta = DEFAULT_CONNECTOR_LEASE
    enforcement: Enforcement = Enforcement.ADVISE
    case_sensitive: bool = False
    exempt_paths: tuple[str, ...] = DEFAULT_EXEMPT
    shared_paths: tuple[str, ...] = ()
    auto_mode: Mode = Mode.EXCLUSIVE
    auto_claim: bool = True
    fail_closed: bool = False
    kinds_needing_claims: tuple[str, ...] = ("path", "item", "named", "doc", "doc_part")
    policy_version: int = 1

    def exempt(self) -> tuple[Pattern, ...]:
        return tuple(parse_pattern(pattern, case_sensitive=self.case_sensitive) for pattern in self.exempt_paths)

    def shared(self) -> tuple[Pattern, ...]:
        return tuple(parse_pattern(pattern, case_sensitive=self.case_sensitive) for pattern in self.shared_paths)
