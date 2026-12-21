"""Every TypeID prefix the REST contract's id patterns use is a protocol prefix, so an id of each kind encodes and
decodes; a prefix added to contracts/openapi.yaml fails here until ``PREFIXES`` has it."""

import re
import uuid
from pathlib import Path

from baton_protocol.ids import PREFIXES, decode, encode

CONTRACT = Path(__file__).resolve().parents[4] / "contracts" / "openapi.yaml"
_ID_PATTERN = re.compile(r"\^([a-z]{2,8})_\[0-9a-hjkmnp-tv-z\]\{26\}")


def contract_prefixes() -> set[str]:
    return set(_ID_PATTERN.findall(CONTRACT.read_text(encoding="utf-8")))


def test_every_prefix_of_the_contract_is_a_protocol_prefix() -> None:
    found = contract_prefixes()
    assert {"prj", "res", "cpe", "dal"} <= found
    assert sorted(found - PREFIXES) == []


def test_an_id_of_every_contract_prefix_encodes_and_decodes() -> None:
    value = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
    for prefix in sorted(contract_prefixes()):
        assert decode(encode(prefix, value), prefix) == value
