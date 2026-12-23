"""The kept form of verified domains, their TXT challenge, and the DNS answers baton reads (ADR 0049 decision 14,
R61.5): IDNA A-labels after NFC, about 256 random bits, and only answers to the question asked."""

from __future__ import annotations

import struct

import pytest

from baton_server.identity.adapters.dns.names import (
    challenge_found,
    challenge_name,
    challenge_value,
    domain_form,
    new_challenge,
)
from baton_server.identity.adapters.dns.txt import Answer, encode_name, parse, query, system_nameservers
from baton_server.identity.adapters.dns.txt import _MalformedError as Malformed
from baton_server.identity.domain.joining import email_domain
from baton_server.shared.kernel.errors import ValidationFailed

NAME = "_baton-challenge.acme.example"


@pytest.mark.parametrize(
    ("typed", "form"),
    [
        ("Acme.Example", "acme.example"),
        (" acme.example. ", "acme.example"),
        ("Straße.de", "xn--strae-oqa.de"),
        ("\uff21\uff23\uff2d\uff25.example", "acme.example"),
        ("bücher.example", "xn--bcher-kva.example"),
    ],
)
def test_a_domain_is_kept_as_a_lowercase_a_label(typed: str, form: str) -> None:
    assert domain_form(typed) == form


@pytest.mark.parametrize(
    "typed",
    [
        "localhost",
        "",
        "acme..example",
        "-acme.example",
        "ana@acme.example",
        "https://acme.example",
        "10.0.0.1",
        "a" * 64 + ".example",
        "acme.example:443",
    ],
)
def test_what_is_not_a_domain_name_is_refused(typed: str) -> None:
    with pytest.raises(ValidationFailed):
        domain_form(typed)


@pytest.mark.parametrize("email", ["ana@acme.example", "ana@ACME.example", "ana@straße.de", "ana@bücher.example"])
def test_an_email_domain_and_a_typed_domain_agree_on_lowercase_input(email: str) -> None:
    assert email_domain(email) == domain_form(email.split("@")[1])


def test_a_compatibility_form_never_joins_as_the_plain_domain() -> None:
    assert email_domain("ana@\uff21\uff23\uff2d\uff25.example") != domain_form("acme.example")


def test_the_challenge_holds_about_256_random_bits_and_is_matched_exactly() -> None:
    challenges = {new_challenge() for _ in range(50)}
    assert len(challenges) == 50
    challenge = challenges.pop()
    assert len(challenge) == 43
    assert challenge.isalnum()
    assert challenge.isascii()
    assert challenge_name("acme.example") == NAME
    assert challenge_found(("v=spf1 -all", f" baton-domain-verification={challenge} "), challenge)
    assert not challenge_found((f"baton-domain-verification={challenge}x",), challenge)
    assert not challenge_found((f"baton-domain-verification={challenge[:-1]}",), challenge)
    with pytest.raises(ValueError, match="43 base62"):
        challenge_value("short")


# -- DNS messages ----------------------------------------------------------------------------------------------------


def name(text: str) -> bytes:
    return encode_name(text)


def response(
    query_id: int,
    *,
    question: str = NAME,
    qtype: int = 16,
    rcode: int = 0,
    truncated: bool = False,
    answers: list[bytes] | None = None,
) -> bytes:
    flags = 0x8180 | rcode | (0x0200 if truncated else 0)
    items = answers or []
    header = struct.pack("!HHHHHH", query_id, flags, 1, len(items), 0, 0)
    return header + name(question) + struct.pack("!HH", qtype, 1) + b"".join(items)


def txt(*strings: bytes, owner: bytes = b"\xc0\x0c", rtype: int = 16) -> bytes:
    rdata = b"".join(bytes([len(item)]) + item for item in strings)
    return owner + struct.pack("!HHIH", rtype, 1, 300, len(rdata)) + rdata


def test_a_query_asks_for_txt_in_with_recursion() -> None:
    message = query(NAME, 0x1234)
    assert message[:4] == b"\x12\x34\x01\x00"
    assert message.endswith(name(NAME) + b"\x00\x10\x00\x01")


def test_the_txt_strings_of_one_record_are_joined_and_compressed_owners_are_read() -> None:
    answer = parse(
        response(7, answers=[txt(b"baton-domain-", b"verification=abc"), txt(b"v=spf1 -all")]), query_id=7, name=NAME
    )
    assert answer == Answer(nxdomain=False, truncated=False, records=("baton-domain-verification=abc", "v=spf1 -all"))


def test_records_of_another_owner_are_left_out_but_a_cname_from_the_question_is_followed() -> None:
    other = txt(b"for-someone-else", owner=name("evil.example"))
    target = name("verify.acme-dns.example")
    cname = b"\xc0\x0c" + struct.pack("!HHIH", 5, 1, 300, len(target)) + target
    record = txt(b"baton-domain-verification=xyz", owner=target)
    answer = parse(response(9, answers=[other, cname, record]), query_id=9, name=NAME)
    assert answer.records == ("baton-domain-verification=xyz",)


@pytest.mark.parametrize(
    "message",
    [
        response(8),
        response(7, question="_baton-challenge.evil.example"),
        response(7, qtype=1),
        response(7, rcode=2),
        b"\x00\x07",
        response(7, answers=[b"\xc0\xff" + b"\x00" * 10]),
        response(7, answers=[b"\xc0\x30\xc0\x2e"]),
    ],
)
def test_an_answer_to_another_query_or_a_broken_one_is_not_read(message: bytes) -> None:
    with pytest.raises(Malformed):
        parse(message, query_id=7, name=NAME)


def test_nxdomain_means_no_record_and_a_truncated_answer_says_so() -> None:
    assert parse(response(7, rcode=3), query_id=7, name=NAME).nxdomain
    assert parse(response(7, truncated=True), query_id=7, name=NAME).truncated


def test_a_record_that_is_not_ascii_is_left_out() -> None:
    assert parse(response(7, answers=[txt("ñ".encode())]), query_id=7, name=NAME).records == ()


def test_the_system_nameservers_come_from_resolv_conf(tmp_path: object) -> None:
    from pathlib import Path

    path = Path(str(tmp_path)) / "resolv.conf"
    path.write_text("# comment\nnameserver 10.0.0.2\nsearch corp\nnameserver fe80::1%en0\n", encoding="utf-8")
    assert system_nameservers(path) == (("10.0.0.2", 53), ("fe80::1", 53))
    assert system_nameservers(Path(str(tmp_path)) / "missing") == ()
