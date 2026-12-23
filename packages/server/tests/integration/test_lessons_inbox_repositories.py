"""The repositories behind the Inbox's lessons ask (D493), on the real schema: each project's lessons that wait for a
person and since when, the project's ask lock that two refreshing units take in turn, and a standing ask's item
restated in place."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_protocol.ids import encode
from baton_server.inbox.adapters.persistence.inbox import SqlInbox
from baton_server.inbox.domain.inbox import InboxItem, InboxKind
from baton_server.journal.adapters.persistence import TextRepository
from baton_server.journal.domain.entries import StoredText
from baton_server.knowledge.adapters.persistence.knowledge import SqlLessons
from baton_server.knowledge.application.ports import WaitingLessons
from baton_server.knowledge.domain.lessons import Lesson, LessonStatus, ScopeKind, Severity
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.units import in_unit, slice_of

T0 = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)
ASK_LOCK = "SELECT pg_try_advisory_xact_lock(hashtextextended('baton:lessons-ask:' || $1 || ':' || $2, 0))"

lessons = SqlLessons()
texts = TextRepository()
inbox = SqlInbox()


@pytest.fixture
async def repositories(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlLessons, SqlInbox, TextRepository, pool_size=3) as context:
        yield context


async def run(org: Any, work: Any) -> Any:
    return await in_unit(TransactionSettings(org.id, org.member_id, "lessons-inbox"), work)


async def project_of(baton: Any, org: Any, name: str) -> uuid.UUID:
    project_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, $4, $5)",
            org.id,
            project_id,
            f"{org.slug}/{name.lower()}",
            name,
            org.team_id,
        )
    return project_id


async def lesson_of(org: Any, number: int, project_id: uuid.UUID | None, **changes: Any) -> Lesson:
    text = StoredText.commit(uuid.uuid4(), TextField("prevention", f"Prevent {number}", org.member_id))
    await texts.add(org.id, text)
    values: dict[str, Any] = {
        "id": uuid.UUID(int=number, version=4),
        "org_id": org.id,
        "human_id": f"L-{number:012d}",
        "scope_kind": ScopeKind.PROJECT if project_id is not None else ScopeKind.GLOBAL,
        "project_id": project_id,
        "initiative_id": None,
        "title": f"Lesson {number}",
        "kind": "pitfall",
        "severity": Severity.MEDIUM,
        "prevention": TextField("prevention", f"Prevent {number}", org.member_id, text_id=text.id),
        "first_seen": dt.date(2026, 12, 1),
        "last_seen": dt.date(2026, 12, 21),
        "created_at": T0 + dt.timedelta(minutes=number),
        "recorded_trust": TrustLevel.DEVICE_HOOK,
        "recorded_by_member_id": org.member_id,
    }
    values.update(changes)
    return Lesson(**values)


async def test_waiting_counts_each_projects_unconfirmed_lessons_that_have_not_ended_and_since_when(
    repositories: Any, organization: Any, baton: Any
) -> None:
    survey = organization.project_id
    launch = await project_of(baton, organization, "Launch")
    quiet = await project_of(baton, organization, "Quiet")

    async def write() -> None:
        for lesson in (
            await lesson_of(organization, 1, survey, status=LessonStatus.RETIRED),
            await lesson_of(organization, 2, survey),
            await lesson_of(organization, 3, survey, status=LessonStatus.DORMANT),
            await lesson_of(organization, 4, survey, status=LessonStatus.PREVENTED),
            await lesson_of(organization, 5, survey, confirmed_by_member_id=organization.member_id, confirmed_at=T0),
            await lesson_of(organization, 6, survey, recorded_trust=TrustLevel.DEVICE_CLI),
            await lesson_of(organization, 7, None),
            await lesson_of(organization, 8, launch),
        ):
            await lessons.add(lesson)

    await run(organization, write)
    found = await run(organization, lambda: lessons.waiting(organization.id, [survey, launch, quiet]))
    assert found == {
        survey: WaitingLessons(3, T0 + dt.timedelta(minutes=2)),
        launch: WaitingLessons(1, T0 + dt.timedelta(minutes=8)),
    }


async def test_a_projects_ask_lock_is_held_until_the_unit_ends(
    repositories: Any, organization: Any, baton: Any
) -> None:
    other = uuid.uuid4()

    async def hold() -> tuple[bool, bool]:
        await lessons.lock_waiting(organization.id, [organization.project_id])
        async with baton.transaction("baton_app", organization.id, journaled=False) as elsewhere:
            held = await elsewhere.fetchval(ASK_LOCK, str(organization.id), str(organization.project_id))
            free = await elsewhere.fetchval(ASK_LOCK, str(organization.id), str(other))
        return held, free

    assert await run(organization, hold) == (False, True)  # another unit waits for this project, not for others


async def test_a_restated_standing_ask_keeps_its_new_summary_and_date(repositories: Any, organization: Any) -> None:
    ref = f"lessons:{encode('prj', organization.project_id)}"
    item = InboxItem.new(
        org_id=organization.id,
        member_id=organization.member_id,
        kind=InboxKind.NOTICE,
        ref_type="lessons",
        ref_id=ref,
        summary="Confirm 2 agent lessons for Repo",
        project_id=organization.project_id,
        now=T0,
    )
    await run(organization, lambda: inbox.add(item))

    async def restate() -> None:
        (found,) = await inbox.open_for_ref(organization.id, "lessons", ref)
        assert found.restate("Confirm 1 agent lesson for Repo", T0 + dt.timedelta(hours=1))
        await inbox.save(found)

    await run(organization, restate)
    stored = await run(organization, lambda: inbox.get(organization.id, item.id))
    assert stored is not None
    assert (stored.summary, stored.created_at, stored.done_at) == (
        "Confirm 1 agent lesson for Repo",
        T0 + dt.timedelta(hours=1),
        None,
    )
