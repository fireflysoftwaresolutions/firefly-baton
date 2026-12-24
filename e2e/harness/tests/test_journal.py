"""The independent journal verifier finds exactly the breaks contracts/events.md defines, at the right entry."""

from __future__ import annotations

import copy
import datetime as dt
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from e2e.harness.journal import GENESIS, ScenarioStart, canonical, entry_hash, verify

# Worked out with `printf 'baton-journal-v1\n<canonical>\n<64 zeros>' | shasum -a 256`, not with this module.
KNOWN_ENTRY = {
    "id": "0193e2b0-0c11-7a00-9b1e-0f0e0d0c0b0a",
    "payload": {"path": "src/a.py", "outcome": "ok"},
    "seq": 1,
    "type": "tool.recorded",
}
KNOWN_HASH = "e46f057467fb859199268a0db6a0265b38dc5ac57ad47e1ff31dc69bdbab60ca"

payloads = st.dictionaries(
    st.text(alphabet="abcdefghijklmnopqrstuvwxyz_", min_size=1, max_size=8),
    st.one_of(st.integers(min_value=-(2**53) + 1, max_value=2**53 - 1), st.text(max_size=12), st.booleans()),
    max_size=4,
)


def export(entry_payloads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A well-formed export of a chain whose entries carry these payloads."""
    lines: list[dict[str, Any]] = [{"format": "baton-journal-export", "v": 1, "from_seq": 1}]
    previous = GENESIS
    for seq, payload in enumerate(entry_payloads, start=1):
        entry = {"seq": seq, "type": "tool.recorded", "payload": payload}
        digest = entry_hash(entry, previous)
        lines.append({"entry": entry, "prev_hash": previous.hex(), "hash": digest.hex()})
        previous = digest
    return lines


def test_hashes_an_entry_as_the_contract_defines() -> None:
    assert entry_hash(KNOWN_ENTRY, GENESIS).hex() == KNOWN_HASH


def test_canonical_form_sorts_keys_and_keeps_non_ascii_text() -> None:
    assert canonical({"b": 1, "a": "Ana María"}) == '{"a":"Ana María","b":1}'.encode()


@given(st.lists(payloads, min_size=1, max_size=25))
def test_an_untouched_chain_verifies(chain: list[dict[str, Any]]) -> None:
    verdict = verify(export(chain))
    assert (verdict.verified, verdict.entries, verdict.failure) == (True, len(chain), None)


@given(st.lists(payloads, min_size=1, max_size=25), st.data())
def test_a_changed_payload_breaks_the_chain_at_that_entry(chain: list[dict[str, Any]], data: st.DataObject) -> None:
    lines = export(chain)
    index = data.draw(st.integers(min_value=1, max_value=len(chain)))
    tampered = copy.deepcopy(lines)
    tampered[index]["entry"]["payload"]["tampered"] = True
    verdict = verify(tampered)
    assert (verdict.verified, verdict.failure, verdict.at_seq) == (False, "altered", index)


@given(st.lists(payloads, min_size=3, max_size=25), st.data())
def test_a_removed_entry_is_reported_missing_where_it_was(chain: list[dict[str, Any]], data: st.DataObject) -> None:
    lines = export(chain)
    index = data.draw(st.integers(min_value=1, max_value=len(chain) - 1))
    verdict = verify(lines[:index] + lines[index + 1 :])
    assert (verdict.verified, verdict.failure, verdict.at_seq) == (False, "missing", index)


@given(st.lists(payloads, min_size=2, max_size=25), st.data())
def test_a_rehashed_entry_breaks_the_link_of_the_next(chain: list[dict[str, Any]], data: st.DataObject) -> None:
    """An editor who also recomputes the edited entry's hash is caught at the following entry's link."""
    lines = export(chain)
    index = data.draw(st.integers(min_value=1, max_value=len(chain) - 1))
    tampered = copy.deepcopy(lines)
    tampered[index]["entry"]["payload"]["tampered"] = True
    tampered[index]["hash"] = entry_hash(tampered[index]["entry"], bytes.fromhex(tampered[index]["prev_hash"])).hex()
    verdict = verify(tampered)
    assert (verdict.failure, verdict.at_seq) == ("altered", index + 1)


@given(st.lists(payloads, min_size=2, max_size=25), st.data())
def test_a_link_that_names_another_previous_hash_is_altered(chain: list[dict[str, Any]], data: st.DataObject) -> None:
    """An export whose entries are intact but whose stored link was changed still fails at that entry."""
    lines = export(chain)
    index = data.draw(st.integers(min_value=2, max_value=len(chain)))
    tampered = copy.deepcopy(lines)
    tampered[index]["prev_hash"] = "f" * 64
    verdict = verify(tampered)
    assert (verdict.failure, verdict.at_seq) == ("altered", index)


# -- a scenario keeps only its own entries of the shared world's journal ------------------------------------------

START = ScenarioStart(since=dt.datetime(2026, 12, 22, 9, 0, 0, tzinfo=dt.UTC), earlier=frozenset({"jre_before"}))


def recorded(identifier: str, at: str) -> dict[str, Any]:
    return {"id": identifier, "type": "claim.granted", "recorded_at": at}


def test_a_scenario_keeps_the_entries_recorded_from_its_start_in_order() -> None:
    """``from`` is inclusive: an entry recorded at the start's very instant belongs to the scenario."""
    entries = [recorded("jre_a", "2026-12-22T09:00:00Z"), recorded("jre_b", "2026-12-22T09:00:03Z")]

    assert START.own(entries) == entries


def test_an_entry_of_the_second_the_scenario_started_in_but_before_it_is_dropped() -> None:
    entries = [recorded("jre_before", "2026-12-22T09:00:00.2Z"), recorded("jre_mine", "2026-12-22T09:00:00.7Z")]

    assert [entry["id"] for entry in START.own(entries)] == ["jre_mine"]


def test_an_entry_from_before_the_start_fails_the_read_instead_of_joining_it() -> None:
    """The server answered an entry older than ``from``: the scenario would read another scenario's entry."""
    entries = [recorded("jre_old", "2026-12-22T08:59:59.999Z"), recorded("jre_mine", "2026-12-22T09:00:01Z")]

    with pytest.raises(AssertionError, match="jre_old"):
        START.own(entries)


def test_the_start_is_given_to_the_server_as_the_from_filter() -> None:
    assert START.query() == {"from": "2026-12-22T09:00:00Z"}
