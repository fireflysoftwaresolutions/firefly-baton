"""Handoff facts other contexts react to, dispatched in process inside the transaction that raised them
(``shared.kernel.facts``)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.principal import Principal


@dataclass(frozen=True, slots=True)
class HandoffAccepted:
    """A handoff was accepted (R35.6): work moves each carried item's assignee to the receiver, execution each
    carried run's owner. Carried claims, item locks included, have already moved in the same transaction.

    ``from_member_id`` is the sender, ``to_member_id`` the accepting member, ``session_id`` the session that got the
    session-bound claims (None when they parked or the handoff carried none), and ``attribution`` the accepter's.
    ``principal`` is the call that accepted it, whose channel (``channel_of``) the assignment rule reads: the person,
    or an agent accepting for them. It is None only with ``by_baton``, baton's own handover of a removed member's
    work, which no call accepts and which acts as the receiving person; every acceptance names its caller, and a fact
    with neither is refused."""

    org_id: uuid.UUID
    handoff_id: uuid.UUID
    project_id: uuid.UUID | None
    from_member_id: uuid.UUID
    to_member_id: uuid.UUID
    session_id: uuid.UUID | None
    item_ids: tuple[uuid.UUID, ...]
    run_ids: tuple[uuid.UUID, ...]
    attribution: Attribution
    principal: Principal | None
    by_baton: bool = False

    def __post_init__(self) -> None:
        if self.principal is None and not self.by_baton:
            raise ValueError("An accepted handoff names the call that accepted it, unless baton handed the work over.")


HandoffFact = HandoffAccepted
