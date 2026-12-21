"""What a hook decides while baton is unreachable, from the project's cached policy (R8.10, ADR 0008 point 6).

The server decides whenever it is reachable (C-BE-31); this cache applies offline only. Fail open (the default,
and always without a cached policy): allow, warn, buffer. Fail closed: deny edits of paths whose kind needs a claim
and that are not exempt, with the policy's contact; allow exempt paths, reads and everything that is not an edit.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

from baton_protocol.hooks import HookEvent
from baton_protocol.hooks.render import Decision
from baton_protocol.paths import PathRuleError, Pattern, parse_pattern, path_key

FAIL_OPEN_TEXT = "baton unreachable: working uncoordinated"


def offline_answer(
    event: HookEvent, policy: Mapping[str, object] | None, *, project: str | None, warn: bool
) -> tuple[Decision, str]:
    """``(decision, text)`` for ``event`` with the cached ``policy``; ``warn`` says whether the warning is due."""
    closed = policy is not None and policy.get("fail") == "closed" and event.event == "edit.intent"
    if closed and policy is not None and _needs_claim(event, policy):
        contact = policy.get("fail_closed_contact")
        return "deny", (
            f"baton is unreachable and {project or 'this project'} requires a claim; edits are paused. "
            f"Ask an admin: {contact if isinstance(contact, str) and contact else 'your baton administrator'}"
        )
    return "allow", FAIL_OPEN_TEXT if warn else ""


def _needs_claim(event: HookEvent, policy: Mapping[str, object]) -> bool:
    kinds = policy.get("kinds_needing_claims")
    if not isinstance(kinds, list) or "path" not in kinds:
        return False
    case_sensitive = policy.get("path_case") == "sensitive"
    exempt = _patterns(policy.get("exempt_paths"), case_sensitive)
    for entry in event.paths:
        key = path_key(entry.path, case_sensitive=case_sensitive)
        if not any(pattern.covers_path(key) for pattern in exempt):
            return True
    return False


def _patterns(value: object, case_sensitive: bool) -> list[Pattern]:
    if not isinstance(value, list):
        return []
    patterns: list[Pattern] = []
    for text in cast(list[object], value):
        if isinstance(text, str):
            try:
                patterns.append(parse_pattern(text, case_sensitive=case_sensitive))
            except PathRuleError:
                continue  # an exemption the CLI cannot read never exempts anything
    return patterns
