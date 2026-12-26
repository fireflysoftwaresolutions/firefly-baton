"""The agent session the SDK helpers share: the CLI hooks' endpoints, answers, held tokens and offline policy."""

from __future__ import annotations

from typing import Any

import pytest

from baton_sdk import BatonProblemError

DOC = "chapters/2/refunds.md"
CONFLICT = "baton: chapters/2/refunds.md is held by Ana (drafting agent on ana-mbp) since 10:02: refund chapter."


def intent(session: Any, path: str = DOC, *, tool_use_id: str = "call_1") -> Any:
    return session.tool_event("edit.intent", tool="write_section", kind="modify", paths=[path], tool_use_id=tool_use_id)


def done(session: Any, path: str = DOC, *, tool_use_id: str = "call_1") -> Any:
    return session.tool_event("edit.done", tool="write_section", kind="modify", paths=[path], tool_use_id=tool_use_id)


def test_start_opens_a_session_of_its_host_kind_with_the_device_token(baton: Any, open_session: Any) -> None:
    session = open_session(host_kind="openai-agents-sdk", agent_label="research agent")

    assert session.start(host_session_id="run-7") is True

    sent = baton.sent[0]
    assert (sent.method, sent.path, sent.token) == ("POST", "/v1/sessions", baton.device_token)
    assert sent.body["host_kind"] == "openai-agents-sdk"
    assert sent.body["hooks"] == "active"
    assert sent.body["agent_label"] == "research agent"
    assert sent.body["host_session_id"] == "run-7"
    assert sent.body["place"]["source"] == "src_01jfb0q4z6x8n2m4k6h8g0f2d4"
    assert session.session_id == baton.session
    assert session.briefing == baton.briefing


def test_events_carry_the_session_token_and_one_idempotency_key_per_sequence(baton: Any, open_session: Any) -> None:
    session = open_session()
    session.start()

    session.send(intent(session))
    session.send(done(session))

    events = [sent for sent in baton.sent if sent.path.endswith("/events")]
    assert [sent.token for sent in events] == [baton.session_token] * 2
    assert [sent.idempotency_key for sent in events] == [f"{baton.session}:1", f"{baton.session}:2"]
    assert [sent.body["client"]["seq"] for sent in events] == [1, 2]
    assert events[0].body["event"] == "edit.intent"
    assert events[0].body["paths"] == [{"path": DOC, "op": "modify", "is_dir": False}]
    assert events[0].body["tool"] == {"name": "write_section", "kind": "modify"}
    assert events[0].body["host"]["tool_use_id"] == "call_1"


def test_an_edit_inside_another_holders_claim_is_denied_with_the_servers_text(baton: Any, open_session: Any) -> None:
    session = open_session()
    session.start()
    baton.answer_next(decision="deny", text=CONFLICT, options=["wait", "request_handoff", "pick_other_work"])

    reply = session.send(intent(session))

    assert (reply.decision, reply.text) == ("deny", CONFLICT)


def test_a_granted_claim_travels_as_a_held_token_until_it_is_lost(baton: Any, open_session: Any) -> None:
    session = open_session()
    session.start()
    granted = {"path": DOC, "claim": "clm_01jfb0q4z6x8n2m4k6h8g0f2d5", "fencing_token": 1043, "mode": "exclusive"}
    baton.answer_next(granted=[granted])
    session.send(intent(session))
    session.send(intent(session, tool_use_id="call_2"))
    lost = {"claim": granted["claim"], "reason": "expired", "at": "2026-12-22T10:00:00Z", "free": True}
    baton.answer_next(lost=[lost])
    session.send(intent(session, tool_use_id="call_3"))
    session.send(intent(session, tool_use_id="call_4"))

    held = [event["held_tokens"] for event in baton.events()]
    token = {"claim": granted["claim"], "fencing_token": 1043}
    assert held == [[], [token], [token], []]


def test_paths_outside_the_working_folder_are_never_sent(baton: Any, open_session: Any, workspace: Any) -> None:
    session = open_session()
    session.start()

    alone = session.send(intent(session, "../../etc/passwd"))
    mixed = session.tool_event(
        "edit.intent", tool="write_section", kind="modify", paths=[DOC, str(workspace.parent / "x.md")], tool_use_id="c"
    )
    session.send(mixed)

    assert (alone.decision, alone.text) == ("allow", "")
    events = baton.events()
    assert len(events) == 1
    assert events[0]["paths"] == [{"path": DOC, "op": "modify", "is_dir": False}]
    assert events[0]["outside_count"] == 1


def test_a_warning_allows_the_edit_and_reaches_the_model_after_it(baton: Any, open_session: Any) -> None:
    session = open_session()
    session.start()
    baton.answer_next(decision="warn", text=CONFLICT)
    baton.answer_next(text="baton: recorded.")

    before = session.send(intent(session))
    after = session.send(done(session))

    assert (before.decision, before.text) == ("warn", CONFLICT)
    assert after.text == f"{CONFLICT}\nbaton: recorded."


