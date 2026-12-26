"""Lessons (contracts/mcp.md: ``baton_lessons_recall``, ``baton_lesson_record``).

``baton_lessons_recall`` sends ``recallLessons``, which records the recall and changes no work state (OQ-25);
another member's lesson comes back only when a person stands behind it (D47), which the knowledge context decides.
Recalled lessons are instructions by design, so each reaches the model framed with its author.
``baton_lesson_record`` sends ``createLesson``, or ``recurLesson`` with ``recur`` and its evidence.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from pyfly.container import component

from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import Lines, name, quoted
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.integration.mcp.tools.support import model
from baton_server.knowledge.adapters.web.controller import anchors_of
from baton_server.knowledge.adapters.web.models import LessonCreate
from baton_server.knowledge.application.commands import CreateLesson, RecallLessons, RecurLesson
from baton_server.knowledge.application.lessons import LessonText
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.web.representation import body_id


def lesson_lines(lesson: Mapping[str, Any]) -> list[str]:
    lines = [
        f"- {name(lesson.get('id'))} {name(lesson.get('title'), 200)} ({name(lesson.get('severity'))}, "
        f"{name(lesson.get('kind'))})"
    ]
    if lesson.get("prevention"):
        lines.append(f"  Prevention: {quoted(lesson['prevention'], 400)}")
    return lines


def recalled_lines(recalled: Mapping[str, Any]) -> list[str]:
    """One recalled lesson (``LessonRecall``): its id and title, the anchor it matched, how it reached baton, and
    its prevention framed with its author."""
    lines = [
        f"- {name(recalled.get('lesson'))} {name(recalled.get('title'), 200)} "
        f"(matched {name(recalled.get('anchor_kind'))} {name(recalled.get('anchor'), 200)}; "
        f"recorded via {name(recalled.get('recorded_trust'))})"
    ]
    if recalled.get("prevention"):
        lines.append(f"  Prevention: {quoted(recalled['prevention'], 400)}")
    elif recalled.get("prevention_kind"):  # an imported lesson prevented by a kind, with no text of its own (D223)
        reference = f", {name(recalled['prevention_ref'], 200)}" if recalled.get("prevention_ref") else ""
        lines.append(f"  Prevention: {name(recalled['prevention_kind'])}{reference}")
    return lines


def recall_text(recall: Mapping[str, Any], budget: int) -> str:
    lessons = cast("list[Mapping[str, Any]]", recall.get("lessons") or [])
    lines = Lines(budget).add(f"{len(lessons)} lessons apply." if lessons else "No lessons apply.")
    for lesson in lessons:
        lines.extend(recalled_lines(lesson))
    return lines.text()


@component
class KnowledgeTools(ToolSet):
    def __init__(self, kit: ToolKit) -> None:
        self._kit = kit

    def tools(self) -> Mapping[str, ToolFunction]:
        return {"baton_lessons_recall": self.recall, "baton_lesson_record": self.record}

    async def recall(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        command = RecallLessons(
            call.principal,
            session_id=session,
            project_id=None,
            paths=call.strings("paths"),
            commands=call.strings("commands"),
            errors=call.strings("errors"),
            kind_of_work=call.text("kind_of_work"),
            limit=None,
        )
        recall = await self._kit.send(call, command)
        return ToolAnswer(recall, recall_text(recall, call.spec.text_budget), position_meta())

    async def record(self, call: ToolCall) -> ToolAnswer:
        session = await self._kit.session(call)
        recur, lesson = call.text("recur"), call.mapping("lesson")
        if (recur is None) == (not lesson):
            raise ValidationFailed("Record a lesson, or recur one.", errors=[("/lesson", "lesson or recur")])
        if recur is not None:
            evidence = call.text("evidence")
            if evidence is None:
                raise ValidationFailed("A recurrence has its evidence.", errors=[("/evidence", "required")])
            recurred = await self._kit.send(call, RecurLesson(call.principal, recur, evidence, session_id=session))
            text = Lines(1500).add(f"Counted a recurrence of lesson {name(recur)}.").extend(lesson_lines(recurred))
            return ToolAnswer(recurred, text.text(), position_meta())
        body = model(LessonCreate, lesson, "/lesson")
        command = CreateLesson(
            call.principal,
            scope_kind=body.scope.kind,
            title=body.title,
            kind=body.kind,
            severity=body.severity,
            texts=LessonText(body.happened, body.cause, body.fix, body.prevention, body.detection),
            anchors=anchors_of(body.anchors),
            project_id=body_id(body.scope.project, "prj", "/lesson/scope/project"),
            initiative_id=body_id(body.scope.initiative, "ini", "/lesson/scope/initiative"),
        )
        created = await self._kit.send(call, command)
        text = Lines(1500).add("Recorded lesson:").extend(lesson_lines(created))
        return ToolAnswer(created, text.text(), position_meta())
