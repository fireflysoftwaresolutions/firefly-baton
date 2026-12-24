"""A request body without a full RFC 8785 form never answers 500 (ADR 0055): its retry key is the digest of its bytes,
and the route answers the contract's validation problem."""

from packages.server.tests.web.support import bearer
from packages.server.tests.web.test_work import Web, web  # noqa: F401 - the work routes over HTTP


def test_a_body_nested_100000_deep_answers_422_validation_and_never_500(web: Web) -> None:  # noqa: F811 - the fixture imported above
    deep = b"[" * 100_000 + b"]" * 100_000

    answer = web.client.post(
        "/v1/items",
        content=deep,
        headers={**bearer("ben"), "Content-Type": "application/json", "Idempotency-Key": "deep-body"},
    )

    assert (answer.status_code, answer.json()["slug"]) == (422, "validation")