def test_the_first_turn_carries_the_briefing_once(baton: Any, open_session: Any) -> None:
    session = open_session()
    session.start()
    baton.answer_next(text="baton: Ben handed you the pricing table.")

    first = session.send(session.turn_event("turn.start"))
    second = session.send(session.turn_event("turn.start"))

    assert first.text == f"{baton.briefing}\nbaton: Ben handed you the pricing table."
    assert second.text == ""


def test_an_unreachable_baton_fails_open_warns_once_and_rests_for_30_seconds(
    baton: Any, open_session: Any, clock: Any
) -> None:
    session = open_session()
    session.start()
    baton.down = True
    calls_before = len(baton.sent)

    first = session.send(intent(session))
    second = session.send(intent(session, tool_use_id="call_2"))
    calls_while_resting = len(baton.sent)
    clock.now += 31
    baton.down = False
    third = session.send(intent(session, tool_use_id="call_3"))

    assert (first.decision, first.text) == ("allow", "baton unreachable: working uncoordinated")
    assert (second.decision, second.text) == ("allow", "")
    assert calls_while_resting - calls_before == 1
    assert third.decision == "allow"
    assert baton.sent[-1].path.endswith("/events")


def test_a_fail_closed_project_pauses_edits_that_need_a_claim_while_baton_is_unreachable(
    baton: Any, open_session: Any
) -> None:
    baton.started_policy["fail"] = "closed"
    baton.started_policy["exempt_paths"] = ["notes/**"]
    baton.started_policy["fail_closed_contact"] = "ops@example.org"
    session = open_session(project="Pricing study")
    session.start()
    baton.down = True

    paused = session.send(intent(session))
    exempt = session.send(intent(session, "notes/today.md", tool_use_id="call_2"))

    assert paused.decision == "deny"
    assert paused.text == (
        "baton is unreachable and Pricing study requires a claim; edits are paused. Ask an admin: ops@example.org"
    )
    assert exempt.decision == "allow"


def test_an_uncoordinated_session_sends_no_more_events(baton: Any, open_session: Any) -> None:
    baton.coordinated = False
    session = open_session()
    session.start()

    reply = session.send(intent(session))

    assert (reply.decision, reply.text) == ("allow", "")
    assert baton.events() == []


def test_end_releases_the_session_once_with_the_session_token(baton: Any, open_session: Any) -> None:
    session = open_session()
    session.start()

    session.end()
    session.end()

    ends = [sent for sent in baton.sent if sent.path.endswith(":end")]
    assert len(ends) == 1
    assert ends[0].token == baton.session_token
    assert ends[0].body == {"reason": "host_end"}


def test_a_start_that_issues_no_session_token_acts_with_the_start_token(baton: Any, open_session: Any) -> None:
    baton.issues_session_token = False
    session = open_session(token=baton.delegated_token)
    session.start()
    baton.answer_next(decision="deny", text=CONFLICT)

    reply = session.send(intent(session))
    session.end()

    assert (reply.decision, reply.text) == ("deny", CONFLICT), "the server checks the edit; no 401 lets it through"
    calls = [(sent.path.rsplit("/", 1)[-1], sent.token) for sent in baton.sent]
    assert calls == [
        ("sessions", baton.delegated_token),
        ("events", baton.delegated_token),
        (f"{baton.session}:end", baton.delegated_token),
    ]


def test_a_session_that_could_not_start_starts_at_the_next_event_after_the_rest(
    baton: Any, open_session: Any, clock: Any
) -> None:
    session = open_session()
    baton.down = True
    assert session.start() is False
    baton.down = False

    resting = session.send(intent(session))
    clock.now += 31
    session.send(intent(session, tool_use_id="call_2"))

    assert resting.decision == "allow"
    events = f"/v1/sessions/{baton.session}/events"
    assert [sent.path for sent in baton.sent] == ["/v1/sessions", "/v1/sessions", events]


def test_a_refused_start_raises_the_problem(baton: Any, open_session: Any) -> None:
    baton.refuse_start = "surface-disabled"
    session = open_session()

    with pytest.raises(BatonProblemError) as refused:
        session.start()

    assert refused.value.slug == "surface-disabled"


def test_a_path_baton_would_refuse_cannot_hide_a_claimed_one(baton: Any, open_session: Any) -> None:
    session = open_session()
    session.start()
    baton.answer_next(decision="deny", text=CONFLICT)
    hostile = session.tool_event(
        "edit.intent",
        tool="write_section",
        kind="modify",
        paths=[DOC, "chapters/" + "x" * 5000 + ".md"],
        tool_use_id="call_1",
    )

    reply = session.send(hostile)

    assert reply.decision == "deny"
    assert [entry["path"] for entry in baton.events()[0]["paths"]] == [DOC]
