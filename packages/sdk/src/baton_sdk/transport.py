"""How the SDK talks to baton: one origin, one token, retries, idempotency keys and problem details (ADR 0014).

- **Idempotent mutations.** Every POST, PUT, PATCH and DELETE carries an ``Idempotency-Key``: the caller's, or one
  generated per call and reused by its retries, so a retried call never applies twice.
- **Retries** on network errors, 429 (honoring ``Retry-After``), 502, 503 and 504, with exponential backoff.
- **Timeouts:** 3 seconds to connect and 10 to read by default.
- **Problem details.** A 4xx or 5xx answer raises :class:`BatonProblemError` with the RFC 9457 body and its ``slug``;
  a failure to reach the server raises :class:`BatonUnavailableError`.
- **Never a redirect**, so a token never reaches another origin; **TLS is always verified** (custom CAs through
  ``SSL_CERT_FILE`` and ``SSL_CERT_DIR``).
- **Journal positions** (R51, ADR 0036, ADR 0038). Every read answers ``Baton-Journal-Position``, and a read of a
  past moment ``Baton-As-Of`` too. :attr:`Transport.position` holds the latest such answer's position for the thread
  that read it, and ``on_position`` hears each one; pass ``position.position`` as a read's ``min_position`` to read at
  least that state, on any replica.
- **Person confirmations** (ADR 0047). With a ``confirm`` callable, a write that answers 403
  ``person-confirmation-required`` waits for it: it gets the problem, returns the ``pcf_`` id the person approved (or
  raises), and the request is sent again with the same idempotency key and body plus ``X-Baton-Confirmation``. A
  second refusal asks once more; a third is raised.
"""

from __future__ import annotations

import re
import threading
import time
import uuid
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Self, cast
from urllib.parse import quote

import httpx

from baton_sdk.models import Problem

_MUTATIONS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_RETRY_STATUSES = frozenset({429, 502, 503, 504})
DEFAULT_TIMEOUT = httpx.Timeout(10.0, connect=3.0)
USER_AGENT = "baton-sdk"


class BatonError(Exception):
    """Something went wrong talking to baton."""


class BatonUnavailableError(BatonError):
    """baton could not be reached, or kept answering that it is unavailable, after the retries."""


class BatonProblemError(BatonError):
    """baton answered with RFC 9457 problem details; ``method`` and ``path`` name the request that got them."""

    def __init__(self, status: int, problem: Problem, *, method: str | None = None, path: str | None = None) -> None:
        self.status = status
        self.problem = problem
        self.method = method
        self.path = path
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


@dataclass(frozen=True, slots=True)
class AnswerPosition:
    """Where an answer stands in the organization's journal (R51, ADR 0036): ``position`` is its
    ``Baton-Journal-Position`` (for a current read, the head the read saw); ``as_of`` its ``Baton-As-Of``, the commit
    time of that position when the read asked for a past moment, else None."""

    position: int
    as_of: str | None


_POSITION = re.compile(r"[0-9]{1,19}")


QueryValue = str | int | bool | Sequence[str] | None
CONFIRMATION_REQUIRED = "person-confirmation-required"
CONFIRMATIONS = 2


