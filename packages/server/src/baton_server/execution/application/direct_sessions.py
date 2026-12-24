"""Whether a session is its person's direct session, for the ``/mcp`` authentication filter (D728; contracts/mcp-auth.md
"Challenges").

The person's direct session (host kind ``direct``: her console sign-in or her CLI in a terminal, ADR 0017 decision 4)
is the person herself, never an agent, so ``/mcp`` refuses its token. The filter asks before the security context
exists, so the read binds the token's organization itself, in a read-only unit of its own that changes nothing: no
touch of the session, no journal entry. A session's host kind is set when it starts and never changes.
"""

from __future__ import annotations

import uuid

from pyfly.container import service
from pyfly.data.exception_translation import translate_exception
from pyfly.data.transaction import Isolation, TransactionTemplate

from baton_server.execution.application.ports import SessionRepository
from baton_server.shared.kernel.assignment import DIRECT_HOST
from baton_server.shared.kernel.principal import DirectSessions
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings


@service
class ExecutionDirectSessions(DirectSessions):
    def __init__(self, sessions: SessionRepository) -> None:
        self._sessions = sessions

    async def is_direct(self, org_id: uuid.UUID, session_id: uuid.UUID, request_id: str) -> bool:
        async def read() -> bool:
            session = await self._sessions.get(org_id, session_id)
            return session is not None and session.host_kind == DIRECT_HOST

        with bind_transaction_settings(TransactionSettings.system(org_id, request_id)):
            try:
                return await TransactionTemplate(isolation=Isolation.READ_COMMITTED, read_only=True).execute(read)
            except Exception as error:  # a driver error answers as the problem it translates to, never a pass
                translated = translate_exception(error)
                if translated is error:
                    raise
                raise translated from error
