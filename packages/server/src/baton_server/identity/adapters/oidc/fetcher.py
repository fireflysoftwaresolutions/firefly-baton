"""Bounded HTTP for identity providers (ADR 0049 decision 7, EP-28, TM-30).

Two fetchers share one transport:

- ``BoundedFetcher`` reaches an issuer an organization admin entered, so it cannot be trusted to point anywhere
  safe (server-side request forgery). It takes HTTPS only (plain HTTP only for a host in
  ``baton.identity.emulation.insecure-issuers``, which only the dev and test profiles may set); it resolves the host
  and checks every A and AAAA address before connecting, refusing anything but global unicast addresses unless
  ``baton.identity.private-issuers`` names the host; it connects to the address it checked, with the host name in
  ``Host`` and in TLS (SNI and certificate verification), so a second DNS answer cannot move it elsewhere.
  Embedded IPv4 forms (IPv4-mapped, 6to4, NAT64, Teredo), carrier-grade NAT, benchmarking, IETF protocol, multicast,
  broadcast and link-local addresses, the cloud metadata addresses among them, are refused for every host.
- ``direct_request`` reaches the operator's own endpoints (the deployment provider, Keycloak), which the operator
  configured and may run on a private network; it keeps every other bound.

Both: no redirects, no proxy or certificates from the environment (``trust_env`` off), ``Accept-Encoding:
identity`` with any other encoding refused, ``httpx.Timeout(5.0, connect=2.0)`` within a 5-second total budget, and
at most 64 KiB read as a stream. A refusal is a ``FetchRefused`` naming its reason, never the host or what it sent.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import socket
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, cast
from urllib.parse import SplitResult, urlsplit, urlunsplit

import httpx

TIMEOUT = httpx.Timeout(5.0, connect=2.0)
TOTAL_SECONDS = 5.0
MAX_BYTES = 64 * 1024
_REDIRECTS = frozenset({301, 302, 303, 307, 308})

type Address = ipaddress.IPv4Address | ipaddress.IPv6Address
type Resolver = Callable[[str, int], Awaitable[list[Address]]]

# Refused for every host, private issuers included: embedded IPv4 forms, shared and special-purpose IPv4 ranges,
# link-local (169.254.169.254 and fd00:ec2::254 are the cloud metadata services), multicast and broadcast.
ALWAYS_REFUSED = tuple(
    ipaddress.ip_network(network)
    for network in (
        "0.0.0.0/8",
        "100.64.0.0/10",
        "169.254.0.0/16",
        "192.0.0.0/24",
        "198.18.0.0/15",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "::/128",
        "::ffff:0:0/96",
        "64:ff9b::/96",
        "64:ff9b:1::/48",
        "2001::/32",
        "2002::/16",
        "fd00:ec2::254/128",
        "fe80::/10",
        "ff00::/8",
    )
)


class FetchFailure(StrEnum):
    SCHEME = "scheme"
    URL = "url"
    ADDRESS = "address"
    RESOLVE = "resolve"
    REDIRECT = "redirect"
    TOO_LARGE = "too_large"
    ENCODING = "encoding"
    TIMEOUT = "timeout"
    UNREACHABLE = "unreachable"

    @property
    def transient(self) -> bool:
        """A failure of the dependency that may pass (a retry may help, the breaker counts it)."""
        return self in (FetchFailure.RESOLVE, FetchFailure.TIMEOUT, FetchFailure.UNREACHABLE)


class FetchRefused(Exception):  # noqa: N818 - a refusal, not a programming error
    def __init__(self, reason: FetchFailure) -> None:
        super().__init__(f"the request was not made or not read: {reason.value}")
        self.reason = reason

    @property
    def transient(self) -> bool:
        return self.reason.transient


@dataclass(frozen=True, slots=True)
class Fetched:
    status: int
    content: bytes
    content_type: str | None

    def json_object(self) -> dict[str, Any] | None:
        """The body as a JSON object, or None."""
        try:
            document = json.loads(self.content)
        except ValueError:
            return None
        return cast("dict[str, Any]", document) if isinstance(document, dict) else None

    @property
    def retryable(self) -> bool:
        return self.status in (408, 425, 429, 500, 502, 503, 504)


def address_allowed(address: Address, *, private: bool) -> bool:
    """Whether a resolved address may be connected to: a global unicast address, or (``private``) also a private,
    unique local or loopback one; never one of ``ALWAYS_REFUSED``."""
    if any(address in network for network in ALWAYS_REFUSED if network.version == address.version):
        return False
    if address.is_multicast or address.is_unspecified or address.is_link_local:
        return False
    if isinstance(address, ipaddress.IPv4Address) and address == ipaddress.IPv4Address("255.255.255.255"):
        return False
    if private and (address.is_private or address.is_loopback):
        return True
    return address.is_global and not address.is_reserved


async def system_resolver(host: str, port: int) -> list[Address]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    found: dict[str, Address] = {}
    for _family, _type, _proto, _name, sockaddr in infos:
        text = str(sockaddr[0]).split("%", 1)[0]
        found[text] = ipaddress.ip_address(text)
    return list(found.values())


def checked_url(url: str, *, insecure_hosts: Collection[str]) -> SplitResult:
    """An absolute URL without credentials or a fragment, HTTPS or (for an insecure issuer's host) HTTP."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise FetchRefused(FetchFailure.URL) from None
    if not parts.hostname or parts.username is not None or parts.password is not None or parts.fragment:
        raise FetchRefused(FetchFailure.URL)
    if port is not None and not 1 <= port <= 65535:
        raise FetchRefused(FetchFailure.URL)
    if parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in insecure_hosts):
        return parts
    raise FetchRefused(FetchFailure.SCHEME)


