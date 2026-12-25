"""A lesson an agent records reaches only its author's sessions until a person confirms it (the knowledge context's
trust rule): an agent cannot plant instructions in everyone else's sessions on its own."""

from __future__ import annotations

from typing import Any

import pytest

from e2e.harness.mcp_client import connect
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import hook_event, journal, only, session_handle

TITLE = "Refund amounts are integers of cents"
PREVENTION = "Keep refund amounts in integer cents end to end; never round a float."


def edit_answer(seat: Seat, host_session_id: str, session: str, path: str, seq: int) -> dict[str, Any]:
    """The server's hook answer to one edit intent of the session (what the CLI hands to the host)."""
    event = hook_event("edit.intent", host_session_id=host_session_id, seq=seq, paths=[path])
    return dict(seat.api.call("postSessionEvent", path={"sessionId": session}, body=event).expect(200).json())


def recalled(answer: dict[str, Any], lesson: str) -> list[dict[str, Any]]:
    return [one for one in answer["lessons"] if one["lesson"] == lesson]


@pytest.mark.criteria("AC-184")
async def test_an_agents_lesson_reaches_only_its_author_until_a_person_confirms_it(
    acme: Acme, ana: Seat, ben: Seat
) -> None:
    lea = acme.members["lea"]
    anas_agent, bens_agent = ana.host("claude-code"), ben.host("claude-code")
    anas_session, bens_session = session_handle(anas_agent.start()), session_handle(bens_agent.start())
    async with connect(f"{acme.server_url}/mcp", version="2025-11-25", token=ana.device.login.token) as client:
        recorded = await client.call(
            "baton_lesson_record",
            {
                "session": anas_session,
                "lesson": {
                    "scope": {"kind": "project", "project": acme.project().id},
                    "title": TITLE,
                    "kind": "bug",
                    "severity": "medium",
                    "prevention": PREVENTION,
                    "anchors": {"files": ["src/api/**"]},
                },
            },
        )
    assert not recorded.is_error, recorded.text
    lesson = recorded.structured or {}

    anas = edit_answer(ana, anas_agent.session_id, anas_session, "src/api/users.py", 101)
    bens_first = edit_answer(ben, bens_agent.session_id, bens_session, "src/api/users.py", 101)
    assert len(recalled(anas, lesson["id"])) == 1
    assert recalled(bens_first, lesson["id"]) == []

    lea.api.call("confirmLesson", path={"lessonId": lesson["id"]}, body={"base_version": lesson["version"]}).expect(200)
    bens_later = edit_answer(ben, bens_agent.session_id, bens_session, "src/api/refunds.py", 102)

    shown = only(recalled(bens_later, lesson["id"]), "recall of the confirmed lesson in Ben's answer")
    assert shown["prevention"]["text"] == PREVENTION
    assert shown["prevention"]["author"]["id"] == ana.device.owner.id
    assert shown["recorded_trust"] == "mcp_device"  # recorded by an agent, not by a person
    assert shown["confirmed_by"] == lea.id
    confirmed = only(journal(lea.api, type="lesson.confirmed"), "lesson.confirmed entry")
    assert confirmed["attribution"]["member"]["id"] == lea.id


@pytest.mark.criteria("AC-112")
async def test_a_lesson_anchored_on_migrations_is_recalled_at_the_first_edit_of_one_and_not_again_within_the_hour(
    acme: Acme, ana: Seat, ben: Seat
) -> None:
    """AC-112 (R29.3; the hour itself is test_knowledge_services.py's, on a fixed clock): Ben's confirmed lesson
    anchored on ``**/migrations/*.py`` comes back with its title and prevention when Ana's agent edits
    ``db/migrations/0042.py``, and the next edit of it within the hour brings nothing back."""
    lea = acme.members["lea"]
    bens_agent, anas_agent = ben.host("claude-code"), ana.host("claude-code")
    bens_session, anas_session = session_handle(bens_agent.start()), session_handle(anas_agent.start())
    title, prevention = "Migrations run forward only", "Write a new migration; never edit one that ran."
    async with connect(f"{acme.server_url}/mcp", version="2025-11-25", token=ben.device.login.token) as client:
        recorded = await client.call(
            "baton_lesson_record",
            {
                "session": bens_session,
                "lesson": {
                    "scope": {"kind": "project", "project": acme.project().id},
                    "title": title,
                    "kind": "bug",
                    "severity": "high",
                    "prevention": prevention,
                    "anchors": {"files": ["**/migrations/*.py"]},
                },
            },
        )
    assert not recorded.is_error, recorded.text
    lesson = recorded.structured or {}
    lea.api.call("confirmLesson", path={"lessonId": lesson["id"]}, body={"base_version": lesson["version"]}).expect(200)

    first = edit_answer(ana, anas_agent.session_id, anas_session, "db/migrations/0042.py", 201)
    again = edit_answer(ana, anas_agent.session_id, anas_session, "db/migrations/0042.py", 202)

    shown = only(recalled(first, lesson["id"]), "the lesson in the first edit's answer")
    assert (shown["title"], shown["prevention"]["text"]) == (title, prevention)
    assert recalled(again, lesson["id"]) == []
