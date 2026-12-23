"""A small DNS client for TXT records, on the standard library (ADR 0049 decision 14; RFC 1035, RFC 7766).

``verifyDomain`` and its daily job ask the resolvers of ``baton.identity.dns.nameservers`` (empty: the
``nameserver`` lines of ``/etc/resolv.conf``) for the TXT records of ``_baton-challenge.<domain>``:

- one query per resolver over UDP, recursion desired, a random 16-bit id; an answer counts only when it comes from
  that resolver's address and port, carries the same id, is a response to a standard query and echoes the question
  (name, type TXT, class IN), so a spoofed or stray datagram is ignored until the 2-second wait ends;
- a truncated answer (TC) is asked again over TCP, with the same checks, at most 64 KiB;
- the answer's records are read with compression pointers bounded (no loops), following at most 8 CNAMEs from the
  question; TXT strings of one record are joined, and a record that is not ASCII is left out;
- NXDOMAIN and an answer with no TXT both mean no record; any other failure tries the next resolver, and when none
  answers the lookup raises ``DnsUnavailable``.
"""

from __future__ import annotations

import asyncio
import secrets
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pyfly.container import component

from baton_server.configuration import BatonProperties
from baton_server.identity.application.outbound import TxtLookup

TXT = 16
CNAME = 5
IN = 1
UDP_LIMIT = 512
TCP_LIMIT = 64 * 1024
WAIT_SECONDS = 2.0
MAX_JUMPS = 32
MAX_CNAMES = 8
RESOLV_CONF = Path("/etc/resolv.conf")


class DnsUnavailable(Exception):  # noqa: N818 - no resolver answered
    pass


class _MalformedError(Exception):
    pass


def encode_name(name: str) -> bytes:
    labels = name.rstrip(".").split(".")
    if not name or len(name) > 253 or any(not 1 <= len(label) <= 63 for label in labels) or not name.isascii():
        raise ValueError("a DNS name of ASCII labels of 1 to 63 characters")
    return b"".join(bytes([len(label)]) + label.encode("ascii") for label in labels) + b"\x00"


def query(name: str, query_id: int) -> bytes:
    """A standard query, recursion desired, one question: ``name`` TXT IN."""
    return struct.pack("!HHHHHH", query_id, 0x0100, 1, 0, 0, 0) + encode_name(name) + struct.pack("!HH", TXT, IN)


def _read_name(message: bytes, offset: int) -> tuple[str, int]:
    """A possibly compressed name at ``offset``; answers the name and the offset after it in the record."""
    labels: list[str] = []
    jumps = 0
    end: int | None = None
    position = offset
    while True:
        if position >= len(message):
            raise _MalformedError
        length = message[position]
        if length & 0xC0 == 0xC0:
            if position + 1 >= len(message) or jumps >= MAX_JUMPS:
                raise _MalformedError
            pointer = ((length & 0x3F) << 8) | message[position + 1]
            if end is None:
                end = position + 2
            if pointer >= position:
                raise _MalformedError  # a pointer only goes back, so it cannot loop
            position = pointer
            jumps += 1
            continue
        if length & 0xC0:
            raise _MalformedError
        position += 1
        if length == 0:
            break
        label = message[position : position + length]
        if len(label) != length:
            raise _MalformedError
        labels.append(label.decode("ascii", errors="replace").lower())
        position += length
    return ".".join(labels), end if end is not None else position


@dataclass(frozen=True, slots=True)
class Answer:
    nxdomain: bool
    truncated: bool
    records: tuple[str, ...]


def parse(message: bytes, *, query_id: int, name: str) -> Answer:
    """The TXT records of ``name`` in a response to query ``query_id``; raises ``_MalformedError`` for anything else."""
    if len(message) < 12:
        raise _MalformedError
    answer_id, flags, questions, answers, _authority, _additional = struct.unpack("!HHHHHH", message[:12])
    if answer_id != query_id or not flags & 0x8000 or (flags >> 11) & 0xF != 0 or questions != 1:
        raise _MalformedError
    truncated = bool(flags & 0x0200)
    rcode = flags & 0xF
    asked, offset = _read_name(message, 12)
    if offset + 4 > len(message):
        raise _MalformedError
    qtype, qclass = struct.unpack("!HH", message[offset : offset + 4])
    wanted = name.rstrip(".").lower()
    if asked != wanted or qtype != TXT or qclass != IN:
        raise _MalformedError
    offset += 4
    if rcode == 3:
        return Answer(nxdomain=True, truncated=truncated, records=())
    if rcode != 0:
        raise _MalformedError
    if truncated:
        return Answer(nxdomain=False, truncated=True, records=())
    owners = {wanted}
    found: list[tuple[str, int, bytes]] = []
    for _ in range(answers):
        owner, offset = _read_name(message, offset)
        if offset + 10 > len(message):
            raise _MalformedError
        rtype, rclass, _ttl, length = struct.unpack("!HHIH", message[offset : offset + 10])
        offset += 10
        rdata_start = offset
        rdata = message[offset : offset + length]
        if len(rdata) != length:
            raise _MalformedError
        offset += length
        if rclass != IN:
            continue
        if rtype == CNAME:
            target, _ = _read_name(message, rdata_start)
            found.append((owner, CNAME, target.encode("ascii", errors="replace")))
        elif rtype == TXT:
            found.append((owner, TXT, rdata))
    for _ in range(MAX_CNAMES):
        added = {data.decode("ascii") for owner, kind, data in found if kind == CNAME and owner in owners} - owners
        if not added:
            break
        owners |= added
    records: list[str] = []
    for owner, kind, data in found:
        if kind == TXT and owner in owners:
            text = _txt(data)
            if text is not None:
                records.append(text)
    return Answer(nxdomain=False, truncated=False, records=tuple(records))


