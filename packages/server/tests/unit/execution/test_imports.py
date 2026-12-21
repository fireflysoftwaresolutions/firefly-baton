"""A devkit session log line imported through the execution API (ADR 0015): written at its original time, marked
imported, journaled on its project's chain with trust ``imported``, the original time and the mapped member."""

import datetime as dt
import uuid

from baton_server.execution.application.api import ExecutionApi
from baton_server.execution.application.imports import SessionLogImports
from baton_server.execution.domain.sessions import LOG_OUTCOME_LIMIT
from baton_server.journal.application.api import Journal
from packages.server.tests.unit.execution.fakes import (
    Activities,
    Decisions,
    Lanes,
    Runs,
    SessionLog,
    Sessions,
    Statuses,
)
from packages.server.tests.unit.execution.world import ANA, PROJECT, World, device_principal

BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000b1")
ORIGINAL = dt.datetime(2026, 11, 19, 10, 15, tzinfo=dt.UTC)


def api_with_imports(world: World) -> ExecutionApi:
    """The world's execution API with the session log importer the container injects."""
    journal = Journal(
        world.journal_store,
        world.clock,
        reader=world.journal_store,
        texts=world.journal_store,
        text_writer=world.journal_store,
    )
    return ExecutionApi(
        world.sessions,
        world.runs,
        Sessions(world.state),
        Lanes(world.state),
        Activities(world.state),
        Runs(world.state),
        Decisions(world.state),
        Statuses(world.state),
        SessionLog(world.state),
        world.views,
        world.clock,
        imports=SessionLogImports(SessionLog(world.state), journal),
    )


async def test_an_imported_line_keeps_its_time_and_author_and_is_journaled_as_imported() -> None:
    world = World()
    line_id = await api_with_imports(world).import_session_line(
        device_principal(ANA),
        project_id=PROJECT.project_id,
        text="2 commit(s): add the refund model",
        original_time=ORIGINAL,
        original_member=BEN,
        branch="feat/refunds",
    )
    (line,) = world.state.log_lines
    assert (line.id, line.at, line.member_id, line.branch, line.imported) == (
        line_id,
        ORIGINAL,
        BEN,
        "feat/refunds",
        True,
    )
    assert line.outcome.text == "2 commit(s): add the refund model"
    (entry,) = [e for entries in world.journal_store.entries_by_chain.values() for e in entries]
    assert entry.type == "session.log_written"
    assert entry.attribution.trust.value == "imported"
    assert entry.attribution.member_id == ANA
    assert (entry.payload["original_time"], entry.payload["original_member"]) == (
        "2026-11-19T10:15:00.000000Z",
        str(BEN),
    )


async def test_a_line_longer_than_an_outcome_is_cut_to_the_limit() -> None:
    world = World()
    await api_with_imports(world).import_session_line(
        device_principal(ANA),
        project_id=PROJECT.project_id,
        text="x" * (LOG_OUTCOME_LIMIT + 40),
        original_time=ORIGINAL,
        original_member=None,
    )
    assert len(world.state.log_lines[0].outcome.text) == LOG_OUTCOME_LIMIT
