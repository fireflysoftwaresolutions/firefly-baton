"""The problem advice: every exception a controller raises becomes the contract's RFC 9457 problem."""

import json
import time
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
import structlog
from pydantic import BaseModel, ConfigDict, ValidationError
from pyfly.container.exceptions import NoSuchBeanError
from pyfly.context.request_context import RequestContext
from pyfly.cqrs.exceptions import CommandProcessingException, QueryProcessingException
from pyfly.kernel import ConflictException, InvalidRequestException, ServiceUnavailableException, ValidationException
from starlette.responses import Response

from baton_protocol.problems import ProblemType
from baton_server.knowledge.application.ports import TeamViewSources
from baton_server.shared.kernel.errors import (
    Conflict,
    LastLead,
    PersonRequired,
    PreconditionRequired,
    RateLimited,
    TransitionNotAllowed,
    Unavailable,
    WorkInFlight,
    WorkInProgress,
)
from baton_server.shared.web import problems
from baton_server.shared.web.problems import REQUEST_ID_ATTRIBUTE, TRACE_LIMIT, ProblemAdvice, problem_response


@pytest.fixture(autouse=True)
def request_context() -> Iterator[None]:
    context = RequestContext.init(request_id="ignored")
    context.set(REQUEST_ID_ATTRIBUTE, "req-42")
    yield
    RequestContext.clear()


def body_of(response: Response) -> dict[str, object]:
    return json.loads(bytes(response.body))


def test_a_domain_refusal_renders_its_slug_status_members_and_the_request_id() -> None:
    response = problem_response(
        Conflict(
            ProblemType.CLAIM_NO_LONGER_HELD,
            "The claim is no longer held with this token.",
            extensions={"claim_state": "expired", "successor_claim": None},
        )
    )
    body = body_of(response)
    assert response.status_code == 409
    assert response.media_type == "application/problem+json"
    assert response.headers["cache-control"] == "no-store"
    assert body["type"] == "https://baton.firefly.dev/problems/claim-no-longer-held"
    assert body["slug"] == "claim-no-longer-held"
    assert body["instance"] == "req-42"
    assert body["claim_state"] == "expired"
    assert "successor_claim" not in body


def test_a_pyfly_exception_raised_with_a_slug_renders_like_a_domain_refusal() -> None:
    error = ConflictException("Held by ana.", code="claim-conflict", context={"conflicts": [{"pattern": "src/**"}]})
    body = body_of(problem_response(error))
    assert body["status"] == 409
    assert body["slug"] == "claim-conflict"
    assert body["conflicts"] == [{"pattern": "src/**"}]


async def test_the_bus_wrapper_is_unwrapped_to_the_refusal_it_carries() -> None:
    refusal = TransitionNotAllowed("Claim", "released", "renew", ["grant"])
    wrapped = CommandProcessingException("Failed to process command Renew: …", cause=refusal)
    response = await ProblemAdvice().problem(wrapped)
    body = body_of(response)
    assert response.status_code == 409
    assert body["slug"] == "transition-not-allowed"
    assert body["allowed_transitions"] == ["grant"]
    query = QueryProcessingException("Failed to process query", cause=Unavailable())
    assert problem_response(query).status_code == 503


def test_precondition_required_answers_428_although_pyfly_maps_its_class_to_412() -> None:
    response = problem_response(PreconditionRequired())
    assert response.status_code == 428
    assert body_of(response)["slug"] == "precondition-required"


def test_a_rate_limit_carries_retry_after_as_header_and_member() -> None:
    response = problem_response(RateLimited(30))
    assert response.status_code == 429
    assert response.headers["retry-after"] == "30"
    assert body_of(response)["retry_after"] == 30


def test_a_limit_of_open_requests_names_them_and_no_retry_time() -> None:
    request = uuid.UUID("01930000-0000-7000-8000-000000000007")
    response = problem_response(RateLimited(open_requests=[request], detail="You already asked to take this work."))
    body = body_of(response)
    assert response.status_code == 429
    assert "retry-after" not in response.headers
    assert "retry_after" not in body
    assert body["open_requests"] == [str(request)]
    assert body["detail"] == "You already asked to take this work."


def test_person_required_answers_403_with_how_the_person_does_it() -> None:
    response = problem_response(
        PersonRequired("Your person makes this change.", console_path="/items/T-x", command="baton work assign T-x")
    )
    body = body_of(response)
    assert (response.status_code, body["slug"]) == (403, "person-required")
    assert body["how"] == {"console_path": "/items/T-x", "command": "baton work assign T-x"}


@pytest.mark.parametrize(
    ("error", "slug", "member", "value"),
    [
        (WorkInProgress("Locked.", holder={"member": None}), "work-in-progress", "holder", {"member": None}),
        (WorkInProgress("Running.", session={"id": "ses_x"}), "work-in-progress", "session", {"id": "ses_x"}),
        (
            WorkInFlight("Claims are held.", claims=["clm_b", "clm_a"], runs=["run_a"]),
            "work-in-flight",
            "blocking",
            {"claims": ["clm_a", "clm_b"], "runs": ["run_a"]},
        ),
        (LastLead("Research"), "last-lead", None, None),
    ],
)
def test_the_conflicts_of_who_does_what_answer_409_with_their_members(
    error: Exception, slug: str, member: str | None, value: object
) -> None:
    response = problem_response(error)
    body = body_of(response)
    assert (response.status_code, body["slug"]) == (409, slug)
    if member is not None:
        assert body[member] == value
    else:
        assert body["detail"] == "Research needs at least one lead."


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str]