class Transport:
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
        confirm: Callable[[Transport, Problem], str] | None = None,
        on_position: Callable[[AnswerPosition], None] | None = None,
    ) -> None:
        self.origin = origin.rstrip("/")
        self._confirm = confirm
        self._on_position = on_position
        self._answered = threading.local()
        self.timeout = timeout
        self._retry = retry or RetryPolicy()
        self._sleep = sleep
        self._token = token
        base = {"Accept": "application/json", "User-Agent": USER_AGENT, **(headers or {})}
        self._http = httpx.Client(
            base_url=self.origin, headers=base, timeout=timeout, follow_redirects=False, transport=transport
        )

    @property
    def position(self) -> AnswerPosition | None:
        """The journal position of the latest answer this thread received that carried one: every read does, a write
        does not. None before the first."""
        found: AnswerPosition | None = getattr(self._answered, "position", None)
        return found

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self.close()

    def request(
        self,
        method: str,
        path: str,
        *,
        json: object = None,
        form: Mapping[str, str] | None = None,
        params: Mapping[str, QueryValue] | None = None,
        idempotency_key: str | None = None,
        expect_problem: frozenset[int] = frozenset(),
        authenticated: bool = True,
        headers: Mapping[str, str | None] | None = None,
    ) -> httpx.Response:
        """Send one request with retries; raise :class:`BatonProblemError` for an error answer.

        The token goes only on ``authenticated`` requests: never to the public sign-in and service endpoints. A
        header or query value of ``None`` is left out.
        """
        if method.upper() in _MUTATIONS:
            idempotency_key = idempotency_key or uuid.uuid4().hex
        sent = self._headers(method, headers, idempotency_key, authenticated=authenticated)
        asked = 0
        while True:
            try:
                response = self._send(method, path, json, form, _query(params), sent, expect_problem)
            except BatonProblemError as refused:
                if refused.slug != CONFIRMATION_REQUIRED or self._confirm is None or asked >= CONFIRMATIONS:
                    raise
                asked += 1
                sent = {**sent, "X-Baton-Confirmation": self._confirm(self, refused.problem)}
                continue
            self._note_position(response)
            return response

    def _note_position(self, response: httpx.Response) -> None:
        value = response.headers.get("Baton-Journal-Position")
        if value is None or not _POSITION.fullmatch(value):
            return
        found = AnswerPosition(int(value), response.headers.get("Baton-As-Of"))
        self._answered.position = found
        if self._on_position is not None:
            self._on_position(found)

    def _send(
        self,
        method: str,
        path: str,
        json: object,
        form: Mapping[str, str] | None,
        query: dict[str, str | list[str]],
        sent: dict[str, str],
        expect_problem: frozenset[int],
    ) -> httpx.Response:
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
            _check(response, attempt, expect_problem)
            return response
        raise BatonUnavailableError(f"baton could not be reached: {type(last).__name__}") from last

    @contextmanager
    def stream(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, QueryValue] | None = None,
        headers: Mapping[str, str | None] | None = None,
        read_timeout: float | None = 10.0,
    ) -> Generator[httpx.Response, None, None]:
        """An answer read as it arrives (a journal export, the live event stream); retried only before it starts.

        ``read_timeout`` is the longest wait between two chunks; ``None`` waits for as long as the server keeps the
        stream open.
        """
        sent = self._headers(method, headers, None, authenticated=True)
        query = _query(params)
        timeout = httpx.Timeout(self.timeout.connect, read=read_timeout, connect=self.timeout.connect)
        last: Exception | None = None
        for attempt in range(self._retry.attempts):
            try:
                with self._http.stream(method, path, params=query, headers=sent, timeout=timeout) as response:
                    if response.status_code in _RETRY_STATUSES and attempt + 1 < self._retry.attempts:
                        self._sleep(self._retry.delay(attempt, response.headers.get("Retry-After")))
                        continue
                    if response.status_code >= 300:
                        response.read()
                    _check(response, attempt, frozenset())
                    yield response
                    return
            except httpx.TransportError as error:
                last = error
                if attempt + 1 < self._retry.attempts:
                    self._sleep(self._retry.delay(attempt, None))
        raise BatonUnavailableError(f"baton could not be reached: {type(last).__name__}") from last

    def _headers(
        self,
        method: str,
        headers: Mapping[str, str | None] | None,
        idempotency_key: str | None,
        *,
        authenticated: bool,
    ) -> dict[str, str]:
        sent = {name: value for name, value in (headers or {}).items() if value is not None}
        if authenticated and self._token:
            sent["Authorization"] = f"Bearer {self._token}"
        if method.upper() in _MUTATIONS:
            sent["Idempotency-Key"] = idempotency_key or uuid.uuid4().hex
        return sent


def segment(value: str | int) -> str:
    """One path parameter, percent-encoded so that a ``/`` or a ``?`` in it never changes the path."""
    return quote(str(value), safe="")


def etag(version: int | None) -> str | None:
    """The ``If-Match`` value for the version a change is based on."""
    return None if version is None else f'"{version}"'


def text(value: int | str | None) -> str | None:
    return None if value is None else str(value)


def json_or_none(response: httpx.Response) -> Any:
    """The JSON body, or ``None`` for an answer without one (204, 202)."""
    return response.json() if response.content else None


def _query(params: Mapping[str, QueryValue] | None) -> dict[str, str | list[str]]:
    query: dict[str, str | list[str]] = {}
    for key, value in (params or {}).items():
        if value is None:
            continue
        if isinstance(value, bool):
            query[key] = "true" if value else "false"
        elif isinstance(value, str | int):
            query[key] = str(value)
        else:
            query[key] = [str(entry) for entry in value]
    return query


def _check(response: httpx.Response, attempt: int, expect_problem: frozenset[int]) -> None:
    if response.is_redirect or 300 <= response.status_code < 400:
        raise BatonError("baton answered with a redirect, which the client never follows with a token")
    if response.status_code >= 400 and response.status_code not in expect_problem:
        if response.status_code in _RETRY_STATUSES:
            raise BatonUnavailableError(f"baton answered {response.status_code} after {attempt + 1} attempts")
        request = response.request
        raise BatonProblemError(response.status_code, _problem(response), method=request.method, path=request.url.path)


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
