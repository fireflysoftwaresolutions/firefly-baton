"""The typed client: idempotency keys, retries, timeouts, problem details, no redirects (ADR 0014, R15)."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable

import httpx
import pytest

from baton_sdk import (
    AnswerPosition,
    BatonClient,
    BatonError,
    BatonProblemError,
    BatonUnavailableError,
    RetryPolicy,
)

ORIGIN = "https://baton.acme.dev"
SESSION = "ses_01jfb0q4z6x8n2m4k6h8g0f2d4"


def _client(handler: Callable[[httpx.Request], httpx.Response], **options: object) -> tuple[BatonClient, list[float]]:
    slept: list[float] = []
    client = BatonClient(
        ORIGIN,
        token="btn_dev_secret",  # noqa: S106 (a test token)
        transport=httpx.MockTransport(handler),
        sleep=slept.append,
        **options,  # type: ignore[arg-type]
    )
    return client, slept


def _problem(status: int, slug: str, **extra: object) -> httpx.Response:
    body = {"type": f"https://baton.firefly.dev/problems/{slug}", "title": slug, "status": status, **extra}
    return httpx.Response(status, json=body, headers={"Content-Type": "application/problem+json"})


def test_a_mutation_carries_the_token_and_an_idempotency_key_that_retries_reuse() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) < 3:
            return _problem(503, "unavailable")
        return httpx.Response(200, json={"decision": "allow", "text": ""})

    client, slept = _client(handler)

    answer = client.post_session_event(SESSION, {"v": 1}, idempotency_key=f"{SESSION}:4")  # type: ignore[typeddict-item]

    assert answer["decision"] == "allow"
    assert [request.headers["idempotency-key"] for request in seen] == [f"{SESSION}:4"] * 3
    assert seen[0].headers["authorization"] == "Bearer btn_dev_secret"
    assert seen[0].url == f"{ORIGIN}/v1/sessions/{SESSION}/events"
    assert len(slept) == 2


def test_a_mutation_without_a_key_gets_one_generated_once() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(429, headers={"Retry-After": "2"}) if len(seen) == 1 else httpx.Response(201, json={})

    client, slept = _client(handler)

    client.create_claim({"resource": {"kind": "path", "patterns": ["src/**"]}, "mode": "exclusive"})

    keys = {request.headers["idempotency-key"] for request in seen}
    assert len(seen) == 2
    assert len(keys) == 1
    assert len(next(iter(keys))) >= 32
    assert slept == [2.0]


def test_network_failures_are_retried_and_then_reported_as_unavailable() -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        raise httpx.ConnectError("refused", request=request)

    client, slept = _client(handler, retry=RetryPolicy(attempts=3, backoff=0.1))

    with pytest.raises(BatonUnavailableError):
        client.get_meta()

    assert len(calls) == 3
    assert slept == [0.1, 0.2]


def test_a_problem_answer_raises_with_its_slug_and_extension_members() -> None:
    conflict = {"claim": "clm_01jfb0q4z6x8n2m4k6h8g0f2d4", "mode": "exclusive"}

    def handler(request: httpx.Request) -> httpx.Response:
        return _problem(409, "claim-conflict", detail="held by Ana", conflicts=[conflict])

    client, slept = _client(handler)

    with pytest.raises(BatonProblemError) as raised:
        client.create_claim({"resource": {"kind": "path", "patterns": ["a"]}, "mode": "exclusive"})

    assert (raised.value.status, raised.value.slug, raised.value.detail) == (409, "claim-conflict", "held by Ana")
    assert raised.value.problem.get("conflicts") == [conflict]
    assert (raised.value.method, raised.value.path) == ("POST", "/v1/claims")
    assert slept == []


def test_a_redirect_is_never_followed_with_the_token() -> None:
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(302, headers={"Location": "https://attacker.test/v1/me"})

    client, _ = _client(handler)

    with pytest.raises(BatonError, match="redirect"):
        client.get_me()

    assert hosts == ["baton.acme.dev"]


def test_polling_the_device_token_returns_the_oauth_error_while_pending() -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(400, json={"error": "authorization_pending"})

    client, _ = _client(handler)

    answer = client.poll_device_token("dc_secret")

    assert answer == {"error": "authorization_pending"}
    assert sent[0].headers["content-type"] == "application/x-www-form-urlencoded"
    assert dict(httpx.QueryParams(sent[0].content.decode())) == {
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        "device_code": "dc_secret",
        "client_id": "baton-cli",
    }
    assert "authorization" not in sent[0].headers


def test_filters_become_query_parameters_and_pages_are_followed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        cursor = request.url.params.get("cursor")
        assert request.url.params["holder"] == "me"
        assert request.url.params["live"] == "true"
        if cursor is None:
            return httpx.Response(200, json={"items": [{"id": "c1"}], "next_cursor": "p2"})
        return httpx.Response(200, json={"items": [{"id": "c2"}], "next_cursor": None})

    client, _ = _client(handler)

    claims = list(client.iterate(client.list_claims, holder="me", live=True))

    assert [claim["id"] for claim in claims] == ["c1", "c2"]


def test_the_session_end_answer_has_no_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content) == {"reason": "cli"}
        return httpx.Response(202)

    client, _ = _client(handler)

    assert client.end_session(SESSION, {"reason": "cli"}) is None


def test_timeouts_have_a_connect_budget_and_tls_verification_cannot_be_turned_off() -> None:
    client = BatonClient(ORIGIN, token=None)

    assert client.timeout.connect == 3.0
    assert client.timeout.read == 10.0
    with pytest.raises(TypeError):
        BatonClient(ORIGIN, token=None, verify=False)  # type: ignore[call-arg]


def test_the_journal_export_yields_its_lines_as_they_arrive_without_blank_ones() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, content=b'{"seq": 1}\n\n{"seq": 2}\n', headers={"Content-Type": "application/x-ndjson"}
        )

    client, _ = _client(handler)

    lines = list(client.export_journal(chain="chn_01jfb0q4z6x8n2m4k6h8g0f2d4", from_seq=1))

    assert lines == ['{"seq": 1}', '{"seq": 2}']
    assert dict(seen[0].url.params) == {"chain": "chn_01jfb0q4z6x8n2m4k6h8g0f2d4", "from_seq": "1"}


def test_the_journal_export_raises_the_problem_of_a_refused_export() -> None:
    client, _ = _client(lambda request: _problem(403, "forbidden", detail="journal:export scope needed"))

    with pytest.raises(BatonProblemError) as raised:
        list(client.export_journal(chain="chn_01jfb0q4z6x8n2m4k6h8g0f2d4"))

    assert (raised.value.status, raised.value.slug) == (403, "forbidden")


def test_live_events_are_parsed_from_the_event_stream_with_their_ids_and_json_data() -> None:
    body = (
        b": keep-alive\n\n"
        b'id: 41\nevent: claim.granted\ndata: {"claim":\ndata: "clm_1"}\n\n'
        b"event: inbox.item\ndata: plain text\n\n"
    )
    client, _ = _client(
        lambda request: httpx.Response(200, content=body, headers={"Content-Type": "text/event-stream"})
    )

    events = list(client.stream_events(member="me", last_event_id="40"))

    assert [(event.id, event.event, event.data) for event in events] == [
        ("41", "claim.granted", {"claim": "clm_1"}),
        ("41", "inbox.item", "plain text"),
    ]


def test_paging_stops_with_an_error_when_the_server_repeats_a_cursor() -> None:
    pages = [{"items": [1], "next_cursor": "c1"}, {"items": [2], "next_cursor": "c1"}]
    calls: list[str | None] = []

    def page(cursor: str | None = None) -> dict[str, object]:
        calls.append(cursor)
        if len(calls) > 2:
            raise AssertionError("iterate followed a cursor it had already been given")
        return pages[len(calls) - 1]

    client, _ = _client(lambda request: httpx.Response(200, json={}))

    with pytest.raises(BatonError, match="repeated"):
        list(client.iterate(page))

    assert calls == [None, "c1"]


def _confirmation_required() -> httpx.Response:
    confirmation = {
        "id": "pcf_01jfb0q4z6x8n2m4k6h8g0f2d4",
        "console_path": "/confirm/pcf_01jfb0q4z6x8n2m4k6h8g0f2d4",
        "expires_at": "2030-01-01T00:00:00Z",
        "poll_interval_seconds": 2,
    }
    return _problem(403, "person-confirmation-required", confirmation=confirmation)


def test_a_write_the_person_confirms_is_sent_again_with_its_key_and_the_confirmation() -> None:
    seen: list[httpx.Request] = []
    asked: list[object] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "x-baton-confirmation" not in request.headers:
            return _confirmation_required()
        return httpx.Response(200, json={"id": "mbr_1", "capacity": 8})

    def confirm(transport: object, problem: dict[str, object]) -> str:
        asked.append(problem.get("confirmation"))
        return "pcf_01jfb0q4z6x8n2m4k6h8g0f2d4"

    client, _ = _client(handler, confirm=confirm)

    member = client.set_member_work("mbr_1", {"capacity": 8}, version=3)

    assert member.get("capacity") == 8
    assert len(asked) == 1
    assert [request.headers.get("x-baton-confirmation") for request in seen] == [None, "pcf_01jfb0q4z6x8n2m4k6h8g0f2d4"]
    assert seen[0].headers["idempotency-key"] == seen[1].headers["idempotency-key"]
    assert seen[0].content == seen[1].content


def test_a_confirmation_refused_again_on_the_resend_is_asked_once_more_and_then_raised() -> None:
    asked: list[int] = []

    def confirm(transport: object, problem: dict[str, object]) -> str:
        asked.append(1)
        return "pcf_01jfb0q4z6x8n2m4k6h8g0f2d4"

    client, _ = _client(lambda request: _confirmation_required(), confirm=confirm)

    with pytest.raises(BatonProblemError) as raised:
        client.set_member_work("mbr_1", {"capacity": 8}, version=3)

    assert raised.value.slug == "person-confirmation-required"
    assert len(asked) == 2


def _at(position: str, as_of: str | None = None, body: object = None) -> httpx.Response:
    headers = {"Baton-Journal-Position": position, **({"Baton-As-Of": as_of} if as_of else {})}
    return httpx.Response(200, json=body if body is not None else {"items": [], "next_cursor": None}, headers=headers)


def test_a_read_answers_its_journal_position_and_a_later_read_can_ask_for_at_least_it() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _at("41")

    client, _ = _client(handler)
    assert client.position is None

    client.list_claims()
    read = client.position
    assert read is not None
    assert read == AnswerPosition(41, None)
    client.list_claims(min_position=read.position)

    assert "baton-min-position" not in seen[0].headers
    assert seen[1].headers["baton-min-position"] == "41"


def test_a_read_of_a_past_moment_answers_the_commit_time_of_its_position() -> None:
    client, _ = _client(lambda request: _at("1204330", "2026-12-20T16:59:58Z"))

    client.list_claims(as_of="2026-12-20T17:00:00Z")

    assert client.position == AnswerPosition(1204330, "2026-12-20T16:59:58Z")


def test_a_write_that_answers_no_position_keeps_the_position_of_the_read_before_it() -> None:
    answers = iter([_at("7"), httpx.Response(201, json={"outcome": "granted"})])
    client, _ = _client(lambda request: next(answers))

    client.list_claims()
    client.create_claim({"mode": "exclusive"})  # type: ignore[typeddict-item]

    assert client.position == AnswerPosition(7, None)


def test_each_thread_sees_the_position_of_its_own_latest_answer() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _at(request.url.params["cursor"])

    client, _ = _client(handler)
    other: list[AnswerPosition | None] = []

    def read_in_another_thread() -> None:
        client.list_claims(cursor="9")
        other.append(client.position)

    client.list_claims(cursor="5")
    thread = threading.Thread(target=read_in_another_thread)
    thread.start()
    thread.join()

    assert other == [AnswerPosition(9, None)]
    assert client.position == AnswerPosition(5, None)


def test_on_position_hears_the_position_of_every_answer_that_carries_one() -> None:
    answers = iter([_at("3"), httpx.Response(204), _at("1204330", "2026-12-20T16:59:58Z")])
    heard: list[AnswerPosition] = []
    client, _ = _client(lambda request: next(answers), on_position=heard.append)

    client.list_claims()
    client.mark_inbox_done("inb_01jfb0q4z6x8n2m4k6h8g0f2d4")
    client.list_claims(as_of="1204330")

    assert heard == [AnswerPosition(3, None), AnswerPosition(1204330, "2026-12-20T16:59:58Z")]


def test_a_position_header_that_is_no_journal_position_is_left_out() -> None:
    client, _ = _client(lambda request: _at("4e2"))

    answer = client.list_claims()

    assert answer["items"] == []
    assert client.position is None
