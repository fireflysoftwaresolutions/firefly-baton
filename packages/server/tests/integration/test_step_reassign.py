"""``reassignStep`` on PostgreSQL 17 with row-level security (R52.8, D807): execution's services on the Database
engineer's repositories, the journal's text store and the database clock, the other contexts as in-memory gateways.

What the unit tests cannot show: in one unit, the step's row holds its new responsible and version and keeps its
state, and the ``step.reassigned`` entry names the checkpoint the new responsible starts from and references the
reason by its stored text, never the words themselves.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.execution.adapters.persistence.execution import SqlCheckpoints, SqlDecisions, SqlRuns
from baton_server.execution.application.assignments import AssigneeSpec
from baton_server.execution.application.playbooks import PlaybookRuns
from baton_server.execution.application.procedures import Procedures
from baton_server.execution.domain.work import CheckpointCause, RunMode, Step, StepCheckpoint, StepState
from baton_server.journal.adapters.persistence import ChainRepository
from baton_server.journal.application.ports import EntryQuery
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import PageRequest
from packages.server.tests.integration.test_execution_services import (
    REPOSITORIES,
    Services,
    device_principal,
    services_for,
    started,
)
from packages.server.tests.integration.units import slice_of
from packages.server.tests.unit.execution.fakes import Coordination, Inbox, Items, Playbooks

REASON = "Ana is out this week; Ben has the figures"


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, SqlCheckpoints, pool_size=4) as started_context:
        yield started_context


def playbooks_for(services: Services) -> PlaybookRuns:
    """``PlaybookRuns`` on the services' repositories, as the unit World wires it."""
    sessions, runs = services.sessions, services.runs
    items, registry, coordination = Items(), Playbooks(), Coordination()
    return PlaybookRuns(
        runs,
        sessions,
        SqlRuns(),
        SqlDecisions(),
        registry,
        Procedures(registry, services.ledger, coordination, items, services.projects),
        services.assignments,
        services.identity,
        services.projects,
        items,
        services.ledger,
        coordination,
        Inbox(),
        services.journal,
        services.clock,
        run_work=items,
        checkpoints=SqlCheckpoints(),
        step_runs=SqlRuns(),
    )


async def add_member(baton: Any, org: Any, display_name: str) -> uuid.UUID:
    member_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name, email) "
            "VALUES ($1, $2, 'person', 'active', 'member', $3, $4)",
            org.id,
            member_id,
            display_name,
            f"{member_id.hex[:8]}@{org.slug}.test",
        )
    return member_id


async def test_a_reassigned_step_keeps_its_state_and_journals_its_checkpoint_and_reason_in_one_unit(
    context: ApplicationContext, organization: Any, baton: Any
) -> None:
    services = services_for(organization)
    ben = await add_member(baton, organization, "Ben")
    services.identity.names.update({organization.member_id: "Ana", ben: "Ben"})
    playbooks = playbooks_for(services)
    principal = device_principal(organization, await started(services))

    async def stopped() -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, int]:
        run = await services.runs.start_run(
            principal,
            goal="EU pricing study",
            mode=RunMode.AUTO,
            kind_of_work=None,
            estimate_minutes=None,
            project_id=None,
            session_id=None,
            steps=[Step(uuid.uuid4(), 0, "desk research", assignee_member_id=organization.member_id)],
        )
        step_id = run.steps[0].id
        _, step = await services.runs.transition_step(
            principal, run.id, step_id, "unverify", glyph="⚠", text="Sources half read"
        )
        checkpoint, _ = StepCheckpoint.record(
            org_id=organization.id,
            checkpoint_id=uuid7(),
            run=run,
            step=step,
            cause=CheckpointCause.SESSION_ENDED,
            now=await services.clock.now(),
        )
        await SqlCheckpoints().add(checkpoint)
        return run.id, step_id, checkpoint.id, step.version

    run_id, step_id, checkpoint_id, version = await services.unit(stopped)

    async def reassign() -> None:
        await playbooks.reassign(
            principal, run_id, step_id, to=AssigneeSpec(member_id=ben), reason=REASON, base_version=version
        )

    await services.unit(reassign)

    async def read() -> tuple[Any, list[Any]]:
        run = await SqlRuns().get(organization.id, run_id)
        entries = await ChainRepository().entries(
            organization.id, EntryQuery(subject_type="step", subject_id=str(step_id)), PageRequest.of(20, None)
        )
        return run, [entry for entry in entries.items if entry.type == "step.reassigned"]

    run, reassigned = await services.unit(read)
    assert run is not None
    (step,) = run.steps
    assert (step.assignee_member_id, step.state, step.version) == (ben, StepState.UNVERIFIED, version + 1)
    (entry,) = reassigned
    assert (entry.payload["from_member"], entry.payload["to_member"]) == (str(organization.member_id), str(ben))
    assert entry.payload["checkpoint"] == str(checkpoint_id)
    assert [field for field, _, _ in entry.text_refs] == ["reason"]
    assert REASON not in str(entry.payload)
