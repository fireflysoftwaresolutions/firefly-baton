"""The handoffs context's bindings to the other contexts' published APIs (``application.directory``)."""

import uuid

from baton_server.execution.application.api import OwnSession
from baton_server.handoffs.application.directory import HandoffSessions
from baton_server.handoffs.application.ports import SessionFacts
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.handoffs.world import ANA, member, session

PROJECT = uuid.uuid5(uuid.NAMESPACE_URL, "project:field-study")


class Execution:
    """``ExecutionApi.own_session`` as execution answers it: the caller's own session, or None."""

    def __init__(self, owned: OwnSession) -> None:
        self.owned = owned

    async def own_session(self, principal: Principal, session_id: uuid.UUID) -> OwnSession | None:
        return self.owned if session_id == self.owned.session_id else None


async def test_the_callers_own_session_is_named_by_its_id_member_and_project() -> None:
    owned = OwnSession(session(ANA), member(ANA), uuid.uuid4(), None, PROJECT)
    sessions = HandoffSessions(Execution(owned))  # type: ignore[arg-type]
    assert await sessions.own(ANA, session(ANA)) == SessionFacts(session(ANA), member(ANA), PROJECT)
    assert await sessions.own(ANA, uuid.uuid4()) is None
