"""TypeID-style ids and devkit human ids (ADR 0020)."""

import uuid

import pytest
from hypothesis import given
from hypothesis import strategies as st

from baton_protocol.ids import InvalidTypeIdError, decode, encode, is_human_id, is_typeid, prefix_of


def test_the_typeid_specification_example() -> None:
    # The TypeID specification's own vector: 0188bac7-4afa-78aa-bc3b-bd1eef28d881 is 01h2xcejqtf2nbrexx3vqjhp41.
    value = uuid.UUID("0188bac7-4afa-78aa-bc3b-bd1eef28d881")
    assert encode("prj", value) == "prj_01h2xcejqtf2nbrexx3vqjhp41"
    assert decode("prj_01h2xcejqtf2nbrexx3vqjhp41", "prj") == value


def test_the_extremes_encode_with_a_leading_seven_at_most() -> None:
    assert encode("ses", uuid.UUID(int=0)) == "ses_" + "0" * 26
    assert encode("ses", uuid.UUID(int=2**128 - 1)) == "ses_7" + "z" * 25


@given(st.uuids())
def test_every_uuid_round_trips(value: uuid.UUID) -> None:
    text = encode("clm", value)
    assert is_typeid(text, "clm")
    assert decode(text, "clm") == value


def test_a_wrong_prefix_is_refused() -> None:
    text = encode("ses", uuid.UUID(int=42))
    assert not is_typeid(text, "clm")
    with pytest.raises(InvalidTypeIdError):
        decode(text, "clm")


@pytest.mark.parametrize(
    "text",
    [
        "ses_8" + "0" * 25,
        "ses_" + "0" * 25,
        "ses_" + "0" * 25 + "u",
        "SES_" + "0" * 26,
        "ses_" + "O" * 26,
        "ses-" + "0" * 26,
    ],
)
def test_malformed_typeids_are_refused(text: str) -> None:
    assert not is_typeid(text, "ses")
    with pytest.raises(InvalidTypeIdError):
        decode(text, "ses")


def test_an_unknown_prefix_cannot_be_encoded() -> None:
    with pytest.raises(InvalidTypeIdError):
        encode("zzz", uuid.UUID(int=1))


def test_prefix_of_names_known_prefixes_only() -> None:
    assert prefix_of(encode("act", uuid.UUID(int=7))) == "act"
    assert prefix_of("zzz_" + "0" * 26) is None
    assert prefix_of("not an id") is None


@pytest.mark.parametrize(
    ("text", "kinds", "expected"),
    [
        ("T-ihu5cyodam7", "TFBS", True),
        ("T-ihu5cyodam75", "TFBS", True),
        ("B-ihu5cyodam75x", "TFBS", True),
        ("T-ihu5cyoda", "TFBS", False),
        ("T-ihu5cyodam75xy", "TFBS", False),
        ("P-ii8hy6i0cnzb", "TFBS", False),
        ("P-ii8hy6i0cnz", "P", True),
        ("P-ii8hy6i0cnzb", "P", True),
        ("P-ii8hy6i0cnzbq", "P", True),
        ("L-gckzepqn7kw", "L", True),
        ("T-IHU5CYODAM75", "TFBS", False),
        ("X-ihu5cyodam75", "TFBS", False),
        ("DOC-ihu5cyodam7", ("DOC", "RS"), True),
        ("T-ihu5cyodam7", ("DOC", "RS"), False),
    ],
)
def test_human_ids(text: str, kinds: str | tuple[str, ...], expected: bool) -> None:
    assert is_human_id(text, kinds) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("T-ihu5cyodam7", True),
        ("RS-ihu5cyodam75", True),
        ("DOC-ihu5cyodam75x", True),
        ("DAT-ihu5cyodam7", True),
        ("ABCD-ihu5cyodam7", False),
        ("P-ii8hy6i0cnzb", False),
        ("L-gckzepqn7kw", False),
        ("doc-ihu5cyodam7", False),
        ("RS-ihu5cyoda", False),
    ],
)
def test_any_work_item_type_prefix_is_an_item_id_but_a_plans_or_a_lessons(text: str, expected: bool) -> None:
    assert is_human_id(text) is expected
