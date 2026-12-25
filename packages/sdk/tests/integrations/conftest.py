"""A small stand-in for the three baton endpoints the SDK helpers call: startSession, postSessionEvent, endSession.

It answers like the server does (contracts/hooks.md, "Endpoints" and "Answers"), records every request with its
token, idempotency key and body, and can be switched off to act as an unreachable server.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

ORIGIN = "https://baton.example.org"
DEVICE_TOKEN = "btn_dev_device-secret"  # noqa: S105 (a test token)
DELEGATED_TOKEN = "btn_del_delegated-secret"  # noqa: S105 (a test token)
SESSION_TOKEN = "btn_ses_session-secret"  # noqa: S105 (a test token)
SESSION = "ses_01jfb0q4z6x8n2m4k6h8g0f2d4"
BRIEFING = "baton session: ses_01jfb0q4z6x8n2m4k6h8g0f2d4\nAna holds chapters/2/** (refund chapter)."


def answer(**fields: Any) -> dict[str, Any]:
    """A ``HookAnswer`` with every field present, as the server sends it."""
    base: dict[str, Any] = {
        "decision": "allow",
        "text": "",
        "conflicts": [],
        "options": [],
        "granted": [],
        "lost": [],
        "notices": [],
        "lessons": [],
        "session": {"id": SESSION, "state": "active", "lease_end": 600},
        "policy": None,
        "coordinated": True,
    }
    base.update(fields)
    return base


def policy(**fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "version": 3,
        "enforcement": "enforce",
        "fail": "open",
        "auto_claim": True,
        "kinds_needing_claims": ["path", "item", "named"],
        "exempt_paths": [],
        "shared_paths": [],
        "path_case": "sensitive",
        "cache_ttl_seconds": 300,
    }
    base.update(fields)
    return base


@dataclass
class Sent:
    method: str
    path: str
    token: str | None
    idempotency_key: str | None
    body: Any
    raw: bytes


@dataclass
class FakeBaton:
    """Queue answers for the next events with :meth:`answer_next`; an empty queue answers ``allow``.

    ``issues_session_token`` off answers the start as the server answers a delegated token's: a deviceless session
    with no session token, in which the start token itself acts."""

    origin = ORIGIN
    device_token = DEVICE_TOKEN
    delegated_token = DELEGATED_TOKEN
    session_token = SESSION_TOKEN
    session = SESSION
    briefing = BRIEFING

    started_policy: dict[str, Any] | None = field(default_factory=policy)
    coordinated: bool = True
    down: bool = False
    refuse_start: str | None = None
    issues_session_token: bool = True
    sent: list[Sent] = field(default_factory=list)
    answers: list[dict[str, Any]] = field(default_factory=list)

    def answer_next(self, **fields: Any) -> None:
        self.answers.append(answer(**fields))

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def events(self) -> list[dict[str, Any]]:
        return [sent.body for sent in self.sent if sent.path.endswith("/events")]

    def _handle(self, request: httpx.Request) -> httpx.Response:
        authorization = request.headers.get("authorization", "")
        body = json.loads(request.content) if request.content else None
        self.sent.append(
            Sent(
                request.method,
                request.url.path,
                authorization.removeprefix("Bearer ") or None,
                request.headers.get("idempotency-key"),
                body,
                request.content,
            )
        )
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        if not authorization:
            problem = {"type": "https://baton.firefly.dev/problems/unauthorized", "title": "Unauthorized"}
            return httpx.Response(401, json={**problem, "status": 401})
        path = request.url.path
        if path == "/v1/sessions":
            return self._start()
        if path == f"/v1/sessions/{SESSION}/events":
            return httpx.Response(200, json=self.answers.pop(0) if self.answers else answer())
        if path == f"/v1/sessions/{SESSION}:end":
            return httpx.Response(202)
        return httpx.Response(404, json={"type": "https://baton.firefly.dev/problems/not-found", "status": 404})

    def _start(self) -> httpx.Response:
        if self.refuse_start is not None:
            problem = {"type": f"https://baton.firefly.dev/problems/{self.refuse_start}", "title": "refused"}
            return httpx.Response(403, json={**problem, "status": 403})
        started = {
            "session": {"id": SESSION, "host_kind": "claude-agent-sdk", "state": "active"},
            "session_token": {"token": SESSION_TOKEN, "token_info": {}} if self.issues_session_token else None,
            "answer": answer(text=BRIEFING, policy=self.started_policy, coordinated=self.coordinated),
            "briefing": {"session": SESSION, "coordinated": self.coordinated, "text": BRIEFING},
            "resumed": False,
            "lost_claims": [],
        }
        return httpx.Response(201, json=started)


@dataclass
class Clock:
    now: float = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def baton() -> FakeBaton:
    return FakeBaton()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def workspace(tmp_path: Any) -> Any:
    """A working folder with one existing document, so a Write tells a new file from a changed one."""
    (tmp_path / "chapters" / "2").mkdir(parents=True)
    (tmp_path / "chapters" / "2" / "refunds.md").write_text("# Refunds\n", encoding="utf-8")
    return tmp_path


@pytest.fixture
def open_session(baton: FakeBaton, clock: Clock, workspace: Any) -> Callable[..., Any]:
    """A factory of agent sessions against the fake server, rooted in ``workspace``."""
    from baton_sdk.integrations import BatonAgentSession

    def make(token: str = DEVICE_TOKEN, **options: Any) -> Any:
        settings: dict[str, Any] = {
            "host_kind": "claude-agent-sdk",
            "root": workspace,
            "place": {"source": "src_01jfb0q4z6x8n2m4k6h8g0f2d4", "part": {"kind": "folder", "label": "chapters"}},
            "agent_label": "drafting agent",
            "transport": baton.transport(),
            "monotonic": clock,
            **options,
        }
        return BatonAgentSession(ORIGIN, token, **settings)

    return make