def test_an_invalid_body_renders_validation_with_json_pointers() -> None:
    with pytest.raises(ValidationError) as invalid:
        _Body.model_validate({"paths": [1], "surprise": True})
    error = ValidationException(
        "Validation failed: …", code="VALIDATION_ERROR", context={"errors": invalid.value.errors()}
    )
    response = problem_response(error)
    body = body_of(response)
    assert response.status_code == 422
    assert body["slug"] == "validation"
    pointers = sorted(item["pointer"] for item in body["errors"])  # type: ignore[union-attr]
    assert pointers == ["/paths/0", "/surprise"]


def test_a_missing_header_renders_validation_naming_the_header() -> None:
    error = InvalidRequestException(
        "Missing required header: if-match",
        code="MISSING_PARAMETER",
        context={"parameter": "if-match", "location": "header"},
    )
    body = body_of(problem_response(error))
    assert body["status"] == 422
    assert body["errors"] == [{"pointer": "/header/if-match", "message": "required"}]


def test_an_unexpected_error_answers_500_without_its_message() -> None:
    response = problem_response(RuntimeError("password=hunter2 at db.internal:5432"))
    body = body_of(response)
    assert response.status_code == 500
    assert body["slug"] == "unavailable"
    assert "hunter2" not in json.dumps(body)
    assert "db.internal" not in json.dumps(body)


class RecordedLog:
    """Stands for the module's structlog logger: what each call was given, however logging is configured."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def _record(self, event: str, **fields: Any) -> None:
        self.events.append({"event": event, **fields})

    error = warning = _record

    def one(self, event: str) -> dict[str, Any]:
        (found,) = [entry for entry in self.events if entry["event"] == event]
        return found


@pytest.fixture
def logged(monkeypatch: pytest.MonkeyPatch) -> RecordedLog:
    recorded = RecordedLog()
    monkeypatch.setattr(problems, "log", recorded)
    return recorded


def _nested_document(depth: int) -> dict[str, object]:
    """A schema-like document: ten keys per level, each pointing at the level below (one object, shared)."""
    node: dict[str, object] = {"type": "string"}
    for _ in range(depth):
        node = {f"property_{index}": node for index in range(10)}
    return node


def _fail_inside(document: dict[str, object], token: str) -> None:
    raise RuntimeError(f"no handler for {len(document)} properties")


def _unexpected(token: str = "btn_dev_" + "S" * 43 + "_SSSSSS") -> RuntimeError:
    try:
        _fail_inside(_nested_document(4), token)
    except RuntimeError as error:
        return error
    raise AssertionError("the helper raises")


def test_an_unexpected_error_is_logged_with_a_plain_trace_and_never_its_locals(logged: RecordedLog) -> None:
    problem_response(_unexpected())
    event = logged.one("unhandled_error")
    assert "exc_info" not in event, "a renderer given exc_info may expand every local of every frame"
    assert event["trace"].startswith("Traceback (most recent call last):")
    assert "in _fail_inside" in event["trace"]
    assert event["trace"].rstrip().endswith("RuntimeError: no handler for 10 properties")
    assert "SSSSSS" not in event["trace"]


def test_logging_an_unexpected_error_stays_fast_with_a_deep_document_in_a_frame(logged: RecordedLog) -> None:
    problem_response(_unexpected())
    event = logged.one("unhandled_error")
    renderer = structlog.dev.ConsoleRenderer(colors=False)  # structlog's default, rich tracebacks with locals included
    started = time.perf_counter()
    rendered = renderer(None, "error", dict(event))
    assert time.perf_counter() - started < 0.5
    assert "_fail_inside" in rendered
    assert "SSSSSS" not in rendered


def test_an_infrastructure_error_is_logged_with_a_plain_trace_too(logged: RecordedLog) -> None:
    with pytest.raises(ServiceUnavailableException) as raised:
        raise ServiceUnavailableException("the database refused the connection")
    assert problem_response(raised.value).status_code == 503
    event = logged.one("infrastructure_error")
    assert "exc_info" not in event
    assert event["trace"].rstrip().endswith("the database refused the connection")


def test_a_long_trace_keeps_its_end_where_the_error_was_raised(logged: RecordedLog) -> None:
    rows = "".join(f"row {index} of the survey export; " for index in range(1_000))
    with pytest.raises(RuntimeError) as raised:
        raise RuntimeError(rows + "the last row has no answer")
    problem_response(raised.value)
    trace = logged.one("unhandled_error")["trace"]
    assert len(trace) == TRACE_LIMIT
    assert trace.startswith("…")
    assert trace.rstrip().endswith("the last row has no answer")


def test_a_server_fault_without_a_slug_answers_503_not_a_client_error(logged: RecordedLog) -> None:
    response = problem_response(NoSuchBeanError(bean_type=TeamViewSources))
    body = body_of(response)
    assert (response.status_code, body["slug"]) == (503, "unavailable")
    assert response.headers["retry-after"] == "1"
    assert logged.one("infrastructure_error")["error_type"] == "NoSuchBeanError"