def _host_header(parts: SplitResult) -> str:
    host = cast("str", parts.hostname)
    shown = f"[{host}]" if ":" in host else host
    default = 443 if parts.scheme == "https" else 80
    return shown if parts.port in (None, default) else f"{shown}:{parts.port}"


def _pinned(parts: SplitResult, address: Address) -> str:
    """The same URL with the checked address as its host."""
    port = parts.port or (443 if parts.scheme == "https" else 80)
    shown = f"[{address}]" if address.version == 6 else str(address)
    return urlunsplit((parts.scheme, f"{shown}:{port}", parts.path or "/", parts.query, ""))


async def _transport(
    method: str,
    url: str,
    *,
    headers: Mapping[str, str],
    extensions: dict[str, Any],
    data: Mapping[str, str] | None,
    auth: tuple[str, str] | None,
    max_bytes: int,
    client_factory: Callable[[], httpx.AsyncClient],
    content: bytes | None = None,
) -> Fetched:
    sent = {"Accept-Encoding": "identity", **headers}
    try:
        async with (
            asyncio.timeout(TOTAL_SECONDS),
            client_factory() as client,
            client.stream(
                method, url, headers=sent, data=data, content=content, auth=auth, extensions=extensions
            ) as response,
        ):
            if response.status_code in _REDIRECTS:
                raise FetchRefused(FetchFailure.REDIRECT)
            if response.headers.get("content-encoding", "identity").strip().lower() not in ("", "identity"):
                raise FetchRefused(FetchFailure.ENCODING)
            declared = response.headers.get("content-length")
            if declared is not None and declared.isdigit() and int(declared) > max_bytes:
                raise FetchRefused(FetchFailure.TOO_LARGE)
            body = bytearray()
            # Any encoding but identity was refused above, so the decoded bytes are the bytes sent.
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > max_bytes:
                    raise FetchRefused(FetchFailure.TOO_LARGE)
            return Fetched(response.status_code, bytes(body), response.headers.get("content-type"))
    except TimeoutError:
        raise FetchRefused(FetchFailure.TIMEOUT) from None
    except httpx.TimeoutException:
        raise FetchRefused(FetchFailure.TIMEOUT) from None
    except httpx.HTTPError:
        raise FetchRefused(FetchFailure.UNREACHABLE) from None


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, trust_env=False)


