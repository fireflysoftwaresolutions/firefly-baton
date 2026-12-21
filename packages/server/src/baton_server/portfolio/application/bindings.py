"""The portfolio's ports bound to the contexts that answer them.

Identity answers ``Directory`` as it is. Knowledge, work and the inbox depend on the portfolio themselves, so their
answers are looked up when first used (``Provider``), never while the container builds the portfolio.
"""

from __future__ import annotations

import uuid

from pyfly.container import Provider, bean, component, configuration

from baton_server.identity.application.api import IdentityApi
from baton_server.inbox.application.api import InboxApi
from baton_server.knowledge.application.api import KnowledgeApi
from baton_server.portfolio.application.ports import (
    Directory,
    InitiativeProgress,
    InitiativeProgressSource,
    Mentions,
    NoteFacts,
    NoteFactsSource,
)
from baton_server.shared.kernel.principal import Principal
from baton_server.work.application.api import WorkApi


@configuration
class PortfolioBindings:
    @bean
    def portfolio_directory(self, identity: IdentityApi) -> Directory:
        return identity


@component
class KnowledgeNoteFacts(NoteFactsSource):
    def __init__(self, knowledge: Provider[KnowledgeApi]) -> None:
        self._knowledge = knowledge

    async def note_facts(self, org_id: uuid.UUID, project_id: uuid.UUID) -> NoteFacts:
        return await self._knowledge.get().note_facts.note_facts(org_id, project_id)


@component
class WorkInitiativeProgress(InitiativeProgressSource):
    def __init__(self, work: Provider[WorkApi]) -> None:
        self._work = work

    async def initiative_progress(self, org_id: uuid.UUID, initiative_id: uuid.UUID) -> InitiativeProgress:
        progress = await self._work.get().initiative_progress(org_id, initiative_id)
        return InitiativeProgress(progress.items_open, progress.items_done)


@component
class InboxMentions(Mentions):
    def __init__(self, inbox: Provider[InboxApi]) -> None:
        self._inbox = inbox

    async def mention(
        self,
        principal: Principal,
        *,
        source_type: str,
        source_id: uuid.UUID,
        text: str,
        project_id: uuid.UUID | None,
        ref: str,
    ) -> None:
        await self._inbox.get().mention(
            principal, source_type=source_type, source_id=source_id, text=text, project_id=project_id, ref=ref
        )
