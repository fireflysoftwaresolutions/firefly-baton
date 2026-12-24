"""Canonical JSON and journal hashing (contracts/events.md, "Hash chain" and "Checkpoints")."""

import datetime as dt
import hashlib
import unicodedata

import pytest
from hypothesis import given
from hypothesis import strategies as st

from baton_protocol.canonical import (
    ZERO_HASH,
    CanonicalValueError,
    canonical_json,
    checkpoint_digest,
    entry_hash,
    format_time,
    parse_time,
)


def test_keys_are_sorted_and_separators_are_compact() -> None:
    """AC-509 (in part: 1.0 and 1 differ): Hashed JSON is canonical."""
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