async def direct_request(
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    data: Mapping[str, str] | None = None,
    content: bytes | None = None,
    auth: tuple[str, str] | None = None,
    max_bytes: int = MAX_BYTES,
    client_factory: Callable[[], httpx.AsyncClient] = _client,
) -> Fetched:
    """A request to an endpoint the operator configured: every bound but the address rules."""
    return await _transport(
        method,
        url,
        headers=headers or {},
        extensions={},
        data=data,
        content=content,
        auth=auth,
        max_bytes=max_bytes,
        client_factory=client_factory,
    )


class BoundedFetcher:
    """Requests to an organization-entered issuer and the endpoints its discovery names."""

    def __init__(
        self,
        *,
        private_hosts: Collection[str] = (),
        insecure_hosts: Collection[str] = (),
        resolver: Resolver = system_resolver,
        client_factory: Callable[[], httpx.AsyncClient] = _client,
    ) -> None:
        self._private = frozenset(host.lower() for host in private_hosts)
        self._insecure = frozenset(host.lower() for host in insecure_hosts)
        self._resolve = resolver
        self._client_factory = client_factory

    @property
    def insecure_hosts(self) -> frozenset[str]:
        return self._insecure

    def check(self, url: str) -> SplitResult:
        return checked_url(url, insecure_hosts=self._insecure)

    async def address_for(self, parts: SplitResult) -> Address:
        """The address to connect to: every address the host resolves to must be allowed."""
        host = cast("str", parts.hostname).rstrip(".").lower()
        private = host in self._private
        try:
            addresses: list[Address] = [ipaddress.ip_address(host)]
        except ValueError:
            try:
                async with asyncio.timeout(TOTAL_SECONDS):
                    addresses = await self._resolve(host, parts.port or (443 if parts.scheme == "https" else 80))
            except (OSError, TimeoutError, UnicodeError):
                raise FetchRefused(FetchFailure.RESOLVE) from None
        if not addresses:
            raise FetchRefused(FetchFailure.RESOLVE)
        if not all(address_allowed(address, private=private) for address in addresses):
            raise FetchRefused(FetchFailure.ADDRESS)
        return addresses[0]

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        data: Mapping[str, str] | None = None,
        auth: tuple[str, str] | None = None,
        max_bytes: int = MAX_BYTES,
    ) -> Fetched:
        """One deadline of ``TOTAL_SECONDS`` around the lookup and the request together, so a slow resolver and a
        slow answer cannot add up."""
        parts = self.check(url)
        try:
            async with asyncio.timeout(TOTAL_SECONDS):
                address = await self.address_for(parts)
                sent = {**(headers or {}), "Host": _host_header(parts)}
                extensions: dict[str, Any] = {"sni_hostname": parts.hostname} if parts.scheme == "https" else {}
                return await _transport(
                    method,
                    _pinned(parts, address),
                    headers=sent,
                    extensions=extensions,
                    data=data,
                    auth=auth,
                    max_bytes=max_bytes,
                    client_factory=self._client_factory,
                )
        except TimeoutError:
            raise FetchRefused(FetchFailure.TIMEOUT) from None

    async def get_bytes(self, uri: str, *, timeout: float, max_bytes: int) -> bytes:  # noqa: ASYNC109 - pyfly's AsyncJWKSFetcher protocol
        """pyfly's ``AsyncJWKSFetcher``: the key set's raw bytes on 200, refused otherwise."""
        async with asyncio.timeout(min(timeout, TOTAL_SECONDS)):
            fetched = await self.request("GET", uri, headers={"Accept": "application/json"}, max_bytes=max_bytes)
        if fetched.status != 200:
            raise FetchRefused(FetchFailure.UNREACHABLE)
        return fetched.content
