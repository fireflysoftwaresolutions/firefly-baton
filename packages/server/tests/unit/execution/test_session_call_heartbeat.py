"""Every REST call with a session token is its session's heartbeat (ADR 0037 decision 3), at most once every 15
seconds per session on a replica (D358): an SDK-driven session that calls many times a minute moves its session row
a few times a minute, not once per call. The calls that beat on their own (the heartbeat, the end, the hook events,
the replay and ``/mcp``) never beat here, and a device token never does.

The filter runs as the server runs it, with the caller's principal in the security context; the command gateway is
replaced by one that records the sessions it was asked to touch, and the clock by one the test moves.
"""

import uuid
from typing import Any

import pytest
from pyfly.security.context_holder import SecurityContextHolder
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response

from baton_server.execution.adapters.web.heartbeat import BEAT_EVERY_SECONDS, BeatThrottle, SessionCallHeartbeat
from baton_server.execution.application.commands import TouchSession
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.web.principal import security_context_for
from packages.server.tests.unit.execution.world import device_principal, session_principal

SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000e5e1")
OTHER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000e5e2")


class Gateway:
    """Stands for the command gateway: the sessions it was asked to touch, in order."""

    def __init__(self, error: Exception | None = None) -> None:
        self.touched: list[uuid.UUID] = []
        self.error = error

    async def run(self, command: Any, answer: Any, *, call: Any) -> None:
        assert isinstance(command, TouchSession)
        self.touched.append(command.session_id)
        if self.error is not None:
            raise self.error


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def heartbeat(gateway: Gateway, clock: Clock) -> SessionCallHeartbeat:
    beats = SessionCallHeartbeat(gateway)  # pyright: ignore[reportArgumentType] - the gateway's run is all it calls
    beats.throttle = BeatThrottle(clock=clock)
    return beats


async def call(beats: SessionCallHeartbeat, principal: Principal, path: str) -> Response:
    request = Request({"type": "http", "method": "GET", "path": path, "headers": [], "query_string": b""})

    async def answered(_: Request) -> Response:
        return PlainTextResponse("ok")

    with SecurityContextHolder.using(security_context_for(principal)):
        return await beats.do_filter(request, answered)


@pytest.mark.parametrize(
    "path",
    [
        "/v1/sessions/ses_01jhg2c5ka7e8stxr7b9mq4v3d/heartbeat",
        "/v1/sessions/ses_01jhg2c5ka7e8stxr7b9mq4v3d:end",
        "/v1/sessions/ses_01jhg2c5ka7e8stxr7b9mq4v3d/events",
        "/v1/git-events",
        "/v1/replay",
        "/mcp",
        "/mcp/",
        "/mcp/messages",
    ],
)
async def test_a_call_that_beats_on_its_own_is_left_alone(path: str) -> None:
    gateway = Gateway()
    answer = await call(heartbeat(gateway, Clock()), session_principal(SESSION), path)
    assert (answer.status_code, gateway.touched) == (200, [])


@pytest.mark.parametrize(
    "path",
    [
        "/v1/sessions/ses_01jhg2c5ka7e8stxr7b9mq4v3d/briefing",
        "/v1/sessions/ses_01jhg2c5ka7e8stxr7b9mq4v3d/lanes/lne_01jhg2c5ka7e8stxr7b9mq4v3e:end",
        "/v1/sessions/ses_01jhg2c5ka7e8stxr7b9mq4v3d/status",
        "/v1/sessions/ses_01jhg2c5ka7e8stxr7b9mq4v3d",
        "/v1/runs",
        "/v1/replays",
        "/mcpx",
    ],
)
async def test_any_other_call_of_a_session_token_beats(path: str) -> None:
    gateway = Gateway()
    await call(heartbeat(gateway, Clock()), session_principal(SESSION), path)
    assert gateway.touched == [SESSION]


async def test_a_device_tokens_call_never_beats() -> None:
    gateway = Gateway()
    await call(heartbeat(gateway, Clock()), device_principal(), "/v1/runs")
    assert gateway.touched == []


async def test_a_session_beats_at_most_once_every_fifteen_seconds_on_a_replica() -> None:
    gateway, clock = Gateway(), Clock()
    beats = heartbeat(gateway, clock)
    await call(beats, session_principal(SESSION), "/v1/runs")
    clock.now += BEAT_EVERY_SECONDS - 0.5
    await call(beats, session_principal(SESSION), "/v1/runs")  # within 15 s: the call is served, no beat
    await call(beats, session_principal(OTHER), "/v1/runs")  # another session beats on its own count
    clock.now += 0.5
    await call(beats, session_principal(SESSION), "/v1/runs")  # 15 s after its beat: it beats again
    assert BEAT_EVERY_SECONDS == 15
    assert gateway.touched == [SESSION, OTHER, SESSION]


async def test_a_session_that_ended_leaves_the_call_to_answer_on_its_own_terms() -> None:
    gateway = Gateway(NotFound("session"))
    answer = await call(heartbeat(gateway, Clock()), session_principal(SESSION), "/v1/runs")
    assert (answer.status_code, gateway.touched) == (200, [SESSION])


def test_the_throttle_forgets_sessions_whose_beat_is_older_than_fifteen_seconds() -> None:
    clock = Clock()
    throttle = BeatThrottle(clock=clock)
    assert [throttle.due(SESSION), throttle.due(SESSION)] == [True, False]
    clock.now += BEAT_EVERY_SECONDS
    assert throttle.due(OTHER)
    assert throttle.tracked() == 1  # the session's mark went as the other session beat 15 s later
    assert throttle.due(SESSION)
