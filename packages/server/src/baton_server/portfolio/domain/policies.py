"""Project policy (R8.1, R8.2): organization defaults, project overrides, versions with a reason.

The organization's defaults are one complete document; a project stores only the keys it overrides, and its
effective policy is the defaults with those keys replaced. Each change is a new version. Before an organization
stores defaults of its own, the built-in values of R8.1 are its version 1; before a project stores an override,
"no overrides" is its version 1, so the first stored revision of either is version 2.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final, cast

from baton_protocol.paths import InvalidPatternError, parse_pattern
from baton_server.portfolio.domain.values import require_reason
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.events import DomainEvent, TextField
from baton_server.shared.kernel.versions import require_version

# Lockfiles and generated trees: never claimed automatically, never covered by a broader claim (R8.6, OQ-19).
DEFAULT_EXEMPT_PATHS: Final = (
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "uv.lock",
    "poetry.lock",
    "Pipfile.lock",
    "Cargo.lock",
    "go.sum",
    "composer.lock",
    "Gemfile.lock",
    "**/node_modules/**",
    "**/dist/**",
    "**/build/**",
    "**/.venv/**",
    "**/__pycache__/**",
    "**/*.min.js",
    "**/*.map",
)

ORGANIZATION_DEFAULTS: Final[Mapping[str, Any]] = {
    # Documents and their parts are coordinated as paths are (ADR 0056); datasets and activities are not.
    "kinds_needing_claims": ["path", "item", "named", "doc", "doc_part"],
    "enforcement": "advise",
    "store_quotes": True,
    "lease_minutes": 10,
    "max_hold_minutes": 480,
    "connector_claim_lease_minutes": 60,
    "wait_minutes": 30,
    "lock_hours": 8,
    "auto_claim": True,
    "auto_mode": "exclusive",
    "exempt_paths": list(DEFAULT_EXEMPT_PATHS),
    "shared_paths": [],
    "fail": "open",
    "fail_closed_contact": None,
    "handoff_window_hours": 16,
    "request_due_hours": 24,
    "path_case": "insensitive",
    "approvals": {"agent_approvals_for": [], "single_member_self_approval": True, "plan_approvers": "maintainers"},
}

type Check = Callable[[Any, str], Any]


def _fail(pointer: str, message: str) -> ValidationFailed:
    return ValidationFailed(f"{pointer.rsplit('/', 1)[-1]}: {message}.", errors=[(pointer, message)])


def _integer(low: int, high: int) -> Check:
    def check(value: Any, pointer: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise _fail(pointer, f"an integer from {low} to {high}")
        return value

    return check


def _choice(*allowed: str) -> Check:
    def check(value: Any, pointer: str) -> str:
        if value not in allowed:
            raise _fail(pointer, f"one of {', '.join(allowed)}")
        return cast("str", value)

    return check


def _boolean(value: Any, pointer: str) -> bool:
    if not isinstance(value, bool):
        raise _fail(pointer, "true or false")
    return value


def _patterns(value: Any, pointer: str) -> list[str]:
    if not isinstance(value, list) or len(cast("list[Any]", value)) > 200:
        raise _fail(pointer, "a list of at most 200 patterns")
    kept: list[str] = []
    for index, pattern in enumerate(cast("list[Any]", value)):
        where = f"{pointer}/{index}"
        if not isinstance(pattern, str) or not 1 <= len(pattern) <= 4096:
            raise _fail(where, "a pattern of 1 to 4096 characters")
        try:
            parse_pattern(pattern)
        except InvalidPatternError as error:
            raise _fail(where, str(error)) from error
        kept.append(pattern)
    return kept


def _kinds(value: Any, pointer: str) -> list[str]:
    allowed = ("path", "item", "named", "doc", "doc_part", "dataset", "activity")
    if not isinstance(value, list):
        raise _fail(pointer, "a list of resource kinds")
    kinds: list[str] = []
    for index, kind in enumerate(cast("list[Any]", value)):
        if kind not in allowed:
            raise _fail(f"{pointer}/{index}", f"one of {', '.join(allowed)}")
        if kind not in kinds:
            kinds.append(cast("str", kind))
    return kinds


def _contact(value: Any, pointer: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not 1 <= len(value) <= 200:
        raise _fail(pointer, "null or 1 to 200 characters")
    return value


def _approvals(value: Any, pointer: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _fail(pointer, "an object")
    approvals = cast("dict[str, Any]", value)
    expected = {"agent_approvals_for", "single_member_self_approval", "plan_approvers"}
    for key in approvals:
        if key not in expected:
            raise _fail(f"{pointer}/{key}", "not a policy value")
    for key in sorted(expected - approvals.keys()):
        raise _fail(f"{pointer}/{key}", "required")
    kinds = approvals["agent_approvals_for"]
    if not isinstance(kinds, list) or not all(
        isinstance(kind, str) and 1 <= len(kind) <= 60 for kind in cast("list[Any]", kinds)
    ):
        raise _fail(f"{pointer}/agent_approvals_for", "a list of kinds of work of 1 to 60 characters")
    return {
        "agent_approvals_for": list(cast("list[str]", kinds)),
        "single_member_self_approval": _boolean(
            approvals["single_member_self_approval"], f"{pointer}/single_member_self_approval"
        ),
        "plan_approvers": _choice("maintainers", "contributors")(
            approvals["plan_approvers"], f"{pointer}/plan_approvers"
        ),
    }


_FIELDS: Final[Mapping[str, Check]] = {
    "kinds_needing_claims": _kinds,
    "enforcement": _choice("advise", "enforce"),
    "store_quotes": _boolean,
    "lease_minutes": _integer(2, 60),
    "max_hold_minutes": _integer(15, 4320),
    "connector_claim_lease_minutes": _integer(10, 240),
    "wait_minutes": _integer(1, 480),
    "lock_hours": _integer(1, 72),
    "auto_claim": _boolean,
    "auto_mode": _choice("exclusive", "shared", "intent"),
    "exempt_paths": _patterns,
    "shared_paths": _patterns,
    "fail": _choice("open", "closed"),
    "fail_closed_contact": _contact,
    "handoff_window_hours": _integer(1, 168),
    "request_due_hours": _integer(1, 720),
    "path_case": _choice("insensitive", "sensitive"),
    "approvals": _approvals,
}


def validate_policy_document(document: Mapping[str, Any], *, partial: bool) -> dict[str, Any]:
    """Every value in its range (R8.1); a partial document is a project override, a complete one the defaults."""
    checked: dict[str, Any] = {}
    for key, value in document.items():
        check = _FIELDS.get(key)
        if check is None:
            raise _fail(f"/document/{key}", "not a policy value")
        checked[key] = check(value, f"/document/{key}")
    if not partial:
        for key in _FIELDS:
            if key not in checked:
                raise _fail(f"/document/{key}", "required in the organization defaults")
    return checked


def effective_policy(defaults: Mapping[str, Any], overrides: Mapping[str, Any]) -> dict[str, Any]:
    merged = dict(defaults)
    merged.update(overrides)
    return merged


_MISSING: Final = object()


def changed_keys(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    return sorted(key for key in before.keys() | after.keys() if before.get(key, _MISSING) != after.get(key, _MISSING))


@dataclass(frozen=True, slots=True)
class PolicyVersion:
    """One version: the organization's complete defaults (``project_id`` None) or a project's overrides."""

    org_id: uuid.UUID
    project_id: uuid.UUID | None
    version: int
    document: Mapping[str, Any]
    created_at: dt.datetime
    id: uuid.UUID | None = None
    reason: TextField | None = None
    created_by: Attribution | None = None
    """Who wrote this version, whole (data-model.md, "Attribution columns"); None for the built-in values."""
    stored: bool = field(default=True)

    @property
    def created_by_member_id(self) -> uuid.UUID | None:
        return self.created_by.member_id if self.created_by is not None else None

    @classmethod
    def builtin_defaults(cls, org_id: uuid.UUID, now: dt.datetime) -> PolicyVersion:
        """Version 1 of an organization that never stored defaults: the values of R8.1."""
        return cls(org_id, None, 1, dict(ORGANIZATION_DEFAULTS), now, stored=False)

    @classmethod
    def no_overrides(cls, org_id: uuid.UUID, project_id: uuid.UUID, created_at: dt.datetime) -> PolicyVersion:
        """Version 1 of a project that never stored an override."""
        return cls(org_id, project_id, 1, {}, created_at, stored=False)

    @classmethod
    def first_revision(
        cls,
        *,
        org_id: uuid.UUID,
        project_id: uuid.UUID | None,
        document: Mapping[str, Any],
        reason: TextField,
        by: Attribution | None,
        now: dt.datetime,
        version_id: uuid.UUID,
    ) -> PolicyVersion:
        base = cls.builtin_defaults(org_id, now) if project_id is None else cls.no_overrides(org_id, project_id, now)
        revised, _ = base.revise(document, based_on=1, reason=reason, by=by, now=now, version_id=version_id)
        return revised

    @property
    def is_defaults(self) -> bool:
        return self.project_id is None

    def revise(
        self,
        document: Mapping[str, Any],
        *,
        based_on: int | None,
        reason: TextField,
        by: Attribution | None,
        now: dt.datetime,
        version_id: uuid.UUID,
    ) -> tuple[PolicyVersion, list[DomainEvent]]:
        require_reason(reason)
        checked = validate_policy_document(document, partial=not self.is_defaults)
        next_version = require_version(self.version, based_on)
        revised = PolicyVersion(
            self.org_id, self.project_id, next_version, checked, now, version_id, reason, by, stored=True
        )
        payload = {"policy_version": next_version, "changed": changed_keys(self.document, checked)}
        if self.project_id is None:
            event = DomainEvent("policy.defaults_changed", "org", self.org_id, payload, texts=(reason,))
        else:
            event = DomainEvent("policy.changed", "project", self.project_id, payload, texts=(reason,))
        return revised, [event]