def _txt(rdata: bytes) -> str | None:
    parts: list[bytes] = []
    position = 0
    while position < len(rdata):
        length = rdata[position]
        chunk = rdata[position + 1 : position + 1 + length]
        if len(chunk) != length:
            return None
        parts.append(chunk)
        position += 1 + length
    joined = b"".join(parts)
    return joined.decode("ascii") if joined.isascii() else None


class _Datagram(asyncio.DatagramProtocol):
    def __init__(self, server: tuple[str, int], query_id: int, name: str) -> None:
        self.server = server
        self.query_id = query_id
        self.name = name
        self.answer: asyncio.Future[Answer] = asyncio.get_running_loop().create_future()

    def datagram_received(self, data: bytes, addr: tuple[str | int, ...]) -> None:
        if (str(addr[0]), int(addr[1])) != self.server or self.answer.done():
            return
        try:
            self.answer.set_result(parse(data, query_id=self.query_id, name=self.name))
        except _MalformedError:
            return  # not the answer (spoofed, stray or broken): keep waiting

    def error_received(self, exc: Exception) -> None:
        if not self.answer.done():
            self.answer.set_exception(exc)


def system_nameservers(path: Path = RESOLV_CONF) -> tuple[tuple[str, int], ...]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ()
    servers: list[tuple[str, int]] = []
    for line in lines:
        fields = line.split()
        if len(fields) >= 2 and fields[0] == "nameserver":
            servers.append((fields[1].split("%", 1)[0], 53))
    return tuple(servers)


class TxtResolver:
    def __init__(self, nameservers: Sequence[tuple[str, int]], *, wait_seconds: float = WAIT_SECONDS) -> None:
        self._servers = tuple(nameservers)
        self._wait = wait_seconds

    async def _udp(self, server: tuple[str, int], name: str, query_id: int) -> Answer:
        loop = asyncio.get_running_loop()
        transport, protocol = await loop.create_datagram_endpoint(
            lambda: _Datagram(server, query_id, name), remote_addr=server
        )
        try:
            transport.sendto(query(name, query_id))
            async with asyncio.timeout(self._wait):
                return await protocol.answer
        finally:
            transport.close()

    async def _tcp(self, server: tuple[str, int], name: str, query_id: int) -> Answer:
        async with asyncio.timeout(self._wait):
            reader, writer = await asyncio.open_connection(*server)
            try:
                message = query(name, query_id)
                writer.write(struct.pack("!H", len(message)) + message)
                await writer.drain()
                (length,) = struct.unpack("!H", await reader.readexactly(2))
                if length > TCP_LIMIT:
                    raise _MalformedError
                return parse(await reader.readexactly(length), query_id=query_id, name=name)
            finally:
                writer.close()

    async def txt(self, name: str) -> tuple[str, ...]:
        """The TXT records of ``name``: empty when it has none or does not exist."""
        encode_name(name)
        servers = self._servers or system_nameservers()
        for server in servers:
            query_id = secrets.randbelow(0x10000)
            try:
                answer = await self._udp(server, name, query_id)
                if answer.truncated:
                    answer = await self._tcp(server, name, secrets.randbelow(0x10000))
            except (OSError, TimeoutError, _MalformedError, asyncio.IncompleteReadError):
                continue
            return answer.records
        raise DnsUnavailable("No DNS resolver answered.")


@component
class ConfiguredTxtResolver(TxtResolver):
    def __init__(self, properties: BatonProperties) -> None:
        super().__init__(properties.identity.dns.nameservers)


@component
class ConfiguredTxtLookup(TxtLookup):
    """``verifyDomain``'s and the daily job's lookups: None when no resolver answered."""

    def __init__(self, resolver: ConfiguredTxtResolver) -> None:
        self._resolver = resolver

    async def txt(self, name: str) -> tuple[str, ...] | None:
        try:
            return await self._resolver.txt(name)
        except DnsUnavailable:
            return None
