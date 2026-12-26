"""The bounded fetcher and discovery against a local HTTP server on real sockets (ADR 0049 decision 7, TM-30): the
connection goes to the checked address with the host name in ``Host``, a redirect is not followed, the body is cut at
64 KiB while it streams, a host that resolves privately is refused before any connection, and an emulated provider
on an insecure issuer's host is discovered end to end."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
from collections.abc import AsyncIterator, Callable

import pytest

from baton_server.identity.adapters.oidc.discovery import discover
from baton_server.identity.adapters.oidc.fetcher import Address, BoundedFetcher, FetchFailure, FetchRefused
from baton_server.identity.adapters.oidc.outbound import Outbound
from baton_server.identity.domain.providers import ProviderSettings

type Respond = Callable[[str, dict[str, str]], bytes]


def http(status: int, body: bytes = b"", headers: dict[str, str] | None = None) -> bytes:
    lines = [f"HTTP/1.1 {status} X", f"Content-Length: {len(body)}", "Connection: close"]
    lines += [f"{name}: {value}" for name, value in (headers or {}).items()]
    return ("\r\n".join(lines) + "\r\n\r\n").encode() + body


class Server:
    def __init__(self, respond: Respond) -> None:
        self.respond = respond
        self.seen: list[tuple[str, dict[str, str]]] = []
        self.port = 0

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        request_line, *header_lines = head.strip().split("\r\n")
        headers = {line.split(":", 1)[0].lower(): line.split(":", 1)[1].strip() for line in header_lines}
        if "content-length" in headers:
            await reader.readexactly(int(headers["content-length"]))
        target = request_line.split(" ")[1]
        self.seen.append((target, headers))
        writer.write(self.respond(target, headers))
        with contextlib.suppress(ConnectionError):
            await writer.drain()
        writer.close()


@contextlib.asynccontextmanager
async def serving(respond: Respond) -> AsyncIterator[Server]:
    server = Server(respond)
    listener = await asyncio.start_server(server.handle, "127.0.0.1", 0)
    server.port = listener.sockets[0].getsockname()[1]
    try:
        yield server
    finally:
        listener.close()
        await listener.wait_closed()


def to_loopback(host: str, port: int) -> object:
    async def resolve(name: str, port_: int) -> list[Address]:
        return [ipaddress.ip_address("127.0.0.1")]

    return resolve


def fetcher(*, private: bool = True) -> BoundedFetcher:
    return BoundedFetcher(
        private_hosts=("idp.test",) if private else (),
        insecure_hosts=("idp.test",),
        resolver=to_loopback("idp.test", 0),  # type: ignore[arg-type]
    )


async def test_the_request_reaches_the_checked_address_with_the_host_name_in_host() -> None:
    async with serving(
        lambda target, headers: http(200, b'{"ok": true}', {"Content-Type": "application/json"})
    ) as server:
        fetched = await fetcher().request("GET", f"http://idp.test:{server.port}/realms/acme?x=1")
    assert fetched.json_object() == {"ok": True}
    target, headers = server.seen[0]
    assert target == "/realms/acme?x=1"
    assert headers["host"] == f"idp.test:{server.port}"
    assert headers["accept-encoding"] == "identity"


async def test_a_redirect_to_the_metadata_address_is_not_followed() -> None:
    redirect = http(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
    async with serving(lambda target, headers: redirect) as server:
        with pytest.raises(FetchRefused) as raised:
            await fetcher().request("GET", f"http://idp.test:{server.port}/")
    assert raised.value.reason is FetchFailure.REDIRECT
    assert len(server.seen) == 1


async def test_a_body_without_a_length_is_cut_at_64_kib_while_it_streams() -> None:
    def endless(target: str, headers: dict[str, str]) -> bytes:
        return b"HTTP/1.1 200 X\r\nConnection: close\r\n\r\n" + b"a" * (200 * 1024)

    async with serving(endless) as server:
        with pytest.raises(FetchRefused) as raised:
            await fetcher().request("GET", f"http://idp.test:{server.port}/")
    assert raised.value.reason is FetchFailure.TOO_LARGE


async def test_a_host_resolving_privately_is_refused_before_any_connection() -> None:
    async with serving(lambda target, headers: http(200)) as server:
        with pytest.raises(FetchRefused) as raised:
            await fetcher(private=False).request("GET", f"http://idp.test:{server.port}/")
    assert raised.value.reason is FetchFailure.ADDRESS
    assert server.seen == []


async def test_an_emulated_provider_on_an_insecure_issuers_host_is_discovered() -> None:
    def provider(target: str, headers: dict[str, str]) -> bytes:
        issuer = f"http://idp.test:{headers['host'].split(':')[1]}/realms/acme-oidc"
        document = {
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/protocol/openid-connect/auth",
            "token_endpoint": f"{issuer}/protocol/openid-connect/token",
            "jwks_uri": f"{issuer}/protocol/openid-connect/certs",
            "code_challenge_methods_supported": ["plain", "S256"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
            "authorization_response_iss_parameter_supported": True,
        }
        return http(200, json.dumps(document).encode(), {"Content-Type": "application/json"})

    async with serving(provider) as server:
        settings = ProviderSettings.oidc(issuer=f"http://idp.test:{server.port}/realms/acme-oidc", client_id="baton")
        metadata = await discover(settings, fetcher=fetcher(), outbound=Outbound("provider:it"))
    assert metadata.token_endpoint.endswith("/protocol/openid-connect/token")
    assert metadata.iss_parameter
    assert server.seen[0][0] == "/realms/acme-oidc/.well-known/openid-configuration"
