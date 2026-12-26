"""The bounded fetcher of organization-entered issuers (ADR 0049 decision 7, EP-28, TM-30): the SSRF rules, the
connection to the checked address with the host name in TLS, no redirects, identity encoding and the 64 KiB cap."""

from __future__ import annotations

import asyncio
import ipaddress
from collections.abc import Callable

import httpx
import pytest

from baton_server.identity.adapters.oidc import fetcher as fetcher_module
from baton_server.identity.adapters.oidc.fetcher import (
    Address,
    BoundedFetcher,
    FetchFailure,
    FetchRefused,
    address_allowed,
)


def resolving(*addresses: str) -> Callable[[str, int], object]:
    async def resolve(host: str, port: int) -> list[Address]:
        return [ipaddress.ip_address(address) for address in addresses]

    return resolve


class Server:
    def __init__(self, respond: Callable[[httpx.Request], httpx.Response] | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.respond = respond or (lambda request: httpx.Response(200, json={"issuer": "https://id.acme.example"}))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.respond(request)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle), follow_redirects=False, trust_env=False)


def fetcher(
    server: Server, *addresses: str, private: tuple[str, ...] = (), insecure: tuple[str, ...] = ()
) -> BoundedFetcher:
    return BoundedFetcher(
        private_hosts=private,
        insecure_hosts=insecure,
        resolver=resolving(*(addresses or ("93.184.215.14",))),  # type: ignore[arg-type]
        client_factory=server.client,
    )


async def refused(item: BoundedFetcher, url: str) -> FetchFailure:
    with pytest.raises(FetchRefused) as raised:
        await item.request("GET", url)
    return raised.value.reason


async def test_the_request_goes_to_the_checked_address_with_the_host_in_host_and_tls() -> None:
    server = Server()
    fetched = await fetcher(server, "93.184.215.14").request(
        "GET", "https://id.acme.example/.well-known/openid-configuration"
    )
    request = server.requests[0]
    assert fetched.status == 200
    assert (request.url.host, request.url.port or 443, request.url.path) == (
        "93.184.215.14",
        443,
        "/.well-known/openid-configuration",
    )
    assert request.headers["host"] == "id.acme.example"
    assert request.extensions["sni_hostname"] == "id.acme.example"
    assert request.headers["accept-encoding"] == "identity"


async def test_an_ipv6_address_and_a_port_keep_their_form() -> None:
    server = Server()
    await fetcher(server, "2606:4700::6810:84e5").request("GET", "https://id.acme.example:8443/x?y=1")
    request = server.requests[0]
    assert (request.url.host, request.url.port, request.url.query) == ("2606:4700::6810:84e5", 8443, b"y=1")
    assert request.headers["host"] == "id.acme.example:8443"


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1", "10.0.0.5", "172.16.3.4", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0",  # noqa: S104 - an address to refuse
        "192.0.0.192", "198.18.0.1", "224.0.0.1", "255.255.255.255", "::1", "fd00:ec2::254", "fe80::1", "fc00::1",
        "::ffff:10.0.0.1", "::ffff:8.8.8.8", "64:ff9b::a00:1", "2002:a00:1::", "2001:0:4136:e378::1", "::",
    ],
)  # fmt: skip
async def test_an_issuer_resolving_to_a_non_global_address_is_refused(address: str) -> None:
    server = Server()
    assert await refused(fetcher(server, address), "https://id.acme.example/x") is FetchFailure.ADDRESS
    assert server.requests == []


async def test_one_private_address_among_public_ones_refuses_the_host() -> None:
    server = Server()
    assert (
        await refused(fetcher(server, "93.184.215.14", "10.0.0.5"), "https://id.acme.example/x") is FetchFailure.ADDRESS
    )


async def test_an_ip_literal_is_checked_like_a_resolved_address() -> None:
    server = Server()
    assert await refused(fetcher(server), "https://169.254.169.254/latest/meta-data") is FetchFailure.ADDRESS
    assert await refused(fetcher(server), "https://[::ffff:127.0.0.1]/") is FetchFailure.ADDRESS


async def test_a_private_issuer_may_resolve_privately_but_never_to_metadata_or_embedded_forms() -> None:
    server = Server()
    allowed = fetcher(server, "10.1.2.3", private=("idp.corp.example",))
    assert (await allowed.request("GET", "https://idp.corp.example/x")).status == 200
    for address in ("169.254.169.254", "fd00:ec2::254", "::ffff:10.1.2.3", "100.64.0.1"):
        item = fetcher(server, address, private=("idp.corp.example",))
        assert await refused(item, "https://idp.corp.example/x") is FetchFailure.ADDRESS
    assert (
        await refused(fetcher(server, "10.1.2.3", private=("idp.corp.example",)), "https://other.corp.example/x")
        is FetchFailure.ADDRESS
    )


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("http://id.acme.example/x", FetchFailure.SCHEME),
        ("ftp://id.acme.example/x", FetchFailure.SCHEME),
        ("https://user:pw@id.acme.example/x", FetchFailure.URL),
        ("https://id.acme.example/x#fragment", FetchFailure.URL),
        ("https:///x", FetchFailure.URL),
        ("https://id.acme.example:99999/x", FetchFailure.URL),
    ],
)
async def test_only_absolute_https_urls_without_credentials_are_fetched(url: str, reason: FetchFailure) -> None:
    assert await refused(fetcher(Server()), url) is reason


