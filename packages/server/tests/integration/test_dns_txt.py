"""The DNS TXT client against local resolvers on real sockets (ADR 0049 decision 14): a UDP answer, a truncated
answer asked again over TCP, a spoofed answer from another port ignored, NXDOMAIN, and no resolver answering."""

from __future__ import annotations

import asyncio
import contextlib
import struct
from collections.abc import AsyncIterator, Callable

import pytest

from baton_server.identity.adapters.dns.txt import DnsUnavailable, TxtResolver, encode_name

NAME = "_baton-challenge.acme.example"
VALUE = b"baton-domain-verification=" + b"Z" * 43

type Answerer = Callable[[bytes], bytes | None]


def answer(
    message: bytes, *, records: list[bytes], rcode: int = 0, truncated: bool = False, id_change: int = 0
) -> bytes:
    query_id = struct.unpack("!H", message[:2])[0] ^ id_change
    question = message[12:]
    flags = 0x8180 | rcode | (0x0200 if truncated else 0)
    items = b""
    for record in records:
        rdata = bytes([len(record)]) + record
        items += b"\xc0\x0c" + struct.pack("!HHIH", 16, 1, 60, len(rdata)) + rdata
    return struct.pack("!HHHHHH", query_id, flags, 1, len(records), 0, 0) + question + items


class Udp(asyncio.DatagramProtocol):
    def __init__(self, answerer: Answerer, spoof: asyncio.DatagramTransport | None = None) -> None:
        self.answerer = answerer
        self.spoof = spoof
        self.transport: asyncio.DatagramTransport | None = None
        self.queries = 0

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str | int, ...]) -> None:
        self.queries += 1
        if self.spoof is not None:
            self.spoof.sendto(answer(data, records=[b"spoofed"]), addr)
        reply = self.answerer(data)
        if reply is not None and self.transport is not None:
            self.transport.sendto(reply, addr)


@contextlib.asynccontextmanager
async def resolver(
    answerer: Answerer, *, tcp: Answerer | None = None, spoof: bool = False
) -> AsyncIterator[tuple[tuple[str, int], Udp]]:
    loop = asyncio.get_running_loop()
    spoofer = None
    if spoof:
        spoofer, _ = await loop.create_datagram_endpoint(asyncio.DatagramProtocol, local_addr=("127.0.0.1", 0))
    transport, protocol = await loop.create_datagram_endpoint(
        lambda: Udp(answerer, spoofer), local_addr=("127.0.0.1", 0)
    )
    port = transport.get_extra_info("sockname")[1]
    server = None
    if tcp is not None:

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            (length,) = struct.unpack("!H", await reader.readexactly(2))
            reply = tcp(await reader.readexactly(length))
            if reply is not None:
                writer.write(struct.pack("!H", len(reply)) + reply)
                await writer.drain()
            writer.close()

        server = await asyncio.start_server(handle, "127.0.0.1", port)
    try:
        yield ("127.0.0.1", port), protocol
    finally:
        transport.close()
        if spoofer is not None:
            spoofer.close()
        if server is not None:
            server.close()
            await server.wait_closed()


async def test_the_txt_records_of_the_challenge_name_come_back_over_udp() -> None:
    async with resolver(lambda message: answer(message, records=[VALUE, b"v=spf1 -all"])) as (address, _):
        records = await TxtResolver([address]).txt(NAME)
    assert records == (VALUE.decode(), "v=spf1 -all")


async def test_a_truncated_answer_is_asked_again_over_tcp() -> None:
    def udp(message: bytes) -> bytes:
        return answer(message, records=[], truncated=True)

    def tcp(message: bytes) -> bytes:
        return answer(message, records=[VALUE])

    async with resolver(udp, tcp=tcp) as (address, _):
        assert await TxtResolver([address]).txt(NAME) == (VALUE.decode(),)


async def test_an_answer_from_another_port_or_with_another_id_is_ignored() -> None:
    async with resolver(lambda message: answer(message, records=[VALUE]), spoof=True) as (address, _):
        assert await TxtResolver([address]).txt(NAME) == (VALUE.decode(),)
    async with resolver(lambda message: answer(message, records=[b"forged"], id_change=1)) as (address, _):
        with pytest.raises(DnsUnavailable):
            await TxtResolver([address], wait_seconds=0.3).txt(NAME)


async def test_nxdomain_means_no_record() -> None:
    async with resolver(lambda message: answer(message, records=[], rcode=3)) as (address, _):
        assert await TxtResolver([address]).txt(NAME) == ()


async def test_the_next_resolver_is_asked_when_one_is_silent_and_none_answering_is_unavailable() -> None:
    async with (
        resolver(lambda message: None) as (silent, _),
        resolver(lambda message: answer(message, records=[VALUE])) as (good, _),
    ):
        assert await TxtResolver([silent, good], wait_seconds=0.3).txt(NAME) == (VALUE.decode(),)
        with pytest.raises(DnsUnavailable):
            await TxtResolver([silent], wait_seconds=0.3).txt(NAME)


async def test_a_name_that_is_not_ascii_labels_is_refused_before_any_query() -> None:
    async with resolver(lambda message: answer(message, records=[VALUE])) as (address, protocol):
        with pytest.raises(ValueError, match="ASCII"):
            await TxtResolver([address]).txt("_baton-challenge.bücher.example")
        assert protocol.queries == 0
    assert encode_name("a.example").startswith(b"\x01a")
