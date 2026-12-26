"""Which token buckets a request takes (C-BE-20): per principal, per session, per console session, per address."""

import uuid

import pytest
from pyfly.core import Config
from starlette.requests import Request

from baton_server.configuration import BatonProperties
from baton_server.integration.console.reports import PER_ADDRESS, PER_REPLICA
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import Principal, PrincipalKind, Scope, Surface
from baton_server.shared.web.principal import security_context_for
from baton_server.shared.web.security import (
    CLAIMS_AND_CHECKS,
    CODE_ENTRY,
    DEVICE_CODES,
    DISCOVERY,
    MUTATIONS,
    SIGN_IN_STARTS,
    BucketMap,
    Limit,
    RateLimitFilter,
)

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
TOKEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000aa")
SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000bb")
CONSOLE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000cc")


def limiter(proxies: str = "") -> RateLimitFilter:
    properties = Config(
        {"baton": {"profile": "test", "public-url": "http://127.0.0.1:8080", "trusted-proxies": proxies}}
    ).bind(BatonProperties)
    return RateLimitFilter(properties)


def request(
    method: str, path: str, *, who: Principal | None = None, peer: str = "198.51.100.4", forwarded: str = ""
) -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": headers,
        "query_string": b"",
        "client": (peer, 50000),
        "state": {"security_context": security_context_for(who)} if who is not None else {},
    }
    return Request(scope)


def session_principal(**fields: object) -> Principal:
    values: dict[str, object] = {
        "org_id": ORG,
        "kind": PrincipalKind.MEMBER,
        "scopes": frozenset({Scope.CLAIMS}),
        "trust": TrustLevel.DEVICE_HOOK,
        "surface": Surface.LOCAL,
        "member_id": uuid.uuid4(),
        "token_id": TOKEN,
        "session_id": SESSION,
    }
    values.update(fields)
    return Principal(**values)  # type: ignore[arg-type]


def test_a_claim_takes_the_session_bucket_and_the_principals_mutation_bucket() -> None:
    keys = limiter().keys(request("POST", "/v1/claims", who=session_principal()))
    assert keys == [(f"claims:{ORG}:{SESSION}", CLAIMS_AND_CHECKS), (f"mutations:{ORG}:{TOKEN}", MUTATIONS)]


def test_a_read_takes_no_bucket_and_a_check_takes_the_session_and_mutation_buckets() -> None:
    assert limiter().keys(request("GET", "/v1/claims", who=session_principal())) == []
    assert limiter().keys(request("POST", "/v1/checks", who=session_principal())) == [
        (f"claims:{ORG}:{SESSION}", CLAIMS_AND_CHECKS),
        (f"mutations:{ORG}:{TOKEN}", MUTATIONS),
    ]


def test_code_entry_is_limited_per_console_session() -> None:
    console = session_principal(token_id=None, session_id=None, console_session_id=CONSOLE)
    keys = limiter().keys(request("POST", "/v1/auth/device/approve", who=console))
    assert (f"code-entry:{ORG}:{CONSOLE}", CODE_ENTRY) in keys


def test_unauthenticated_paths_are_limited_per_address_behind_a_trusted_proxy_only() -> None:
    direct = limiter().keys(request("POST", "/v1/auth/device/code", forwarded="203.0.113.9"))
    assert direct == [("device-code:198.51.100.4", DEVICE_CODES)]
    proxied = limiter("198.51.100.4").keys(request("GET", "/v1/meta", forwarded="203.0.113.9"))
    assert proxied == [("discovery:203.0.113.9", DISCOVERY)]


@pytest.mark.parametrize(
    ("proxies", "forwarded", "caller"),
    [
        ("198.51.100.4", "6.6.6.6, 203.0.113.9", "203.0.113.9"),  # the client's own entry on the left is not believed
        ("198.51.100.4,10.0.0.2", "6.6.6.6, 203.0.113.9, 10.0.0.2", "203.0.113.9"),  # past every trusted hop
        ("198.51.100.4", "203.0.113.9, not-an-address", "198.51.100.4"),  # a malformed hop: the proxy itself
        ("198.51.100.4", "", "198.51.100.4"),
    ],
)
def test_the_caller_is_the_first_untrusted_address_from_the_right_of_x_forwarded_for(
    proxies: str, forwarded: str, caller: str
) -> None:
    keys = limiter(proxies).keys(request("GET", "/v1/meta", forwarded=forwarded))
    assert keys == [(f"discovery:{caller}", DISCOVERY)]


async def test_a_bucket_refuses_past_its_tokens_and_names_the_wait() -> None:
    buckets = BucketMap()
    for _ in range(10):
        assert await buckets.take("device-code:198.51.100.4", DEVICE_CODES) is None
    wait = await buckets.take("device-code:198.51.100.4", DEVICE_CODES)
    assert wait is not None
    assert 55 <= wait <= 60
    assert await buckets.take("device-code:198.51.100.5", DEVICE_CODES) is None


async def test_the_bucket_map_forgets_the_least_recently_used_key_past_its_capacity() -> None:
    buckets = BucketMap(capacity=2)
    for _ in range(10):
        await buckets.take("a", DEVICE_CODES)
    await buckets.take("b", DEVICE_CODES)
    await buckets.take("c", DEVICE_CODES)
    assert await buckets.take("a", DEVICE_CODES) is None


@pytest.mark.parametrize(
    ("limit", "replica"),
    [
        (SIGN_IN_STARTS, 20),
        (DEVICE_CODES, 8),
        (DISCOVERY, 60),
        (PER_ADDRESS, 28),
        (PER_REPLICA, 600),
    ],
)
async def test_the_four_workers_of_a_replica_together_give_a_key_at_most_its_budget(
    monkeypatch: pytest.MonkeyPatch, limit: Limit, replica: int
) -> None:
    """C-BE-20: each Uvicorn worker keeps its own buckets, so with the replica's worker count of 4 each takes its share
    of the budget (the budget over 4, at least 1): one client address reaching every worker gets 20 sign-in starts in
    all, not 80, and 8 device codes of 10, 28 of the 30 CSP reports a minute."""
    monkeypatch.setenv("_PYFLY_WORKERS", "4")
    workers = [BucketMap() for _ in range(4)]

    allowed = 0
    for worker in workers:
        while await worker.take("203.0.113.9", limit) is None:
            allowed += 1

    assert allowed == replica


async def test_a_signed_in_callers_throughput_budget_is_each_workers_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    """C-BE-20: mutations and claims and checks are budgets of callers whose tokens can be revoked, kept whole per
    worker, so a device whose keep-alive connection reaches one worker still gets its 20 checks a second there."""
    monkeypatch.setenv("_PYFLY_WORKERS", "4")
    worker = BucketMap()

    allowed = 0
    while await worker.take("claims:session", CLAIMS_AND_CHECKS) is None and allowed < 100:
        allowed += 1

    assert allowed >= CLAIMS_AND_CHECKS.tokens


async def test_a_console_sessions_code_entry_is_each_workers_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    """C-BE-20: code entry sits behind a signed-in console session, whose keep-alive connection reaches one worker,
    and a user code locks after 5 failed approvals. So that worker gives the session the whole 5 at once, then one
    every 2 minutes: a second device approval, or a retry after a typo, never waits 10 minutes there."""
    monkeypatch.setenv("_PYFLY_WORKERS", "4")
    worker = BucketMap()

    answers = [await worker.take(f"code-entry:{ORG}:{CONSOLE}", CODE_ENTRY) for _ in range(6)]

    assert answers[:5] == [None] * 5
    assert answers[5] is not None
    assert 115 <= answers[5] <= 120