async def test_plain_http_only_for_an_insecure_issuers_host() -> None:
    server = Server()
    item = fetcher(server, "127.0.0.1", private=("127.0.0.1",), insecure=("127.0.0.1",))
    assert (await item.request("GET", "http://127.0.0.1:8080/realms/google")).status == 200
    assert "sni_hostname" not in server.requests[0].extensions


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
async def test_a_redirect_is_refused(status: int) -> None:
    server = Server(lambda request: httpx.Response(status, headers={"location": "https://169.254.169.254/"}))
    assert await refused(fetcher(server), "https://id.acme.example/x") is FetchFailure.REDIRECT
    assert len(server.requests) == 1


async def test_a_body_over_64_kib_is_refused_whether_or_not_it_says_its_length() -> None:
    big = b"x" * (64 * 1024 + 1)
    declared = Server(lambda request: httpx.Response(200, content=big))
    assert await refused(fetcher(declared), "https://id.acme.example/x") is FetchFailure.TOO_LARGE

    async def chunks():
        for _ in range(65):
            yield b"y" * 1024

    streamed = Server(lambda request: httpx.Response(200, content=chunks()))
    assert await refused(fetcher(streamed), "https://id.acme.example/x") is FetchFailure.TOO_LARGE
    exact = Server(lambda request: httpx.Response(200, content=b"z" * (64 * 1024)))
    assert len((await fetcher(exact).request("GET", "https://id.acme.example/x")).content) == 64 * 1024


async def test_a_compressed_answer_is_refused() -> None:
    server = Server(lambda request: httpx.Response(200, content=b"\x1f\x8b", headers={"content-encoding": "gzip"}))
    assert await refused(fetcher(server), "https://id.acme.example/x") is FetchFailure.ENCODING


async def test_a_resolver_failure_and_a_transport_failure_are_transient() -> None:
    async def fails(host: str, port: int) -> list[Address]:
        raise OSError("no such host")

    item = BoundedFetcher(resolver=fails, client_factory=Server().client)
    with pytest.raises(FetchRefused) as raised:
        await item.request("GET", "https://id.acme.example/x")
    assert raised.value.transient

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(FetchRefused) as raised:
        await fetcher(Server(broken)).request("GET", "https://id.acme.example/x")
    assert (raised.value.reason, raised.value.transient) == (FetchFailure.UNREACHABLE, True)
    with pytest.raises(FetchRefused) as raised:
        await fetcher(Server(), "10.0.0.1").request("GET", "https://id.acme.example/x")
    assert not raised.value.transient


def test_global_unicast_is_allowed_and_loopback_only_for_private_hosts() -> None:
    assert address_allowed(ipaddress.ip_address("8.8.8.8"), private=False)
    assert address_allowed(ipaddress.ip_address("2606:4700::1"), private=False)
    assert not address_allowed(ipaddress.ip_address("127.0.0.1"), private=False)
    assert address_allowed(ipaddress.ip_address("127.0.0.1"), private=True)
    assert address_allowed(ipaddress.ip_address("::1"), private=True)


async def test_the_key_set_fetcher_answers_raw_bytes_of_a_200_only() -> None:
    ok = Server(lambda request: httpx.Response(200, content=b'{"keys": []}'))
    assert await fetcher(ok).get_bytes("https://id.acme.example/keys", timeout=5.0, max_bytes=1024) == b'{"keys": []}'
    missing = Server(lambda request: httpx.Response(404))
    with pytest.raises(FetchRefused):
        await fetcher(missing).get_bytes("https://id.acme.example/keys", timeout=5.0, max_bytes=1024)


async def test_one_deadline_covers_the_lookup_and_the_answer_together(monkeypatch: pytest.MonkeyPatch) -> None:
    """A slow resolver and a slow answer, each within the deadline alone, cannot add up past it."""
    monkeypatch.setattr(fetcher_module, "TOTAL_SECONDS", 0.3)

    async def slow_lookup(host: str, port: int) -> list[Address]:
        await asyncio.sleep(0.2)
        return [ipaddress.ip_address("93.184.215.14")]

    async def slow_answer(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.2)
        return httpx.Response(200, json={})

    def client() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(slow_answer), follow_redirects=False, trust_env=False)

    item = BoundedFetcher(resolver=slow_lookup, client_factory=client)
    assert await refused(item, "https://id.acme.example/x") is FetchFailure.TIMEOUT
