"""The journal's ports bound to the contexts that answer them.

- ``HistoryGate`` is ``HistorySubjects``: identity names the member of an agent or a device and records a permitted
  history read (``IdentityApi.permit_history_read``, D51); execution names a session's member and whether the caller
  may list it anyway.
- ``ReaderScope`` is ``Readers``: the projects a caller may see and a project's path case (portfolio), and the
  work item a human id names.

Identity's history gate appends through the journal, so both reach the other contexts through ``Provider``: the
container resolves them on first use, after every bean exists.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from pyfly.container import Provider, component

from baton_server.execution.application.api import ExecutionApi
from baton_server.identity.application.api import HistoryOperation, IdentityApi
from baton_server.journal.application.ports import HistorySubjects, Readers, SessionSubject
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.principal import Principal
from baton_server.work.application.api import ItemDirectory


@component
class HistoryGate(HistorySubjects):
    def __init__(self, identity: Provider[IdentityApi], execution: Provider[ExecutionApi]) -> None:
        self._identity = identity
        self._execution = execution

    async def agent_member(self, org_id: uuid.UUID, agent_id: uuid.UUID) -> uuid.UUID | None:
        return (await self._identity.get().agent_members(org_id, [agent_id])).get(agent_id)

    async def device_member(self, org_id: uuid.UUID, device_id: uuid.UUID) -> uuid.UUID | None:
        device = (await self._identity.get().devices(org_id, [device_id])).get(device_id)
        return device.member_id if device is not None else None

    async def session_subject(self, principal: Principal, session_id: uuid.UUID) -> SessionSubject | None:
        subject = await self._execution.get().session_history_subject(principal, session_id)
        return SessionSubject(subject.member_id, subject.listable) if subject is not None else None

    async def permit_history_read(
        self, principal: Principal, *, subject_member_id: uuid.UUID, filters: Sequence[str], reason_header: str | None
    ) -> None:
        await self._identity.get().permit_history_read(
            principal,
            subject_member_id=subject_member_id,
            operation=HistoryOperation.LIST_JOURNAL_ENTRIES,
            filters=filters,
            reason_header=reason_header,
        )


@component
class ReaderScope(Readers):
    def __init__(self, portfolio: Provider[PortfolioApi], items: Provider[ItemDirectory]) -> None:
        self._portfolio = portfolio
        self._items = items

    async def visible_projects(self, principal: Principal) -> frozenset[uuid.UUID]:
        return await self._portfolio.get().visible_projects(principal)

    async def item_id(self, org_id: uuid.UUID, human_id: str) -> uuid.UUID | None:
        found = (await self._items.get().items_by_human_id(org_id, [human_id])).get(human_id)
        return found.id if found is not None else None

    async def case_sensitive(self, org_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        policy = await self._portfolio.get().effective_policy(org_id, project_id)
        return policy.values.get("path_case", "insensitive") == "sensitive"
