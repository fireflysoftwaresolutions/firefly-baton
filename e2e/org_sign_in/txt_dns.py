"""A DNS server on loopback that answers TXT questions from a table the scenario sets (RFC 1035, UDP only).

baton verifies a domain by looking up the TXT record ``_baton-challenge.<domain>`` (ADR 0049 decision 14). The test
profile points baton's resolver at this server (``baton.identity.dns.nameservers``), so a scenario publishes or removes
an organization's record the way its admin would in the organization's DNS. A name without records answers NXDOMAIN;
any other question type answers no records.
"""

from __future__ import annotations

import socket
import struct
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

TYPE_TXT = 16
CLASS_IN = 1
RCODE_NAME_ERROR = 3
RCODE_FORMAT_ERROR = 1
TTL_SECONDS = 0  # never cached: a removed record is gone at the next lookup


@dataclass(frozen=True)
class Question:
    identifier: int
    name: str
    qtype: int
    qclass: int
    raw: bytes  # the question section as asked, echoed in the answer


def parse_query(packet: bytes) -> Question:
    """The first question of a query; ``ValueError`` when the packet is not one."""
    if len(packet) < 12:
        raise ValueError("shorter than a DNS header")
    identifier, flags, questions = struct.unpack(">HHH", packet[:6])
    if flags & 0x8000 or questions < 1:
        raise ValueError("not a query with a question")
    labels: list[str] = []
    offset = 12
    while True:
        if offset >= len(packet):
            raise ValueError("the name runs past the packet")
        length = packet[offset]
        offset += 1
        if length == 0:
            break
        if length & 0xC0:
            raise ValueError("a compressed name in a question")
        labels.append(packet[offset : offset + length].decode("ascii").lower())
        offset += length
    if offset + 4 > len(packet):
        raise ValueError("no type and class after the name")
    qtype, qclass = struct.unpack(">HH", packet[offset : offset + 4])
    return Question(identifier, ".".join(labels), qtype, qclass, packet[12 : offset + 4])


def _character_strings(value: str) -> bytes:
    data = value.encode("utf-8")
    return b"".join(bytes([len(data[i : i + 255])]) + data[i : i + 255] for i in range(0, max(len(data), 1), 255))


def answer(question: Question, records: list[str] | None) -> bytes:
    """The response to ``question``: its TXT ``records``, or NXDOMAIN when the name has none."""
    rcode = RCODE_NAME_ERROR if records is None else 0
    found = records if records is not None and question.qtype == TYPE_TXT and question.qclass == CLASS_IN else []
    flags = 0x8000 | 0x0400 | (0x0100) | rcode  # response, authoritative, recursion desired echoed
    header = struct.pack(">HHHHHH", question.identifier, flags, 1, len(found), 0, 0)
    body = b""
    for value in found:
        data = _character_strings(value)
        body += b"\xc0\x0c" + struct.pack(">HHIH", TYPE_TXT, CLASS_IN, TTL_SECONDS, len(data)) + data
    return header + question.raw + body


@dataclass
class TxtServer:
    """The running server and its table: name (lowercase, no trailing dot) to its TXT values."""

    host: str
    port: int
    records: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def address(self) -> str:
        return f"{self.host}:{self.port}"

    def publish(self, name: str, value: str) -> None:
        with self._lock:
            self.records.setdefault(name.lower().rstrip("."), []).append(value)

    def remove(self, name: str) -> None:
        with self._lock:
            self.records.pop(name.lower().rstrip("."), None)

    def clear(self) -> None:
        with self._lock:
            self.records.clear()

    def lookup(self, name: str) -> list[str] | None:
        with self._lock:
            found = self.records.get(name)
            return list(found) if found is not None else None


@contextmanager
def txt_server(host: str = "127.0.0.1") -> Iterator[TxtServer]:
    """A TXT server on ``host`` at a free UDP port, stopped when the block ends."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((host, 0))
    sock.settimeout(0.2)
    server = TxtServer(host, sock.getsockname()[1])
    stopping = threading.Event()

    def serve() -> None:
        while not stopping.is_set():
            try:
                packet, sender = sock.recvfrom(512)
            except TimeoutError:
                continue
            except OSError:
                return
            try:
                question = parse_query(packet)
            except ValueError:
                if len(packet) >= 2:
                    sock.sendto(packet[:2] + struct.pack(">HHHHH", 0x8000 | RCODE_FORMAT_ERROR, 0, 0, 0, 0), sender)
                continue
            sock.sendto(answer(question, server.lookup(question.name)), sender)

    thread = threading.Thread(target=serve, name="e2e-dns", daemon=True)
    thread.start()
    try:
        yield server
    finally:
        stopping.set()
        thread.join(timeout=2)
        sock.close()
