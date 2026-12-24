"""The briefing's reads of a member's own work against PostgreSQL 17, each the newest few with their count in one
read: the steps the sessions running them left unverified in the project's unfinished runs, held by the member or
one of their agents, each with its newest checkpoint's time (R52.8); and the member's live claims in the project that
the session does not hold, work item locks aside (R41.6)."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from typing import Any

from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.execution.adapters.persistence.execution import SqlCheckpoints
from baton_server.execution.domain.sessions import SessionState
from baton_server.execution.domain.work import CheckpointCause, RunState, StepCheckpoint, StepState
from packages.server.tests.integration.test_claim_reads_live import coordination, path_claim, session_in
from packages.server.tests.integration.test_execution_repositories import (
    T0,
    execution,
    run_with_steps,
    runs,
    session_of,
    sessions,
    settings,
    work_item,
)
from packages.server.tests.integration.test_parked_claims_and_review_schema import accepted_handoff, insert_parked_claim
from packages.server.tests.integration.units import in_unit
from packages.server.tests.mcp.conftest import add_member

__all__ = ["coordination", "execution"]  # the fixtures this module's tests use


async def test_a_members_unverified_steps_come_newest_run_first_with_their_last_checkpoint_and_their_count(
    baton: Any, execution: Any, organization: Any
) -> None:
    ana, agent = organization.member_id, organization.agent_id
    ben = await add_member(baton, organization, "Ben")
    elsewhere = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Desk research', $4)",
            organization.id,
            elsewhere,
            f"{organization.slug}/desk",
            organization.team_id,
        )
    checkpoints = SqlCheckpoints()
    steps: dict[int, uuid.UUID] = {}

    async def add() -> None:
        for number, (state, project) in enumerate(
            (
                (RunState.RUNNING, organization.project_id),  # Ana's design and her agent's review
                (RunState.BLOCKED, organization.project_id),  # Ana's design
                (RunState.DONE, organization.project_id),  # ended: nothing to resume
                (RunState.RUNNING, elsewhere),  # in another project
                (RunState.RUNNING, organization.project_id),  # Ana's step runs; Ben's is unverified
                (RunState.ORPHANED, organization.project_id),  # its session ended: Ana's design waits for her
            ),
            start=1,
        ):
            session = session_of(organization)
            await sessions.add(session)
            run = await run_with_steps(organization, session)
            run.id = uuid.UUID(int=number, version=4)
            run.state, run.project_id = state, project
            if state is RunState.DONE:
                run.ended_at = T0
            design, _, review = run.steps
            design.state, design.assignee_member_id = StepState.UNVERIFIED, ana
            if number == 1:
                review.state, review.assignee_agent_id = StepState.UNVERIFIED, agent
            if number == 5:
                design.state = StepState.RUNNING
                review.state, review.assignee_member_id = StepState.UNVERIFIED, ben.member_id
            await runs.add(run)
            steps[number] = design.id
            steps[number * 10] = review.id
            if number == 1:  # the newer of two checkpoints is the one the briefing names
                await checkpoint(checkpoints, organization, run.id, design.id, session.id, 10)
                await checkpoint(checkpoints, organization, run.id, design.id, session.id, 5)
            if number == 2:
                await checkpoint(checkpoints, organization, run.id, design.id, session.id, 3)

    await in_unit(settings(organization), add)

    def read(limit: int) -> Any:
        return in_unit(
            settings(organization),
            lambda: runs.unverified_of(organization.id, ana, organization.project_id, limit=limit),
        )

    found, total = await read(5)
    shown, counted = await read(1)
    assert [(step.step_id, step.number, step.name, step.checkpoint_at) for step in found] == [
        (steps[6], 1, "design", None),
        (steps[2], 1, "design", T0 + dt.timedelta(minutes=3)),
        (steps[1], 1, "design", T0 + dt.timedelta(minutes=10)),
        (steps[10], 3, "review", None),
    ]
    assert total == 4
    assert ([step.step_id for step in shown], counted) == ([steps[6]], 4)


async def checkpoint(
    checkpoints: SqlCheckpoints, org: Any, run_id: uuid.UUID, step_id: uuid.UUID, session_id: uuid.UUID, minutes: int
) -> None:
    await checkpoints.add(
        StepCheckpoint(
            org.id,
            uuid.uuid4(),
            run_id,
            step_id,
            CheckpointCause.SESSION_ENDED,
            T0 + dt.timedelta(minutes=minutes),
            session_id=session_id,
        )
    )


async def test_a_members_own_live_claims_in_the_project_besides_the_sessions_come_newest_first_with_their_count(
    baton: Any, coordination: Any, organization: Any
) -> None:
    org = organization
    this, other = await session_in(baton, org), await session_in(baton, org)
    ben = await add_member(baton, org, "Ben")
    elsewhere = uuid.uuid4()
    item = await work_item(baton, org)
    older = await path_claim(baton, org, other, "src/api/**", age=dt.timedelta(minutes=3))
    newest = await path_claim(baton, org, other, "docs/rollout/**", age=dt.timedelta(minutes=1))
    await path_claim(baton, org, this, "src/web/**")  # the session's own
    await path_claim(baton, org, other, "old/**", state="released")
    await path_claim(baton, org, other, "notes/**", connector_lease=dt.timedelta(minutes=-1))  # its lease ended
    bens = await path_claim(baton, org, other, "ben/**")
    moved = await path_claim(baton, org, other, "desk/**")
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Desk research', $4)",
            org.id,
            elsewhere,
            f"{org.slug}/desk",
            org.team_id,
        )
        await connection.execute(
            "UPDATE claims SET holder_member_id = $3 WHERE org_id = $1 AND id = $2", org.id, bens, ben.member_id
        )
        await connection.execute(
            "UPDATE claims SET project_id = $3 WHERE org_id = $1 AND id = $2", org.id, moved, elsewhere
        )
        parked = await insert_parked_claim(connection, org, await accepted_handoff(connection, org))
        # parked at the acceptance, just now, as a successor claim is requested when it is made
        await connection.execute("UPDATE claims SET requested_at = now() WHERE org_id = $1 AND id = $2", org.id, parked)
        await connection.execute(  # a work item lock of hers: the briefing shows it as her item
            "INSERT INTO claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_member_id, mode, "
            "state, item_id, created_via, fencing_token, granted_at, lease_end) VALUES ($1, $2, 'item', $3, "
            "hashtextextended('baton:claim-scope:' || $1::uuid::text || ':' || $3, 0), $4, 'member', $5, 'exclusive', "
            "'granted', $6, 'api', nextval('baton.fencing_token_seq'), now(), now() + interval '1 hour')",
            org.id,
            uuid.uuid4(),
            f"item:{item}",
            org.project_id,
            org.member_id,
            item,
        )
    claims = ClaimRepository()

    def read(limit: int) -> Any:
        return in_unit(
            settings(org),
            lambda: claims.of_member_in_project(
                org.id, org.member_id, org.project_id, besides_session=this, limit=limit
            ),
        )

    found, total = await read(5)
    shown, counted = await read(1)
    assert [claim.id for claim in found] == [parked, newest, older]  # the newest requested first
    assert total == 3
    assert ([claim.id for claim in shown], counted) == ([parked], 3)


async def test_the_projects_other_live_sessions_come_newest_first_with_their_count_in_one_read(
    baton: Any, execution: Any, organization: Any
) -> None:
    """The briefing's other sessions (R29.4): the newest few of the project's live sessions but the caller's, in
    ``list``'s order (a tie on start by id), and how many there are; an ended session and one of another project stay
    out; for a reader who sees only their own, only theirs."""
    org = organization
    ben = await add_member(baton, org, "Ben")
    own = session_of(org, started=T0 + dt.timedelta(minutes=5))
    newest = session_of(org, started=T0 + dt.timedelta(minutes=9))
    tied = sorted((session_of(org, started=T0 + dt.timedelta(minutes=7)) for _ in range(2)), key=lambda s: s.id)
    oldest = session_of(org, started=T0)
    bens = dataclasses.replace(session_of(org, started=T0 + dt.timedelta(minutes=8)), member_id=ben.member_id)
    ended = dataclasses.replace(
        session_of(org, started=T0 + dt.timedelta(minutes=10)), state=SessionState.ENDED, ended_at=T0
    )
    elsewhere = dataclasses.replace(session_of(org, started=T0 + dt.timedelta(minutes=11)), project_id=None)

    async def add() -> None:
        for session in (own, newest, *tied, oldest, bens, ended, elsewhere):
            await sessions.add(session)

    await in_unit(settings(org), add)

    def read(member: uuid.UUID | None, limit: int) -> Any:
        return in_unit(
            settings(org),
            lambda: sessions.others_live_in_project(
                org.id, org.project_id, besides_session=own.id, member_id=member, limit=limit
            ),
        )

    shown, total = await read(None, 3)
    assert ([s.id for s in shown], total) == ([newest.id, bens.id, tied[0].id], 5)
    theirs, count = await read(org.member_id, 5)
    assert ([s.id for s in theirs], count) == ([newest.id, tied[0].id, tied[1].id, oldest.id], 4)


async def test_the_briefing_counts_the_direct_sessions_apart_from_the_others(
    baton: Any, execution: Any, organization: Any
) -> None:
    """Past the sessions it reads, the briefing counts the other sessions in SQL and checks each live direct session
    (host kind ``direct``, the person in a terminal) by presence's rule, so the read splits them by host kind."""
    org = organization
    own = session_of(org, started=T0)
    agent = session_of(org, started=T0 + dt.timedelta(minutes=1))
    terminal = dataclasses.replace(session_of(org, started=T0 + dt.timedelta(minutes=2)), host_kind="direct")

    async def add() -> None:
        for session in (own, agent, terminal):
            await sessions.add(session)

    await in_unit(settings(org), add)

    def read(direct: bool | None) -> Any:
        return in_unit(
            settings(org),
            lambda: sessions.others_live_in_project(
                org.id, org.project_id, besides_session=own.id, member_id=None, limit=5, direct=direct
            ),
        )

    every, only_direct, not_direct = await read(None), await read(True), await read(False)
    assert ([s.id for s in every[0]], every[1]) == ([terminal.id, agent.id], 2)
    assert ([s.id for s in only_direct[0]], only_direct[1]) == ([terminal.id], 1)
    assert ([s.id for s in not_direct[0]], not_direct[1]) == ([agent.id], 1)
