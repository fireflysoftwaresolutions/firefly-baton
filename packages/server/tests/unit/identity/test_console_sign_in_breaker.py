"""The console's identity provider behind its circuit breaker (R52.4): sign-ins that keep failing open it, and the next
sign-in fails at once without calling the provider, while ``baton_breaker_open`` says so to the operator."""

from __future__ import annotations

from collections.abc import Mapping

import pytest
from pydantic import SecretStr
from pyfly.observability.metrics import MetricsRegistry

from baton_server.configuration import BatonProperties, OidcProperties
from baton_server.identity.adapters.oidc import provider as provider_module
from baton_server.identity.adapters.oidc.fetcher import Fetched, FetchFailure, FetchRefused
from baton_server.identity.adapters.oidc.outbound import OutboundCalls
from baton_server.identity.adapters.oidc.provider import OidcClient
from baton_server.identity.domain.console import LoginAttempt
from baton_server.shared.kernel.errors import Unavailable
from baton_server.shared.observability.metrics import BatonMetrics
from packages.server.tests.unit.shared.clock import START

ACME_ISSUER = "https://id.acme.example/realms/acme"


async def no_wait(seconds: float) -> None:
    return None


def attempt(state: str) -> LoginAttempt:
    return LoginAttempt(state, f"nonce-{state}", f"verifier-{state}", "/board", START)


async def test_sign_ins_that_keep_failing_open_the_breaker_and_bens_fails_at_once_without_a_call() -> None:
    """AC-239: An open circuit breaker fails at once."""
    properties = BatonProperties(
        profile="test",
        public_url="https://baton.acme.example",
        oidc=OidcProperties(issuer=ACME_ISSUER, client_id="baton-console", client_secret=SecretStr("s" * 16)),
    )
    calls = OutboundCalls(BatonMetrics(MetricsRegistry()))
    calls.identity_provider._sleep = no_wait  # the retries' backoff would only make the test slow
    console = OidcClient(properties, calls)
    asked: list[str] = []

    async def does_not_answer(method: str, uri: str, **options: Mapping[str, object]) -> Fetched:
        asked.append(uri)
        raise FetchRefused(FetchFailure.TIMEOUT)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(provider_module, "direct_request", does_not_answer)
        failed_sign_ins = 0
        while BatonMetrics.sample("baton_breaker_open", dependency="identity-provider") != 1.0:
            with pytest.raises(Unavailable, match="unreachable"):
                await console.authorization_url(attempt(f"member-{failed_sign_ins}"), redirect_uri=console_callback())
            failed_sign_ins += 1
            assert failed_sign_ins <= 5, "five failed calls open the breaker"
        asked_before_ben = len(asked)

        with pytest.raises(Unavailable) as ben:
            await console.authorization_url(attempt("ben"), redirect_uri=console_callback())

    assert asked_before_ben == 5
    assert all(uri == f"{ACME_ISSUER}/.well-known/openid-configuration" for uri in asked)
    assert len(asked) == asked_before_ben
    assert ben.value.retry_after_seconds == 30
    assert "not taking calls" in str(ben.value)
    assert BatonMetrics.sample("baton_breaker_open", dependency="identity-provider") == 1.0


def console_callback() -> str:
    return "https://baton.acme.example/auth/callback"
