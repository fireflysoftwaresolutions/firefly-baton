"""Canonical JSON and journal hashing (contracts/events.md, "Hash chain" and "Checkpoints")."""

import datetime as dt
import hashlib
import struct
import unicodedata

import pytest
from hypothesis import given
from hypothesis import strategies as st

from baton_protocol.canonical import (
    MAX_DEPTH,
    ZERO_HASH,
    CanonicalValueError,
    canonical_json,
    checkpoint_digest,
    entry_hash,
    format_time,
    jcs,
    jcs_loads,
    parse_time,
)


def test_keys_are_sorted_and_separators_are_compact() -> None:
    assert canonical_json({"b": 1, "a": [True, None, "x"]}) == b'{"a":[true,null,"x"],"b":1}'


def test_non_ascii_text_is_written_as_utf8() -> None:
    assert canonical_json({"name": "café"}) == '{"name":"café"}'.encode()


def test_the_chain_hash_follows_the_contract_formula() -> None:
    canonical = canonical_json({"v": 1, "seq": 1})
    expected = hashlib.sha256(b"baton-journal-v1\n" + canonical + b"\n" + b"0" * 64).hexdigest()
    assert entry_hash(canonical, ZERO_HASH) == expected
    second = canonical_json({"v": 1, "seq": 2})
    assert (
        entry_hash(second, expected)
        == hashlib.sha256(b"baton-journal-v1\n" + second + b"\n" + expected.encode()).hexdigest()
    )


def test_the_checkpoint_digest_has_its_own_domain_prefix() -> None:
    body = {"v": 1, "last_seq": 52000}
    assert checkpoint_digest(body) == hashlib.sha256(b"baton-checkpoint-v1\n" + canonical_json(body)).hexdigest()


@pytest.mark.parametrize(
    "value",
    [
        {"x": 1.5},
        {"x": 2**53},
        {"x": -(2**53)},
        {"Key": 1},
        {"ké": 1},
        {"x": unicodedata.normalize("NFD", "café")},
        {"x": {1: "a"}},
        {"x": (1, 2)},
        {"x": dt.datetime(2026, 12, 21, tzinfo=dt.UTC)},
    ],
)
def test_values_outside_the_restricted_domain_are_refused(value: object) -> None:
    with pytest.raises(CanonicalValueError):
        canonical_json(value)


def test_the_largest_safe_integers_are_accepted() -> None:
    assert canonical_json({"x": [2**53 - 1, -(2**53) + 1]}) == b'{"x":[9007199254740991,-9007199254740991]}'


def test_times_have_six_fractional_digits_and_z() -> None:
    moment = dt.datetime(2026, 12, 21, 10, 2, 3, 123456, tzinfo=dt.UTC)
    assert format_time(moment) == "2026-12-21T10:02:03.123456Z"
    assert format_time(moment.replace(microsecond=0)) == "2026-12-21T10:02:03.000000Z"
    offset = dt.datetime(2026, 12, 21, 11, 2, 3, tzinfo=dt.timezone(dt.timedelta(hours=1)))
    assert format_time(offset) == "2026-12-21T10:02:03.000000Z"
    assert parse_time("2026-12-21T10:02:03.123456Z") == moment


def test_a_naive_time_is_refused() -> None:
    with pytest.raises(CanonicalValueError):
        format_time(dt.datetime(2026, 12, 21))  # noqa: DTZ001


json_values = st.recursive(
    st.none()
    | st.booleans()
    | st.integers(min_value=-(2**53) + 1, max_value=2**53 - 1)
    | st.text().map(lambda text: unicodedata.normalize("NFC", text)),
    lambda children: (
        st.lists(children, max_size=4)
        | st.dictionaries(st.from_regex(r"[a-z_]{1,8}", fullmatch=True), children, max_size=4)
    ),
    max_leaves=12,
)


@given(json_values)
def test_the_canonical_form_equals_the_python_formula_of_the_contract(value: object) -> None:
    import json

    try:
        produced = canonical_json(value)
    except CanonicalValueError:
        # Only strings whose NFC form holds lone surrogates are refused here; they cannot be encoded.
        return
    expected = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    assert produced == expected


