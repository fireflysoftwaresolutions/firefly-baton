"""Session log lines from a devkit handoff repository (R32.1, ADR 0015): ``sessions/<project>/YYYY-MM.md``.

Each line is written as devkit wrote it, at its original time, marked ``imported``, with the member its
``user@machine`` maps to (never the identity text, G-2), and journaled as ``session.log_written`` on the project's
chain with trust ``imported`` and ``original_time`` and ``original_member`` in the payload. The importer decides
whether a line is new (its digest is the import record's source id); this service only writes it, inside the
import batch's unit.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid

from pyfly.container import service

from baton_protocol.canonical import format_time
from baton_server.execution.application.ports import SessionLogRepository
from baton_server.execution.domain.sessions import LOG_OUTCOME_LIMIT, SessionLogLine
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.events import ChainRef
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import Principal

BRANCH_LIMIT = 200


@service
class SessionLogImports:
    def __init__(self, log: SessionLogRepository, journal: Journal) -> None:
        self._log = log
        self._journal = journal

    async def import_line(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        text: str,
        original_time: dt.datetime,
        original_member: uuid.UUID | None,
        branch: str | None,
    ) -> SessionLogLine:
        """One imported line; a text longer than an outcome may be is cut to the limit, as devkit's lines can be."""
        outcome = text.strip()[:LOG_OUTCOME_LIMIT] or "(empty line)"
        stored = await self._journal.store_text(
            principal.org_id, "outcome", outcome, author_member_id=original_member, limit=LOG_OUTCOME_LIMIT
        )
        line, event = SessionLogLine.write(
            org_id=principal.org_id,
            line_id=uuid7(),
            project_id=project_id,
            outcome=stored,
            author_member_id=original_member,
            now=original_time,
            session_id=None,
            device_id=None,
            agent_id=None,
            branch=branch[:BRANCH_LIMIT] if branch else None,
            commits=(),
        )
        line = dataclasses.replace(line, imported=True)
        event = event.with_payload(
            original_time=format_time(original_time),
            original_member=str(original_member) if original_member is not None else None,
        )
        await self._log.add(line)
        await self._journal.record(
            principal.org_id,
            ChainRef.project(project_id),
            [event],
            principal.attribution().with_trust(TrustLevel.IMPORTED),
            project_id=project_id,
        )
        return line
