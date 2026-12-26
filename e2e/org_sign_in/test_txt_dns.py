"""The scenarios' DNS server answers TXT questions the way a resolver reads them (RFC 1035, section 4)."""

from __future__ import annotations

import socket
import struct

from e2e.org_sign_in.txt_dns import TxtServer, txt_server

NAME = "_baton-challenge.acme.example"
RECORD = "baton-domain-verification=4fK9qL2mX7pR1vT8wY3zA6bC0dE5gH9jN2sU4xV7kM1"


def query(name: str, *, qtype: int = 16, identifier: int = 0x5A17) -> bytes:
    labels = b"".join(bytes([len(part)]) + part.encode("ascii") for part in name.split("."))
    return struct.pack(">HHHHHH", identifier, 0x0100, 1, 0, 0, 0) + labels + b"\x00" + struct.pack(">HH", qtype, 1)


def ask(server: TxtServer, packet: bytes) -> bytes:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        client.settimeout(2)
        client.sendto(packet, (server.host, server.port))
        return client.recvfrom(512)[0]


def txt_values(response: bytes, asked: bytes) -> tuple[int, int, list[str]]:
    """The id, the response code and the TXT values of an answer, read field by field."""
    identifier, flags, _, answers, _, _ = struct.unpack(">HHHHHH", response[:12])
    offset = len(asked)  # the question section is echoed as asked
    values: list[str] = []
    for _ in range(answers):
        assert response[offset : offset + 2] == b"\xc0\x0c"  # a pointer to the question's name
        rtype, _, _, length = struct.unpack(">HHIH", response[offset + 2 : offset + 12])
        assert rtype == 16
        data = response[offset + 12 : offset + 12 + length]
        text = b""
        position = 0
        while position < len(data):
            size = data[position]
            text += data[position + 1 : position + 1 + size]
            position += 1 + size
        values.append(text.decode("utf-8"))
        offset += 12 + length
    return identifier, flags & 0x000F, values


def test_a_published_record_is_answered_and_a_removed_one_is_gone() -> None:
    with txt_server() as server:
        server.publish(NAME, RECORD)
        published = txt_values(ask(server, query(NAME.upper())), query(NAME))
        server.remove(NAME)
        removed = txt_values(ask(server, query(NAME)), query(NAME))

    assert published == (0x5A17, 0, [RECORD])  # names are case-insensitive
    assert removed == (0x5A17, 3, [])  # NXDOMAIN


def test_a_name_holds_each_of_its_records_and_other_types_get_none() -> None:
    with txt_server() as server:
        server.publish(NAME, RECORD)
        server.publish(NAME, "v=spf1 -all")
        both = txt_values(ask(server, query(NAME)), query(NAME))
        address = txt_values(ask(server, query(NAME, qtype=1)), query(NAME, qtype=1))

    assert both[2] == [RECORD, "v=spf1 -all"]
    assert address == (0x5A17, 0, [])


def test_a_value_longer_than_one_character_string_is_split_and_read_whole() -> None:
    long_value = "x" * 300
    with txt_server() as server:
        server.publish(NAME, long_value)
        answered = txt_values(ask(server, query(NAME)), query(NAME))
    assert answered[2] == [long_value]
