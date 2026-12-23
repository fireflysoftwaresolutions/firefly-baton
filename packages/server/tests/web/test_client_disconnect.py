"""A client that leaves before its request body has arrived, through pyfly's app factory and filter chain: the server
logs it as a disconnect, not as an unhandled error, and the HTTP server metrics count no server error for it.

A forced stop of the server ends every request still in flight the same way, so each one would otherwise be counted
as a 500 with a traceback. The request is driven over ASGI with a body cut short by ``http.disconnect``, as Uvicorn
delivers it when the connection closes, so no socket or timing is involved.
"""

import uuid
from collections.abc import AsyncIterator, MutableMapping
from contextlib import asynccontextmanager
from typing import Any

import pytest
from fastapi import FastAPI
from prometheus_client import REGISTRY
from pydantic import BaseModel, ConfigDict
from pyfly.container import rest_controller
from pyfly.core import Config
from pyfly.security import pre_authorize
from pyfly.testing.slice_context import slice_context
from pyfly.web import Body, Valid, post_mapping, request_mapping

from baton_server.app import web_application
from baton_server.configuration import BatonProperties
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Unauthorized
from baton_server.shared.kernel.principal import CallerAuthenticator, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.web import problems
from baton_server.shared.web.principal import BatonPermissionEvaluator
from baton_server.shared.web.problems import ProblemAdvice
from baton_server.shared.web.security import (
    BatonAuthenticationFilter,
    ConsoleCsrfFilter,
    RateLimitFilter,
    ResponsePolicyFilter,
)

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
TOKEN = "btn_dev_" + "N" * 43 + "_NNNNNN"
ROUTE = "/v1/field-notes"
"""A route of this test alone, so the metric samples read here are this test's."""
METRIC = "http_server_requests_seconds_count"


class NoteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str


@rest_controller
@request_mapping("/v1")
class NotesController:
    @post_mapping("/field-notes", status_code=201)
    @pre_authorize("hasPermission('scope:read')")
    async def add(self, body: Valid[Body[NoteBody]]) -> dict[str, str]:
        if body.text == "fail":
            raise RuntimeError("the note store is gone")
        return {"text": body.text}


class OneCaller(CallerAuthenticator):
    async def authenticate_bearer(self, presented: str, request_id: str) -> Principal:
        if presented != TOKEN:
            raise Unauthorized("The bearer token is not a baton token.")
        return Principal(
            org_id=ORG,
            kind=PrincipalKind.MEMBER,
            scopes=frozenset({Scope.READ}),
            trust=TrustLevel.DEVICE_CLI,
            surface=Surface.LOCAL,
            member_id=uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000000b"),
            token_id=uuid.uuid4(),
        )

    async def authenticate_console_cookie(
        self, cookie: str, *, csrf: str | None, mutating: bool, request_id: str
    ) -> Principal:
        raise Unauthorized("No console session.")


CONFIG = Config(
    {
        "pyfly": {
            "data": {"enabled": False},
            "security": {"csrf": {"enabled": False}},
            "observability": {"metrics": {"enabled": True}},
        },
        "baton": {"profile": "test", "public-url": "http://127.0.0.1:8080"},
    }
)


class RecordedLog:
    """Stands for the problem mapper's logger: each call's level, event and fields, however logging is configured."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def _at(self, level: str) -> Any:
        def record(event: str, **fields: Any) -> None:
            self.events.append({"level": level, "event": event, **fields})

        return record

    def __getattr__(self, level: str) -> Any:
        return self._at(level)


@pytest.fixture
def logged(monkeypatch: pytest.MonkeyPatch) -> RecordedLog:
    recorded = RecordedLog()
    monkeypatch.setattr(problems, "log", recorded)
    return recorded


@asynccontextmanager
async def _started(_: FastAPI) -> AsyncIterator[None]:
    yield


@pytest.fixture
async def app() -> AsyncIterator[FastAPI]:
    async with await slice_context(
        BatonProperties,
        ProblemAdvice,
        BatonPermissionEvaluator,
        ResponsePolicyFilter,
        ConsoleCsrfFilter,
        BatonAuthenticationFilter,
        RateLimitFilter,
        NotesController,
        config=CONFIG,
        overrides={CallerAuthenticator: OneCaller()},
    ) as context:
        yield web_application(context, _started)


async def _post(app: FastAPI, *messages: dict[str, Any]) -> list[MutableMapping[str, Any]]:
    """POST to the route with the body ``messages`` deliver, then a disconnect; what the application sent back."""
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": ROUTE,
        "raw_path": ROUTE.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"127.0.0.1"),
            (b"authorization", f"Bearer {TOKEN}".encode()),
            (b"content-type", b"application/json"),
            (b"content-length", b"400"),
        ],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8080),
    }
    pending = list(messages)
    sent: list[MutableMapping[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return pending.pop(0) if pending else {"type": "http.disconnect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message)

    await app(scope, receive, send)
    return sent


def _statuses() -> dict[str, float]:
    """How many requests to the route the HTTP server metrics counted, by status."""
    counted: dict[str, float] = {}
    for metric in REGISTRY.collect():
        for sample in metric.samples:
            if sample.name == METRIC and sample.labels.get("uri") == ROUTE:
                status = sample.labels["status"]
                counted[status] = counted.get(status, 0.0) + sample.value
    return counted


async def test_a_client_that_leaves_mid_body_is_a_disconnect_not_a_server_error(
    app: FastAPI, logged: RecordedLog
) -> None:
    before = _statuses()
    await _post(app, {"type": "http.request", "body": b'{"text": "half of a no', "more_body": True})

    events = [(entry["level"], entry["event"]) for entry in logged.events]
    assert events == [("info", "client_disconnected")], events
    assert "trace" not in logged.events[0]
    after = _statuses()
    counted = {status: after[status] - before.get(status, 0.0) for status in after}
    assert sum(counted.values()) == 1, f"the request is counted once: {counted}"
    assert not any(status.startswith("5") and count for status, count in counted.items()), counted


async def test_a_real_error_after_the_whole_body_is_still_an_unhandled_500(app: FastAPI, logged: RecordedLog) -> None:
    before = _statuses().get("500", 0.0)
    sent = await _post(app, {"type": "http.request", "body": b'{"text": "fail"}', "more_body": False})

    assert sent[0]["status"] == 500
    (entry,) = logged.events
    assert (entry["level"], entry["event"]) == ("error", "unhandled_error")
    assert entry["trace"].rstrip().endswith("RuntimeError: the note store is gone")
    assert _statuses().get("500", 0.0) - before == 1
