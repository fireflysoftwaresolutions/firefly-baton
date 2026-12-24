"""The erasure sweep's rewrite of an erased person's ``user@machine`` in an import's map and report (``replaced``):
the identity becomes the pseudonym wherever it stands whole, as a whole value or key, as an audit file's folder, as
a chain name's machine and as a word of a problem line, and never inside a longer identity or host name."""

from __future__ import annotations

import pytest

from baton_server.privacy.adapters.persistence.sweep import devices_renamed, replaced

ANA = "ana@m-a1b2c3d4"
GONE = "former member 1"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (ANA, GONE),
        (f"audit/{ANA}/2026-11.jsonl", f"audit/{GONE}/2026-11.jsonl"),
        (f"{ANA}/2026-11", f"{GONE}/2026-11"),
        (
            f"1 audit record of the chain {ANA}/2026-11 names an actor other than its machine {ANA}; it is imported",
            f"1 audit record of the chain {GONE}/2026-11 names an actor other than its machine {GONE}; it is imported",
        ),
        (f"its machine {ANA}.", f"its machine {GONE}."),
    ],
    ids=["a whole value", "an audit file's folder", "a chain name", "a problem line", "a sentence's last word"],
)
def test_an_identity_is_replaced_wherever_it_stands_whole(before: str, after: str) -> None:
    assert replaced({"problems": [before]}, {ANA}, GONE) == {"problems": [after]}


@pytest.mark.parametrize(
    "other",
    [f"{ANA}x", f"x{ANA}", f"{ANA}.local", f"audit/b{ANA}/2026-11.jsonl", "ana@m-a1b2c3d"],
    ids=["a longer machine", "a longer user", "a longer host name", "another user's folder", "a shorter machine"],
)
def test_an_identity_inside_a_longer_name_stays(other: str) -> None:
    assert replaced([other], {ANA}, GONE) == [other]


def test_keys_are_rewritten_as_values_are() -> None:
    state = {f"{ANA}/2026-11": {"head": "abc"}, "seeded": [f"{ANA}/2026-11"], ANA: {"member": "mbr_1"}}

    assert replaced(state, {ANA}, GONE) == {
        f"{GONE}/2026-11": {"head": "abc"},
        "seeded": [f"{GONE}/2026-11"],
        GONE: {"member": "mbr_1"},
    }


LONG = "Ana Ruiz's MacBook Pro of the Lisbon field research team, bought in 2025 for the EU fee benchmarks"


@pytest.mark.parametrize(
    ("mapped", "device"),
    [("Ana Ruiz's   MacBook\tPro", "Ana Ruiz's MacBook Pro"), (LONG, LONG[:80])],
    ids=["spaces collapsed", "cut to 80 characters"],
)
def test_a_device_name_finds_her_device_as_the_import_named_it(mapped: str, device: str) -> None:
    """The import named her device with the map's device name cleaned up; the map's entry names its pseudonym."""
    identity_map = {ANA: {"member": "mbr_1", "device_name": mapped}}

    assert devices_renamed(identity_map, {ANA}, {device: "former device 2"}) == {
        ANA: {"member": "mbr_1", "device_name": "former device 2"}
    }
