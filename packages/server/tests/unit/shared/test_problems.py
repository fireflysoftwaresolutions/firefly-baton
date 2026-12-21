"""The problem advice: every exception a controller raises becomes the contract's RFC 9457 problem."""

import json
from collections.abc import Iterator

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError
from pyfly.context.request_context import RequestContext
from pyfly.cqrs.exceptions import CommandProcessingException, QueryProcessingException
from pyfly.kernel import ConflictException, InvalidRequestException, ValidationException
from starlette.responses import Response

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import (
    Conflict,
    PreconditionRequired,
    RateLimited,
    TransitionNotAllowed,
    Unavailable,
)
from baton_server.shared.web.problems import REQUEST_ID_ATTRIBUTE, ProblemAdvice, problem_response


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
