"""Problem type slugs of the REST API (contracts/openapi.yaml, ``ProblemType``; RFC 9457)."""

from __future__ import annotations

from enum import StrEnum

PROBLEM_BASE = "https://baton.firefly.dev/problems/"


class ProblemType(StrEnum):
    BAD_REQUEST = "bad-request"
    UNAUTHORIZED = "unauthorized"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not-found"
    VALIDATION = "validation"
    INVALID_PATH = "invalid-path"
    INVALID_PATTERN = "invalid-pattern"
    TOO_MANY_PATTERNS = "too-many-patterns"
    TOO_MANY_PATHS = "too-many-paths"
    CLAIM_CONFLICT = "claim-conflict"
    QUEUE_FULL = "queue-full"
    CLAIM_NO_LONGER_HELD = "claim-no-longer-held"
    CONFIRMATION_REQUIRED = "confirmation-required"
    TRANSITION_NOT_ALLOWED = "transition-not-allowed"
    STALE_VERSION = "stale-version"
    PRECONDITION_REQUIRED = "precondition-required"
    IDEMPOTENCY_KEY_REUSE = "idempotency-key-reuse"
    REASON_REQUIRED = "reason-required"
    CRITERIA_UNCHECKED = "criteria-unchecked"
    DEPENDENCY_CYCLE = "dependency-cycle"
    CHILDREN_OPEN = "children-open"
    ITEM_LOCKED = "item-locked"
    SELF_APPROVAL = "self-approval"
    ARCHIVED_PROJECT = "archived-project"
    ROOT_CLAIM_NEEDS_MAINTAINER = "root-claim-needs-maintainer"
    CARRIED_ELSEWHERE = "carried-elsewhere"
    ALREADY_ACCEPTED = "already-accepted"
    SURFACE_DISABLED = "surface-disabled"
    SESSION_REQUIRED = "session-required"
    RATE_LIMITED = "rate-limited"
    UNAVAILABLE = "unavailable"
    FAIL_CLOSED = "fail-closed"
    IMPORT_CHAIN_BROKEN = "import-chain-broken"
    LEGAL_HOLD = "legal-hold"
    TOKEN_EXPIRED = "token-expired"  # noqa: S105 (a problem slug)
    TOKEN_REVOKED = "token-revoked"  # noqa: S105 (a problem slug)
    DEVICE_REVOKED = "device-revoked"
    MEMBERSHIP_INACTIVE = "membership-inactive"
    BINDING_OVERLAP = "binding-overlap"
    AUTHORIZATION_PENDING = "authorization-pending"
    SLOW_DOWN = "slow-down"
    EXPIRED_TOKEN = "expired-token"  # noqa: S105 (a problem slug)
    ACCESS_DENIED = "access-denied"
    INSUFFICIENT_SCOPE = "insufficient-scope"
    SELECTION_CHANGED = "selection-changed"
    SESSION_NOT_ELIGIBLE = "session-not-eligible"
    RECENT_SIGN_IN_REQUIRED = "recent-sign-in-required"
    CREDENTIALS_IN_ADDRESS = "credentials-in-address"
    ALIAS_CONFLICT = "alias-conflict"
    SCHEMA_VERSION_UNKNOWN = "schema-version-unknown"
    SCHEMA_WITHDRAWN = "schema-withdrawn"
    SCHEMA_TOO_EXPENSIVE = "schema-too-expensive"
    ITEM_TYPE_TAKEN = "item-type-taken"
    CITATION_REQUIRED = "citation-required"
    ENTRY_CRITERIA_UNMET = "entry-criteria-unmet"
    EXIT_CRITERIA_UNMET = "exit-criteria-unmet"
    CAPABILITY_MISSING = "capability-missing"
    AS_OF_IN_FUTURE = "as-of-in-future"
    AS_OF_BEFORE_RETENTION = "as-of-before-retention"
    AS_OF_ON_WRITE = "as-of-on-write"
    VERIFICATION_RUNNING = "verification-running"
    SESSION_ENDED = "session-ended"
    PERSON_REQUIRED = "person-required"
    WORK_IN_PROGRESS = "work-in-progress"
    WORK_IN_FLIGHT = "work-in-flight"
    LAST_LEAD = "last-lead"
    PERSON_CONFIRMATION_REQUIRED = "person-confirmation-required"
    PROVIDER_REQUIRED = "provider-required"
    SECOND_FACTOR_REQUIRED = "second-factor-required"
    DOMAIN_TAKEN = "domain-taken"
    DOMAIN_UNVERIFIED = "domain-unverified"
    IMPORT_OPEN = "import-open"
    LINK_REQUIRED = "link-required"
    ALREADY_MEMBER = "already-member"
    INVITATION_OPEN = "invitation-open"
    RUN_IN_ANOTHER_PROJECT = "run-in-another-project"


def problem_type_uri(slug: str) -> str:
    """``https://baton.firefly.dev/problems/<slug>`` for a known slug; raises ``ValueError`` otherwise."""
    return PROBLEM_BASE + ProblemType(slug).value


__all__ = ["PROBLEM_BASE", "ProblemType", "problem_type_uri"]
