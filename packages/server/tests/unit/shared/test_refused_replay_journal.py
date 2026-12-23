"""A lost device's replay refused at sign-in is journaled (EC-15, AB-09), but these refusals come before the rate
limits, so each device's are journaled at most five at once: a stolen token replayed in a loop cannot grow the
organization's chain without bound. The answer stays the same 401, and the problem never names the caller."""

from __future__ import annotations

import json
import uuid

from pyfly.core import Config
from starlette.requests import Request
from starlette.responses import Response

from baton_protocol.problems import ProblemType
from baton_server.configuration import BatonProperties
from baton_server.shared.kernel.errors import Unauthorized
from baton_server.shared.kernel.principal import Principal, RefusedCaller, with_refused_caller
from baton_server.shared.web.security import BatonAuthenticationFilter

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
MEMBER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000000b")
LOST, OTHER = uuid.uuid4(), uuid.uuid4()


class RevokedDevices:
    """Every bearer token resolves to a revoked device's token: 401 naming the device it belonged to."""

    async def authenticate_bearer(self, presented: str, request_id: str) -> Principal:
        device = LOST if presented == "lost" else OTHER
        refused = Unauthorized("The token was revoked.", slug=ProblemType.TOKEN_REVOKED)
        raise with_refused_caller(refused, RefusedCaller(ORG, MEMBER, device))

    async def authenticate_console_cookie(
        self, cookie: str, *, csrf: str | None, mutating: bool, request_id: str
    ) -> Principal:
        raise Unauthorized


class Recorder:
    def __init__(self) -> None:
        self.journaled: list[tuple[uuid.UUID | None, str, str]] = []

    async def refused(self, caller: RefusedCaller, operation: str, slug: str, request_id: str) -> None:
        self.journaled.append((caller.device_id, operation, slug))


def replay(token: str, path: str = "/v1/replay") -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "headers": [(b"authorization", f"Bearer {token}".encode())],
        "query_string": b"",
        "client": ("198.51.100.4", 50000),
    }
    return Request(scope)


async def never_called(request: Request) -> Response:
    raise AssertionError("a refused call never reaches the application")


def authentication(recorder: Recorder) -> BatonAuthenticationFilter:
    properties = Config({"baton": {"profile": "test", "public-url": "http://127.0.0.1:8080"}}).bind(BatonProperties)
    return BatonAuthenticationFilter(RevokedDevices(), properties, recorder)


async def test_a_lost_devices_refused_replays_are_journaled_at_most_five_at_once_and_each_answers_401() -> None:
    recorder = Recorder()
    gate = authentication(recorder)

    answers = [await gate.do_filter(replay("lost"), never_called) for _ in range(8)]

    assert [answer.status_code for answer in answers] == [401] * 8
    assert recorder.journaled == [(LOST, "replaySession", "token-revoked")] * 5
    problem = json.loads(bytes(answers[-1].body))
    assert problem["slug"] == "token-revoked"
    assert str(MEMBER) not in json.dumps(problem)
    assert str(LOST) not in json.dumps(problem)


async def test_another_device_keeps_its_own_count_and_other_operations_journal_nothing() -> None:
    recorder = Recorder()
    gate = authentication(recorder)
    for _ in range(6):
        await gate.do_filter(replay("lost"), never_called)

    await gate.do_filter(replay("other"), never_called)
    await gate.do_filter(replay("other", "/v1/claims"), never_called)

    assert recorder.journaled.count((OTHER, "replaySession", "token-revoked")) == 1
    assert len(recorder.journaled) == 6


class BrokenJournal:
    """The journal cannot be written (the database is down)."""

    async def refused(self, caller: RefusedCaller, operation: str, slug: str, request_id: str) -> None:
        raise ConnectionError("database unavailable")


async def test_a_refusal_whose_journal_entry_cannot_be_written_still_answers_the_refusal() -> None:
    properties = Config({"baton": {"profile": "test", "public-url": "http://127.0.0.1:8080"}}).bind(BatonProperties)
    gate = BatonAuthenticationFilter(RevokedDevices(), properties, BrokenJournal())

    answer = await gate.do_filter(replay("lost"), never_called)

    assert answer.status_code == 401
    assert json.loads(bytes(answer.body))["slug"] == "token-revoked"
