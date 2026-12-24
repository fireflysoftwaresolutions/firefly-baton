"""The REST client sends what the contract asks for and tells a route that is not built from a real answer."""

from __future__ import annotations

import json
import secrets

import httpx
import pytest

from e2e.harness.api import Api
from e2e.harness.contract import ContractViolationError
from e2e.harness.errors import FeatureMissingError

PROBLEM = "application/problem+json"
DEVICE_TOKEN = f"btn_dev_{secrets.token_hex(8)}"


def api_answering(status: int, body: object, media_type: str, *, seen: list[httpx.Request] | None = None) -> Api:
    def respond(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, content=json.dumps(body).encode(), headers={"content-type": media_type})

    client = httpx.Client(transport=httpx.MockTransport(respond))
    return Api("http://baton.test", token=DEVICE_TOKEN, csrf="csrf-1", client=client)


def test_a_framework_404_means_the_route_is_not_built() -> None:
    api = api_answering(404, {"detail": "Not Found"}, "application/json")
    with pytest.raises(FeatureMissingError, match=r"createClaim \(POST /v1/claims\)"):
        api.call("createClaim", body={"resource": {"kind": "path"}, "mode": "exclusive"})


def test_a_baton_404_problem_is_a_real_answer() -> None:
    problem = {"type": "https://baton.firefly.dev/problems/not-found", "title": "Not found", "status": 404}
    answer = api_answering(404, problem, PROBLEM).call("getSession", path={"sessionId": "ses_x"})
    assert (answer.status, answer.problem) == (404, "not-found")


def test_the_servers_unmatched_route_means_the_route_is_not_built() -> None:
    unmatched = {
        "type": "https://baton.firefly.dev/problems/not-found",
        "title": "Not found",
        "status": 404,
        "detail": "No such operation.",
    }
    api = api_answering(404, unmatched, PROBLEM)
    with pytest.raises(FeatureMissingError, match=r"createClaim \(POST /v1/claims\)"):
        api.call("createClaim", body={"resource": {"kind": "path"}, "mode": "exclusive"})


def test_a_missing_record_is_a_real_answer_even_with_the_same_problem() -> None:
    missing = {
        "type": "https://baton.firefly.dev/problems/not-found",
        "title": "Not found",
        "status": 404,
        "detail": "No such team.",
    }
    answer = api_answering(404, missing, PROBLEM).call("getSession", path={"sessionId": "ses_x"})
    assert (answer.status, answer.problem) == (404, "not-found")


def test_a_mutation_carries_a_fresh_idempotency_key_and_the_csrf_echo() -> None:
    seen: list[httpx.Request] = []
    api = api_answering(404, {"detail": "Not Found"}, "application/json", seen=seen)
    for _ in range(2):
        with pytest.raises(FeatureMissingError):
            api.call("createClaim", body={"resource": {"kind": "path"}, "mode": "exclusive"})
    keys = [request.headers.get("idempotency-key") for request in seen]
    assert (keys[0] is not None, keys[0] != keys[1], seen[0].headers.get("x-baton-csrf")) == (True, True, "csrf-1")


def test_a_replayed_call_reuses_the_key_the_scenario_gives() -> None:
    seen: list[httpx.Request] = []
    api = api_answering(404, {"detail": "Not Found"}, "application/json", seen=seen)
    with pytest.raises(FeatureMissingError):
        api.call("createClaim", body={"mode": "exclusive"}, idempotency_key="ses_1:17")
    assert seen[0].headers["idempotency-key"] == "ses_1:17"


def test_a_read_sends_neither_an_idempotency_key_nor_the_csrf_echo() -> None:
    seen: list[httpx.Request] = []
    api = api_answering(404, {"detail": "Not Found"}, "application/json", seen=seen)
    with pytest.raises(FeatureMissingError):
        api.call("getMeta")
    assert ("idempotency-key" in seen[0].headers, "x-baton-csrf" in seen[0].headers) == (False, False)


def test_an_answer_outside_the_contract_fails_the_scenario() -> None:
    api = api_answering(200, {"service": "firefly-baton"}, "application/json")
    with pytest.raises(ContractViolationError, match="getMeta 200"):
        api.call("getMeta")


def test_an_ndjson_export_is_checked_as_the_text_it_is_and_read_line_by_line() -> None:
    header = {"format": "baton-journal-export", "chain": "chn_1", "from_seq": 1}
    row = {"entry": {"seq": 1}, "prev_hash": "00" * 32, "hash": "ab" * 32}
    text = f"{json.dumps(header)}\n{json.dumps(row)}\n"

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=text.encode(), headers={"content-type": "application/x-ndjson"})

    api = Api("http://baton.test", token=DEVICE_TOKEN, client=httpx.Client(transport=httpx.MockTransport(respond)))
    answer = api.call("exportJournal", query={"chain": "chn_1"})
    assert answer.body == [header, row]
