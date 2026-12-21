"""Facts the inbox publishes to other contexts, in the transaction that caused them (shared.kernel.facts)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from baton_server.shared.kernel.attribution import Attribution


@dataclass(frozen=True, slots=True)
class TeamAssignmentTaken:
    """A member took a team assignment from the inbox (R37.1): the work context makes them the assignee."""

    org_id: uuid.UUID
    ref_type: str
    ref_id: str
    member_id: uuid.UUID
    attribution: Attribution
