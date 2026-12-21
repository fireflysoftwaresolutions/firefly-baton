"""Handoff facts other contexts react to, dispatched in process inside the transaction that raised them
(``shared.kernel.facts``)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from baton_server.shared.kernel.attribution import Attribution


@dataclass(frozen=True, slots=True)
class HandoffAccepted:
    """A handoff was accepted (R35.6): work moves each carried item's assignee to the receiver, execution each
    carried run's owner. Carried claims, item locks included, have already moved in the same transaction.

    ``from_member_id`` is the sender, ``to_member_id`` the accepting member, ``session_id`` the session that got the
    session-bound claims (None when they parked or the handoff carried none), and ``attribution`` the accepter's."""

    org_id: uuid.UUID
    handoff_id: uuid.UUID
    project_id: uuid.UUID | None
    from_member_id: uuid.UUID
    to_member_id: uuid.UUID
    session_id: uuid.UUID | None
    item_ids: tuple[uuid.UUID, ...]
    run_ids: tuple[uuid.UUID, ...]
    attribution: Attribution


HandoffFact = HandoffAccepted
