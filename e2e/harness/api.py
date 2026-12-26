"""The REST API by operation id, as a client sees it: tokens, idempotency keys, CSRF, problem details.

Every call goes through ``contracts/openapi.yaml`` (``contract.Contract``): the URL comes from the operation's path
template, a mutating operation that declares ``Idempotency-Key`` gets a fresh key unless the scenario passes its own
(to test replays), and every answer is validated against the schema of its status code.

A route the server does not serve yet answers either the framework's own 404, 405 or 501 without a baton problem
type, or the server's unmatched route, 404 ``not-found`` with the detail "No such operation."; those are the answers
that become ``FeatureMissingError``. Any other 404 with a baton problem (``session-not-found``, or ``not-found`` for a
missing record, "No such team.") is a real answer and stays one.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cache
from typing import Any, Self

import httpx

from e2e.harness.contract import Contract
from e2e.harness.errors import FeatureMissingError

PROBLEM_MEDIA_TYPE = "application/problem+json"
NDJSON_MEDIA_TYPE = "application/x-ndjson"
_NOT_SERVED = frozenset({404, 405, 501})
_UNMATCHED_DETAIL = "No such operation."


class _Auto:
    """Marker: let the client choose (a fresh idempotency key)."""


AUTO = _Auto()


@cache
def problem_slugs() -> frozenset[str]:
    """The problem type slugs the contract defines (``ProblemType``)."""
    schema = Contract.load().document["components"]["schemas"]["ProblemType"]
    return frozenset(str(value) for value in schema["enum"])


@dataclass(frozen=True)
class Answer:
    operation: str
    status: int
    headers: httpx.Headers
    body: Any
    media_type: str

    @property
    def problem(self) -> str | None:
        """The problem type slug of an RFC 9457 answer (``claim-no-longer-held``), else ``None``."""
        if self.media_type != PROBLEM_MEDIA_TYPE or not isinstance(self.body, dict):
            return None
        kind = str(self.body.get("type", ""))
        return kind.rsplit("/", 1)[-1] if kind else None

    @property
    def unmatched_route(self) -> bool:
        """The server's own answer for a route it does not have: 404 ``not-found``, "No such operation." (pyfly's
        unmatched route). A missing record names its kind instead ("No such team."), so it stays a real answer."""
        detail = self.body.get("detail") if isinstance(self.body, dict) else None
        return self.status == 404 and self.problem == "not-found" and detail == _UNMATCHED_DETAIL

    def expect(self, *statuses: int) -> Self:
        if self.status not in statuses:
            raise AssertionError(f"{self.operation} answered {self.status}, expected {statuses}: {self.body!r}")
        return self

    def json(self) -> dict[str, Any]:
        if not isinstance(self.body, dict):
            raise AssertionError(f"{self.operation} answered {self.status} without a JSON object: {self.body!r}")
        result: dict[str, Any] = self.body
        return result


@dataclass
class Api:
    """One caller: a base URL and a credential (a ``btn_`` token, or a console browser with its CSRF token)."""

    base_url: str
    token: str | None = None
    csrf: str | None = None
    forwarded_for: str | None = None
    client: httpx.Client = field(default_factory=lambda: httpx.Client(timeout=15, follow_redirects=False))
    contract: Contract = field(default_factory=Contract.load)

    def as_token(self, token: str) -> Api:
        """The same server, another bearer token (a device token, then a session token, then a stolen one)."""
        return Api(self.base_url, token=token, forwarded_for=self.forwarded_for, contract=self.contract)

    def close(self) -> None:
        self.client.close()

    def from_address(self, address: str) -> Api:
        """The same caller seen from another client address (the server trusts ``X-Forwarded-For`` from loopback)."""
        return Api(self.base_url, self.token, self.csrf, address, self.client, self.contract)

    def call(
        self,
        operation_id: str,
        *,
        path: Mapping[str, str] | None = None,
        query: Mapping[str, Any] | None = None,
        body: object = None,
        form: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        idempotency_key: str | _Auto | None = AUTO,
        if_match: str | None = None,
    ) -> Answer:
        operation = self.contract.operation(operation_id)
        sent: dict[str, str] = {"Accept": f"application/json, {PROBLEM_MEDIA_TYPE}"}
        if self.token is not None:
            sent["Authorization"] = f"Bearer {self.token}"
        if self.csrf is not None and operation.mutates:
            sent["X-Baton-CSRF"] = self.csrf
        if self.forwarded_for is not None:
            sent["X-Forwarded-For"] = self.forwarded_for
        declared = operation.header_parameters(self.contract)
        if "idempotency-key" in declared:
            if isinstance(idempotency_key, _Auto):
                sent["Idempotency-Key"] = f"e2e-{uuid.uuid4().hex}"
            elif idempotency_key is not None:
                sent["Idempotency-Key"] = idempotency_key
        if if_match is not None:
            sent["If-Match"] = if_match
        sent.update(headers or {})

        response = self.client.request(
            operation.method.upper(),
            self.base_url.rstrip("/") + operation.url(path),
            params={key: value for key, value in (query or {}).items() if value is not None},
            json=body if body is not None else None,
            data=dict(form) if form is not None else None,
            headers=sent,
        )
        answer = _answer(operation_id, response)
        if answer.unmatched_route or (answer.status in _NOT_SERVED and answer.problem not in problem_slugs()):
            raise FeatureMissingError(f"{operation_id} ({operation.method.upper()} {operation.path}) is not served yet")
        # The contract types an NDJSON answer as one string (its text); the scenarios read it as its parsed lines.
        checked = response.text if answer.media_type == NDJSON_MEDIA_TYPE else answer.body
        self.contract.validate_answer(operation, answer.status, answer.media_type, checked)
        return answer


def _answer(operation_id: str, response: httpx.Response) -> Answer:
    media_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    body: Any
    if not response.content:
        body = None
    elif media_type in {"application/json", PROBLEM_MEDIA_TYPE}:
        body = response.json()
    elif media_type == NDJSON_MEDIA_TYPE:
        body = [json.loads(line) for line in response.text.splitlines() if line.strip()]
    else:
        body = response.text
    return Answer(operation_id, response.status_code, response.headers, body, media_type)
