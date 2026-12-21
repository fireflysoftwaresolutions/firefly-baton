"""The typed HTTP client of the firefly baton REST API (contracts/openapi.yaml, ADR 0014).

- **Typed.** Each operation takes and returns the generated :mod:`baton_sdk.models`.
- **Idempotent mutations.** Every POST, PUT, PATCH and DELETE carries an ``Idempotency-Key``: the caller's, or one
  generated per call and reused by its retries, so a retried call never applies twice.
- **Retries** on network errors, 429 (honoring ``Retry-After``), 502, 503 and 504, with exponential backoff.
- **Timeouts:** 3 seconds to connect and 10 to read by default.
- **Problem details.** A 4xx or 5xx answer raises :class:`BatonProblemError` with the RFC 9457 body and its ``slug``;
  a failure to reach the server raises :class:`BatonUnavailableError`.
- **Never a redirect**, so a token never reaches another origin; **TLS is always verified** (custom CAs through
  ``SSL_CERT_FILE`` and ``SSL_CERT_DIR``).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from types import TracebackType
from typing import Any, TypeVar, cast

import httpx

from baton_sdk.models import (
    CheckRequest,
    CheckResult,
    Claim,
    ClaimOutcome,
    ClaimPage,
    ClaimRequest,
    ClaimTokenBody,
    DeviceCodeRequest,
    DeviceCodeResponse,
    DeviceTokenResponse,
    GitEvent,
    Handoff,
    HandoffCreate,
    HandoffPage,
    Heartbeat,
    HeartbeatResult,
    HookAnswer,
    HookEvent,
    ItemTransition,
    Me,
    Meta,
    OAuthError,
    Problem,
    ProjectResolution,
    ReplayBatch,
    ReplayResult,
    Session,
    SessionEnd,
    SessionPage,
    SessionStarted,
    SessionStartRequest,
    Token,
    TokenRevoke,
    TracePage,
    WhoReport,
    WorkItem,
    WorkItemCreate,
    WorkItemPage,
    WorkItemUpdate,
)

T = TypeVar("T")
_MUTATIONS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_RETRY_STATUSES = frozenset({429, 502, 503, 504})
DEFAULT_TIMEOUT = httpx.Timeout(10.0, connect=3.0)
USER_AGENT = "baton-sdk"


class BatonError(Exception):
    """Something went wrong talking to baton."""


class BatonUnavailableError(BatonError):
    """baton could not be reached, or kept answering that it is unavailable, after the retries."""


class BatonProblemError(BatonError):
    """baton answered with RFC 9457 problem details."""

    def __init__(self, status: int, problem: Problem) -> None:
        self.status = status
        self.problem = problem
        kind = problem.get("type") or ""
        self.slug: str | None = kind.rsplit("/", 1)[-1] if kind else None
        self.title: str = problem.get("title") or f"HTTP {status}"
        self.detail: str | None = problem.get("detail")
        super().__init__(f"{status} {self.slug or ''}: {self.detail or self.title}".strip())


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    attempts: int = 3
    backoff: float = 0.25
    longest: float = 5.0

    def delay(self, attempt: int, retry_after: str | None) -> float:
        if retry_after is not None:
            try:
                return min(float(retry_after), self.longest)
            except ValueError:
                pass
        return min(self.backoff * (2**attempt), self.longest)


class BatonClient:
    """One server origin and one token; use it as a context manager or call :meth:`close`."""

    def __init__(
        self,
        origin: str,
        token: str | None,
        *,
        timeout: httpx.Timeout = DEFAULT_TIMEOUT,
        retry: RetryPolicy | None = None,
        transport: httpx.BaseTransport | None = None,
        headers: Mapping[str, str] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.origin = origin.rstrip("/")
        self.timeout = timeout
        self._retry = retry or RetryPolicy()
        self._sleep = sleep
        self._token = token
        base = {"Accept": "application/json", "User-Agent": USER_AGENT, **(headers or {})}
        self._http = httpx.Client(
            base_url=self.origin, headers=base, timeout=timeout, follow_redirects=False, transport=transport
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> BatonClient:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self.close()

    # The request ------------------------------------------------------------------------------------------

    def request(
        self,
        method: str,
        path: str,
        *,
        json: object = None,
        form: Mapping[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
        idempotency_key: str | None = None,
        expect_problem: frozenset[int] = frozenset(),
        authenticated: bool = True,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        """Send one request with retries; raise :class:`BatonProblemError` for an error answer.

        The token goes only on ``authenticated`` requests: never to the public sign-in and service endpoints.
        """
        sent: dict[str, str] = dict(headers or {})
        if authenticated and self._token:
            sent["Authorization"] = f"Bearer {self._token}"
        if method.upper() in _MUTATIONS:
            sent["Idempotency-Key"] = idempotency_key or uuid.uuid4().hex
        query = {key: _query_value(value) for key, value in (params or {}).items() if value is not None}
        last: Exception | None = None
        for attempt in range(self._retry.attempts):
            try:
                response = self._http.request(method, path, json=json, data=form, params=query, headers=sent)
            except httpx.TransportError as error:
                last = error
                if attempt + 1 < self._retry.attempts:
                    self._sleep(self._retry.delay(attempt, None))
                continue
            if response.status_code in _RETRY_STATUSES and attempt + 1 < self._retry.attempts:
                self._sleep(self._retry.delay(attempt, response.headers.get("Retry-After")))
                continue
            if response.is_redirect or 300 <= response.status_code < 400:
                raise BatonError("baton answered with a redirect, which the client never follows with a token")
            if response.status_code >= 400 and response.status_code not in expect_problem:
                if response.status_code in _RETRY_STATUSES:
                    raise BatonUnavailableError(f"baton answered {response.status_code} after {attempt + 1} attempts")
                raise BatonProblemError(response.status_code, _problem(response))
            return response
        raise BatonUnavailableError(f"baton could not be reached: {type(last).__name__}") from last

    def _json(self, method: str, path: str, model: type[T], **options: Any) -> T:
        del model  # the TypedDict names the shape for the type checker; the JSON is the value
        return cast(T, self.request(method, path, **options).json())

    def iterate(self, page: Callable[..., Mapping[str, Any]], **filters: Any) -> Iterator[Any]:
        """Every item of a paged list operation, following ``next_cursor``."""
        cursor: str | None = None
        while True:
            answer = page(cursor=cursor, **filters)
            yield from answer.get("items", [])
            cursor = answer.get("next_cursor")
            if not cursor:
                return

    # Service and sign-in ----------------------------------------------------------------------------------

    def get_meta(self) -> Meta:
        return self._json("GET", "/v1/meta", Meta, authenticated=False)

    def request_device_code(self, request: DeviceCodeRequest) -> DeviceCodeResponse:
        form = {key: str(value) for key, value in request.items()}
        return self._json("POST", "/v1/auth/device/code", DeviceCodeResponse, form=form, authenticated=False)

    def poll_device_token(self, device_code: str) -> DeviceTokenResponse | OAuthError:
        """The token once approved; while pending, the RFC 8628 error (``authorization_pending``, ``slow_down``…)."""
        form = {
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": device_code,
            "client_id": "baton-cli",
        }
        response = self.request(
            "POST", "/v1/auth/device/token", form=form, expect_problem=frozenset({400}), authenticated=False
        )
        return cast(DeviceTokenResponse | OAuthError, response.json())

    def get_me(self) -> Me:
        return self._json("GET", "/v1/me", Me)

    def revoke_token(self, token_id: str, body: TokenRevoke, *, idempotency_key: str | None = None) -> Token:
        return self._json("POST", f"/v1/tokens/{token_id}:revoke", Token, json=body, idempotency_key=idempotency_key)

    def resolve_project(
        self, *, key: str | None = None, remote: str | None = None, path: str | None = None
    ) -> ProjectResolution:
        return self._json(
            "GET", "/v1/projects:resolve", ProjectResolution, params={"key": key, "remote": remote, "path": path}
        )

    # Sessions and hooks -----------------------------------------------------------------------------------

    def list_sessions(self, *, cursor: str | None = None, **filters: Any) -> SessionPage:
        return self._json("GET", "/v1/sessions", SessionPage, params={**filters, "cursor": cursor})

    def start_session(
        self, body: SessionStartRequest | HookEvent, *, idempotency_key: str | None = None
    ) -> SessionStarted:
        return self._json("POST", "/v1/sessions", SessionStarted, json=body, idempotency_key=idempotency_key)

    def get_session(self, session_id: str) -> Session:
        return self._json("GET", f"/v1/sessions/{session_id}", Session)

    def post_session_event(self, session_id: str, event: HookEvent, *, idempotency_key: str) -> HookAnswer:
        return self._json(
            "POST", f"/v1/sessions/{session_id}/events", HookAnswer, json=event, idempotency_key=idempotency_key
        )

    def heartbeat_session(self, session_id: str, body: Heartbeat) -> HeartbeatResult | None:
        response = self.request("POST", f"/v1/sessions/{session_id}/heartbeat", json=body)
        return cast(HeartbeatResult, response.json()) if response.content else None

    def end_session(self, session_id: str, body: SessionEnd, *, idempotency_key: str | None = None) -> None:
        self.request("POST", f"/v1/sessions/{session_id}:end", json=body, idempotency_key=idempotency_key)

    def replay(self, batch: ReplayBatch) -> ReplayResult:
        return self._json("POST", "/v1/replay", ReplayResult, json=batch)

    def post_git_event(self, event: GitEvent, *, idempotency_key: str) -> HookAnswer:
        return self._json("POST", "/v1/git-events", HookAnswer, json=event, idempotency_key=idempotency_key)

    # Claims -----------------------------------------------------------------------------------------------

    def list_claims(self, *, cursor: str | None = None, **filters: Any) -> ClaimPage:
        return self._json("GET", "/v1/claims", ClaimPage, params={**filters, "cursor": cursor})

    def create_claim(self, body: ClaimRequest, *, idempotency_key: str | None = None) -> ClaimOutcome:
        return self._json("POST", "/v1/claims", ClaimOutcome, json=body, idempotency_key=idempotency_key)

    def get_claim(self, claim_id: str) -> Claim:
        return self._json("GET", f"/v1/claims/{claim_id}", Claim)

    def renew_claim(self, claim_id: str, body: ClaimTokenBody, *, idempotency_key: str | None = None) -> Claim:
        return self._json("POST", f"/v1/claims/{claim_id}:renew", Claim, json=body, idempotency_key=idempotency_key)

    def release_claim(self, claim_id: str, body: ClaimTokenBody, *, idempotency_key: str | None = None) -> Claim:
        return self._json("POST", f"/v1/claims/{claim_id}:release", Claim, json=body, idempotency_key=idempotency_key)

    def check_paths(self, body: CheckRequest) -> CheckResult:
        return self._json("POST", "/v1/checks", CheckResult, json=body)

    # Work, handoffs, trace, reports -----------------------------------------------------------------------

    def list_items(self, *, cursor: str | None = None, **filters: Any) -> WorkItemPage:
        return self._json("GET", "/v1/items", WorkItemPage, params={**filters, "cursor": cursor})

    def get_item(self, item_id: str) -> WorkItem:
        return self._json("GET", f"/v1/items/{item_id}", WorkItem)

    def create_item(self, body: WorkItemCreate, *, idempotency_key: str | None = None) -> WorkItem:
        return self._json("POST", "/v1/items", WorkItem, json=body, idempotency_key=idempotency_key)

    def transition_item(self, item_id: str, body: ItemTransition, *, idempotency_key: str | None = None) -> WorkItem:
        return self._json(
            "POST", f"/v1/items/{item_id}/transitions", WorkItem, json=body, idempotency_key=idempotency_key
        )

    def update_item(
        self, item_id: str, body: WorkItemUpdate, *, version: int, idempotency_key: str | None = None
    ) -> WorkItem:
        """Change an item against the ``version`` read (``If-Match``); a stale version raises ``stale-version``."""
        return self._json(
            "PATCH",
            f"/v1/items/{item_id}",
            WorkItem,
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": f'"{version}"'},
        )

    def create_handoff(self, body: HandoffCreate, *, idempotency_key: str | None = None) -> Handoff:
        return self._json("POST", "/v1/handoffs", Handoff, json=body, idempotency_key=idempotency_key)

    def list_handoffs(self, *, cursor: str | None = None, **filters: Any) -> HandoffPage:
        return self._json("GET", "/v1/handoffs", HandoffPage, params={**filters, "cursor": cursor})

    def walk_trace(
        self,
        node: str,
        *,
        direction: str | None = None,
        hops: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> TracePage:
        return self._json(
            "GET",
            "/v1/trace",
            TracePage,
            params={"node": node, "direction": direction, "hops": hops, "cursor": cursor, "limit": limit},
        )

    def report_who(self, *, project: str | None = None, team: str | None = None) -> WhoReport:
        return self._json("GET", "/v1/reports/who", WhoReport, params={"project": project, "team": team})


def _query_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _problem(response: httpx.Response) -> Problem:
    try:
        body: object = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict) and "type" in body:
        return cast(Problem, body)
    return {
        "type": "about:blank",
        "title": response.reason_phrase or f"HTTP {response.status_code}",
        "status": response.status_code,
    }
