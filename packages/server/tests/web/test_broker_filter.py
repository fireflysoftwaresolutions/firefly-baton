"""The authentication filter in front of the broker (ADR 0049 decision 13): the broker's token endpoint
authenticates Keycloak's ``client_secret_basic`` itself while every other operation still refuses a header that is
not Bearer, and on public operations a console cookie that no longer opens a session counts as no caller, so a
browser whose session ended or idled out can sign in again; a refused bearer token stays 401 everywhere."""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator
from urllib.parse import urlsplit

import pytest
from pyfly.testing import PyFlyTestClient

from packages.server.tests.web.support import answer, web_client
from packages.server.tests.web.test_broker import Broker, _query
from packages.server.tests.web.test_broker import broker as broker

ENDED = "e" * 43
"""A console cookie of the right shape whose session the authenticator refuses (it ended or idled out)."""


def _basic() -> dict[str, str]:
    raw = base64.b64encode(b"baton-broker:" + b"x" * 40).decode("ascii")
    return {"Authorization": f"Basic {raw}"}


@pytest.fixture
async def bare() -> AsyncIterator[PyFlyTestClient]:
    """The platform's filter chain alone: each refusal below comes from the filter, before any route."""
    async with web_client(callers={}) as client:
        yield client


def test_the_broker_s_token_endpoint_reads_client_secret_basic_itself(broker: Broker) -> None:
    response = broker.client.post(
        "/auth/broker/token", content="grant_type=authorization_code", headers={**_basic(), "Content-Type": "x"}
    )
    # The handler's own answer (RFC 6749), not the filter's problem: the filter let the Basic header through.
    assert answer(response, "brokerToken", 401) == {
        "error": "invalid_client",
        "error_description": "Unknown client or wrong secret.",
    }
    assert response.headers["www-authenticate"] == 'Basic realm="baton-broker"'


@pytest.mark.parametrize(
    ("method", "path"),
    [
        pytest.param("GET", "/v1/me", id="a-read"),
        pytest.param("POST", "/v1/items", id="a-write"),
        pytest.param("GET", "/auth/broker/token", id="the-token-path-with-another-method"),
        pytest.param("GET", "/auth/broker/authorize", id="another-broker-operation"),
        pytest.param("POST", "/auth/broker/token/", id="a-longer-path"),
    ],
)
def test_every_other_operation_still_refuses_a_header_that_is_not_bearer(
    bare: PyFlyTestClient, method: str, path: str
) -> None:
    send = bare.get if method == "GET" else bare.post
    response = send(path, headers=_basic())
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")
    assert "location" not in response.headers


def test_an_ended_console_session_does_not_keep_its_browser_from_the_broker_s_sign_in(broker: Broker) -> None:
    response = broker.client.get(
        f"/auth/broker/authorize?{_query()}", headers={"Cookie": f"baton_session={ENDED}"}, follow_redirects=False
    )
    assert response.status_code == 302
    assert urlsplit(response.headers["location"]).path == "/auth/login"


def test_an_ended_console_session_still_answers_401_where_a_caller_is_needed(bare: PyFlyTestClient) -> None:
    for method, path in (("GET", "/v1/me"), ("POST", "/v1/items")):
        send = bare.get if method == "GET" else bare.post
        response = send(path, headers={"Cookie": f"baton_session={ENDED}; baton_csrf=c", "X-Baton-CSRF": "c"})
        assert response.status_code == 401, (method, path)


def test_a_refused_bearer_token_stays_401_on_a_public_operation(broker: Broker) -> None:
    response = broker.client.get(
        f"/auth/broker/authorize?{_query()}", headers={"Authorization": "Bearer btn_dev_x"}, follow_redirects=False
    )
    assert response.status_code == 401
    assert "location" not in response.headers
