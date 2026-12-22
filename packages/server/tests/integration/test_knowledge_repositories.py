"""The knowledge context's repositories against its ports, in units of a started pyfly context, on the real schema:
lessons with their texts and anchors, listed newest first within what the reader may see, counted and recalled;
and the recall marks that keep a lesson from repeating within the hour.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.journal.adapters.persistence import TextRepository
from baton_server.journal.domain.entries import StoredText
from baton_server.knowledge.adapters.persistence.knowledge import SqlLessons, SqlRecallMarks
from baton_server.knowledge.application.ports import LessonQuery, LessonRepository, RecallMarks
from baton_server.knowledge.domain.lessons import Lesson, LessonAnchors, LessonStatus, ScopeKind, Severity
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.units import in_unit, slice_of

T0 = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)

lessons = SqlLessons()
marks = SqlRecallMarks()
texts = TextRepository()


@pytest.fixture
async def knowledge(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlLessons, SqlRecallMarks, TextRepository, pool_size=3) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "knowledge")


async def run(org: Any, work: Any) -> Any:
    return await in_unit(settings(org), work)


async def stored(org: Any, field: str, body: str) -> TextField:
    text = StoredText.commit(uuid.uuid4(), TextField(field, body, org.member_id))
    await texts.add(org.id, text)
    return TextField(field, body, org.member_id, text_id=text.id, commitment=text.commitment)


async def lesson_of(org: Any, number: int, **changes: Any) -> Lesson:
    values: dict[str, Any] = {
        "id": uuid.UUID(int=number, version=4),
        "org_id": org.id,
        "human_id": f"L-{number:012d}",
        "scope_kind": ScopeKind.PROJECT,
        "project_id": org.project_id,
        "initiative_id": None,
        "title": f"Lesson {number}",
        "kind": "pitfall",
        "severity": Severity.MEDIUM,
        "prevention": await stored(org, "prevention", f"Prevent {number}"),
        "first_seen": dt.date(2026, 12, 1),
        "last_seen": dt.date(2026, 12, 21),
        "created_at": T0 + dt.timedelta(minutes=number),
        "recorded_trust": TrustLevel.DEVICE_CLI,
        "recorded_by_member_id": org.member_id,
    }
    values.update(changes)
    return Lesson(**values)


def test_the_context_binds_the_knowledge_ports_to_their_repositories(knowledge: ApplicationContext) -> None:
    ports = {LessonRepository: SqlLessons, RecallMarks: SqlRecallMarks}
    assert {port: type(knowledge.get_bean(port)) for port in ports} == ports


async def test_a_lesson_keeps_its_texts_and_anchors_and_a_stale_save_is_refused(
    knowledge: Any, organization: Any
) -> None:
    async def make() -> Lesson:
        lesson = await lesson_of(
            organization,
            1,
            happened=await stored(organization, "happened", "The test flaked"),
            cause=await stored(organization, "cause", "Tied order"),
            anchors=LessonAnchors(files=("tests/**",), commands=("pytest",), errors=("At index 0",)),
        )
        await lessons.add(lesson)
        return lesson

    made = await run(organization, make)
    found = await run(organization, lambda: lessons.get_by_human_id(organization.id, made.human_id))
    assert (found.prevention.text, found.happened.text, found.cause.text, found.fix) == (
        "Prevent 1",
        "The test flaked",
        "Tied order",
        None,
    )
    assert (found.anchors, found.shared, found.recorded_trust) == (made.anchors, True, TrustLevel.DEVICE_CLI)
    found.status, found.occurrences, found.version = LessonStatus.PREVENTED, 2, 2
    await run(organization, lambda: lessons.save(found, based_on=1))
    again = await run(organization, lambda: lessons.get(organization.id, made.id))
    assert (again.status, again.occurrences, again.version) == (LessonStatus.PREVENTED, 2, 2)
    with pytest.raises(StaleVersion):
        await run(organization, lambda: lessons.save(found, based_on=1))
    names = await run(organization, lambda: lessons.human_ids(organization.id, [made.id, uuid.uuid4()]))
    assert names == {made.id: made.human_id}


async def test_an_imported_lesson_prevented_by_a_kind_and_a_reference_is_kept_without_a_text(
    knowledge: Any, organization: Any
) -> None:
    async def make() -> Lesson:
        lesson = await lesson_of(
            organization, 2, prevention=None, prevention_kind="check", prevention_ref="tests/test_migrations.py"
        )
        await lessons.add(lesson)
        return lesson

    made = await run(organization, make)
    found = await run(organization, lambda: lessons.get(organization.id, made.id))
    assert (found.prevention, found.prevention_kind, found.prevention_ref) == (
        None,
        "check",
        "tests/test_migrations.py",
    )


async def test_lessons_are_listed_newest_first_within_reach_filtered_counted_and_recalled(
    baton: Any, knowledge: Any, organization: Any
) -> None:
    hidden, initiative = uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, 'org/hidden', 'Hidden', $3)",
            organization.id,
            hidden,
            organization.team_id,
        )
        await connection.execute(
            "INSERT INTO initiatives (org_id, id, slug, name) VALUES ($1, $2, 'launch', 'Launch')",
            organization.id,
            initiative,
        )

    async def make() -> None:
        for lesson in [
            await lesson_of(organization, 1),
            await lesson_of(organization, 2, scope_kind=ScopeKind.GLOBAL, project_id=None, title="Global 100% rule"),
            await lesson_of(organization, 3, project_id=hidden),
            await lesson_of(
                organization, 4, scope_kind=ScopeKind.INITIATIVE, project_id=None, initiative_id=initiative
            ),
            await lesson_of(
                organization,
                5,
                status=LessonStatus.RETIRED,
                recorded_trust=TrustLevel.DEVICE_HOOK,
                recorded_by_member_id=None,
            ),
        ]:
            await lessons.add(lesson)

    await run(organization, make)
    visible = LessonQuery(
        visible_projects=frozenset({organization.project_id}), visible_initiatives=frozenset({initiative})
    )

    async def listed(**filters: Any) -> tuple[list[int], int]:
        query = dataclasses.replace(visible, **filters)
        found, cursor = [], None
        while True:
            page = await run(
                organization, lambda cursor=cursor: lessons.list(organization.id, query, PageRequest.of(2, cursor))
            )
            found += [lesson.id.int & 0xFF for lesson in page.items]
            if page.next_cursor is None:
                break
            cursor = page.next_cursor
        return found, await run(organization, lambda: lessons.count(organization.id, query))

    assert await listed() == ([5, 4, 2, 1], 4)  # never the hidden project's
    assert await listed(shared=False) == ([5], 1)  # a hook's lesson nobody confirmed
    assert await listed(scope=ScopeKind.GLOBAL) == ([2], 1)
    assert await listed(text="100%") == ([2], 1)
    assert await listed(status=LessonStatus.RETIRED) == ([5], 1)
    assert await listed(recorded_trust=TrustLevel.DEVICE_HOOK) == ([5], 1)
    active = await run(organization, lambda: lessons.active(organization.id, [organization.project_id], []))
    assert [lesson.id.int & 0xFF for lesson in active] == [2, 1]  # global and the project's; retired never
    everywhere = await run(organization, lambda: lessons.active(organization.id, [hidden], [initiative]))
    assert [lesson.id.int & 0xFF for lesson in everywhere] == [4, 3, 2]


async def test_recall_marks_move_forward_only_and_tell_what_a_session_saw_lately(
    baton: Any, knowledge: Any, organization: Any
) -> None:
    session = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id) "
            "VALUES ($1, $2, $3, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes', $4)",
            organization.id,
            session,
            organization.agent_id,
            organization.member_id,
        )

    async def make() -> list[uuid.UUID]:
        made = [await lesson_of(organization, 1), await lesson_of(organization, 2)]
        for lesson in made:
            await lessons.add(lesson)
        return [lesson.id for lesson in made]

    seen, unseen = await run(organization, make)
    await run(organization, lambda: marks.mark(organization.id, session, [seen], T0 + dt.timedelta(minutes=30)))
    await run(organization, lambda: marks.mark(organization.id, session, [seen], T0))  # a replay never moves back

    async def recent(since: dt.datetime) -> set[uuid.UUID]:
        return await run(organization, lambda: marks.recent(organization.id, session, [seen, unseen], since))

    assert await recent(T0 + dt.timedelta(minutes=10)) == {seen}
    assert await recent(T0 + dt.timedelta(minutes=31)) == set()
