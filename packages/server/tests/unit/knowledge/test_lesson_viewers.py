"""A viewer of a project recalls its lessons and writes none of them (ADR 0048, D200): creating, changing, recurring,
superseding, retiring, merging and confirming a project's lesson answer 403 ``forbidden`` to a member whose role in
the project is viewer. Carl leads another team, so he views the organization-visible project."""

from collections.abc import Awaitable, Callable

import pytest

from baton_server.knowledge.application.lessons import LessonText
from baton_server.knowledge.domain.lessons import LessonAnchors
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden
from packages.server.tests.unit.knowledge.test_knowledge_services import CARL, WHY, Harness, principal


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    return built


async def test_a_viewer_records_no_lesson_in_the_project(harness: Harness) -> None:
    with pytest.raises(Forbidden):
        await harness.lessons.create_lesson(
            principal(CARL),
            scope_kind="project",
            project_id=harness.project,
            initiative_id=None,
            title="Run the migration test",
            kind="mistake",
            severity="high",
            texts=LessonText(prevention="Run the migration test before you push."),
            anchors=LessonAnchors.of(files=["migrations/**"]),
        )
    assert harness.entries("lesson.recorded") == []


WRITES: dict[str, Callable[[Harness, str, str], Awaitable[object]]] = {
    "update": lambda h, ref, _: h.lessons.update_lesson(principal(CARL), ref, based_on=1, why=WHY, severity="low"),
    "recur": lambda h, ref, _: h.lessons.recur_lesson(principal(CARL), ref, evidence="seen in CI", session_id=None),
    "supersede": lambda h, ref, other: h.lessons.supersede_lesson(principal(CARL), ref, by=other, reason=WHY),
    "retire": lambda h, ref, _: h.lessons.retire_lesson(principal(CARL), ref, reason=WHY),
    "merge": lambda h, ref, other: h.lessons.merge_lessons(principal(CARL), keep=ref, merge=[other], reason=WHY),
    "confirm": lambda h, ref, _: h.lessons.confirm_lesson(principal(CARL, TrustLevel.CONSOLE), ref, based_on=1),
}


@pytest.mark.parametrize("write", sorted(WRITES))
async def test_a_viewer_changes_no_lesson_of_the_project(harness: Harness, write: str) -> None:
    ref, other = await harness.lesson(), await harness.lesson()
    before = await harness.lessons.lesson(principal(CARL), ref)
    with pytest.raises(Forbidden):
        await WRITES[write](harness, ref, other)
    after = await harness.lessons.lesson(principal(CARL), ref)
    assert (after.version, after.status, after.occurrences) == (before.version, before.status, before.occurrences)
