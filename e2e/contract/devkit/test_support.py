"""The importer's client over the contract (``support.ContractClient``): every call the importer makes is an operation,
and a problem answer reaches the importer the way the SDK's ``BatonProblemError`` would, so a stopped run can resume.

These run against a recorded transport, without a server.
"""

from __future__ import annotations

import json

import httpx
import pytest

from e2e.contract.devkit.support import ContractClient, ProblemAnswer
from e2e.harness.api import Api

IMPORT = "imp_01jfb0q4z6x8n2m4k6h8g0f2d4"
PROBLEM = "application/problem+json"
OPEN = {
    "type": "https://baton.firefly.dev/problems/import-open",
    "title": "An import is open",
    "status": 409,
    "detail": "Ana María López's dry run is open in this organization.",
    "open_import": {
        "id": IMPORT,
        "source_ref": "github.com/acme/handoff",
        "dry_run": True,
        "started_by": {"id": "mbr_01jfb0q4z6x8n2m4k6h8g0f2d9", "display_name": "Ana María López"},
    },
}
CLOSED = {
    "type": "https://baton.firefly.dev/problems/transition-not-allowed",
    "title": "Transition not allowed",
    "status": 409,
}


def _client(status: int, body: object, seen: list[httpx.Request]) -> ContractClient:
    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, content=json.dumps(body).encode(), headers={"content-type": PROBLEM})

    transport = httpx.Client(transport=httpx.MockTransport(respond))
    return ContractClient(Api("http://baton.test", token="btn_dev_test", csrf="csrf-1", client=transport))  # noqa: S106


def test_an_import_open_answer_reaches_the_importer_with_its_status_and_problem() -> None:
    """The importer resumes or abandons the open import named in the problem (R3), so the problem must reach it."""
    seen: list[httpx.Request] = []

    with pytest.raises(ProblemAnswer) as refused:
        _client(409, OPEN, seen).request("POST", "/v1/imports", json={"source_system": "devkit"}, idempotency_key="k")

    assert (refused.value.status, refused.value.problem["open_import"]["id"]) == (409, IMPORT)


def test_the_importer_abandons_a_stopped_dry_run_through_abandon_import() -> None:
    seen: list[httpx.Request] = []

    with pytest.raises(ProblemAnswer) as refused:  # an import that closed meanwhile: the contract's 409
        _client(409, CLOSED, seen).request("POST", f"/v1/imports/{IMPORT}:abandon", idempotency_key="k")

    assert (seen[0].method, seen[0].url.path) == ("POST", f"/v1/imports/{IMPORT}:abandon")
    assert refused.value.problem["type"].endswith("/transition-not-allowed")
