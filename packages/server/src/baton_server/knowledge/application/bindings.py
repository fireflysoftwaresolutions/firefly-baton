"""The knowledge context's ports bound to the contexts that answer them: identity answers ``Directory`` as it is,
and execution the caller's session (``Sessions``), looked up when first used because execution recalls lessons."""

from __future__ import annotations

import uuid

from pyfly.container import Provider, bean, component, configuration

from baton_server.execution.application.api import ExecutionApi
from baton_server.identity.application.api import IdentityApi
from baton_server.knowledge.application.ports import Directory, SessionFacts, Sessions
from baton_server.shared.kernel.principal import Principal


@configuration
class KnowledgeBindings:
    @bean
    def knowledge_directory(self, identity: IdentityApi) -> Directory:
        return identity


@component
class ExecutionSessionFacts(Sessions):
    def __init__(self, execution: Provider[ExecutionApi]) -> None:
        self._execution = execution

    async def session_facts(self, principal: Principal, session_id: uuid.UUID) -> SessionFacts:
        facts = await self._execution.get().session_facts(principal, session_id)
        return SessionFacts(facts.id, facts.member_id, facts.project_id, facts.branch, facts.live)