def test_one_body_with_keys_b_a_and_1_0_hashes_as_a_b_and_1() -> None:
    """AC-509 (R50.4): Hashed JSON is canonical: {"b": 2, "a": 1.0} and {"a": 1, "b": 2} have one RFC 8785 form and
    one SHA-256."""
    first, second = jcs(jcs_loads('{"b": 2, "a": 1.0}')), jcs(jcs_loads(b'{"a":1,"b":2}'))

    assert (first, second) == (b'{"a":1,"b":2}', b'{"a":1,"b":2}')
    assert hashlib.sha256(first).hexdigest() == hashlib.sha256(second).hexdigest()


@pytest.mark.parametrize(
    ("bits", "written"),
    [  # RFC 8785 Appendix B: the IEEE 754 double, then how ECMAScript writes it
        ("0000000000000000", "0"),
        ("8000000000000000", "0"),
        ("0000000000000001", "5e-324"),
        ("8000000000000001", "-5e-324"),
        ("7fefffffffffffff", "1.7976931348623157e+308"),
        ("ffefffffffffffff", "-1.7976931348623157e+308"),
        ("4340000000000000", "9007199254740992"),
        ("c340000000000000", "-9007199254740992"),
        ("4430000000000000", "295147905179352830000"),
        ("44b52d02c7e14af5", "9.999999999999997e+22"),
        ("44b52d02c7e14af6", "1e+23"),
        ("44b52d02c7e14af7", "1.0000000000000001e+23"),
        ("444b1ae4d6e2ef4e", "999999999999999700000"),
        ("444b1ae4d6e2ef4f", "999999999999999900000"),
        ("444b1ae4d6e2ef50", "1e+21"),
        ("3eb0c6f7a0b5ed8c", "9.999999999999997e-7"),
        ("3eb0c6f7a0b5ed8d", "0.000001"),
        ("41b3de4355555553", "333333333.3333332"),
        ("41b3de4355555554", "333333333.33333325"),
        ("41b3de4355555555", "333333333.3333333"),
        ("41b3de4355555556", "333333333.3333334"),
        ("41b3de4355555557", "333333333.33333343"),
        ("becbf647612f3696", "-0.0000033333333333333333"),
        ("43143ff3c1cb0959", "1424953923781206.2"),
    ],
)
def test_numbers_are_written_as_ecmascript_writes_the_double(bits: str, written: str) -> None:
    (number,) = struct.unpack(">d", bytes.fromhex(bits))

    assert jcs([number]) == f"[{written}]".encode()


def test_members_sort_by_their_utf_16_code_units_not_their_code_points() -> None:
    # U+1F600 is the surrogate pair D83D DE00, so it comes before U+E000 although its code point is larger
    assert jcs({"\ue000": 1, "\U0001f600": 2, "a": 3}) == '{"a":3,"\U0001f600":2,"\ue000":1}'.encode()


def nested(depth: int) -> str:
    return "[" * depth + "]" * depth


@pytest.mark.parametrize(
    "text",
    [
        '{"a": {"b": 1, "b": 2}}',
        '{"a": 1e400}',
        '{"a": NaN}',
        '{"a": -Infinity}',
        '{"a": 9007199254740992}',
        '{"a": "\\ud800"}',
        nested(MAX_DEPTH + 1),
        nested(100_000),
        "not json",
        b"\xff{}",
    ],
    ids=[
        "nested-duplicate",
        "1e400",
        "nan",
        "infinity",
        "2-to-53",
        "lone-surrogate",
        "65-deep",
        "100000-deep",
        "not-json",
        "not-utf-8",
    ],
)
def test_a_body_without_a_full_rfc_8785_form_is_refused_as_a_canonical_value_error(text: str | bytes) -> None:
    with pytest.raises(CanonicalValueError):
        jcs(jcs_loads(text))


def test_values_jcs_cannot_write_are_refused() -> None:
    deep: list[object] = []
    for _ in range(100_000):
        deep = [deep]
    for value in (float("nan"), float("inf"), 2**53, -(2**53), "\ud800", {1: "a"}, {"a"}, deep):
        with pytest.raises(CanonicalValueError):
            jcs(value)


def test_64_containers_deep_is_written() -> None:
    assert jcs(jcs_loads(nested(MAX_DEPTH))) == nested(MAX_DEPTH).encode()


@given(json_values)
def test_on_the_restricted_domain_jcs_writes_the_canonical_form(value: object) -> None:
    try:
        expected = canonical_json(value)
    except CanonicalValueError:
        return  # a lone surrogate, which neither form writes
    assert jcs(value) == expected
