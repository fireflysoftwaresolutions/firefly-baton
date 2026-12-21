"""Names and attributions for answers: the ``References`` port every context renders its records with.

A record keeps ids (its whole ``Attribution``, an author, an owner, an addressee); its answer names them as the
contract's ``MemberRef``, ``AgentRef`` and ``Attribution`` bodies (member, agent, device, session, lane, service
account, on whose behalf, trust and time). A context asks ``References.book`` once per answer with every id the
answer names, then reads the bodies from the book without further I/O, so a page of records costs one batch read
per kind of reference, never one per row.

The implementation reads identity's references and execution's sessions and lanes; ids it does not know (another
organization's, erased) are absent: ``member`` and ``agent`` answer None for them.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection
from typing import Any, Protocol

from baton_server.shared.kernel.attribution import Attribution


class ReferenceBook(Protocol):
    """The bodies of the references one answer names, loaded by ``References.book``."""

    def member(self, member_id: uuid.UUID | None) -> dict[str, Any] | None:
        """The ``MemberRef`` body (``id``, ``display_name``, ``former`` for a deactivated, erased or merged member)."""
        ...

    def agent(self, agent_id: uuid.UUID | None) -> dict[str, Any] | None:
        """The ``AgentRef`` body (``id``, ``host_kind``, ``label``)."""
        ...

    def attribution(self, attribution: Attribution, at: dt.datetime) -> dict[str, Any]:
        """The contract's ``Attribution`` body of a change made at ``at``."""
        ...


class References(Protocol):
    async def book(
        self,
        org_id: uuid.UUID,
        *,
        attributions: Collection[Attribution] = (),
        members: Collection[uuid.UUID] = (),
        agents: Collection[uuid.UUID] = (),
    ) -> ReferenceBook:
        """One batch read of every member, agent, device, service account, session and lane the attributions name,
        plus the extra ``members`` and ``agents`` (authors, owners, addressees)."""
        ...
