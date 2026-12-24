"""devkit's audit chain, verified as devkit verifies it (R32.6).

The fixture's chains were checked with devkit 26.12.0's own ``audit._verify_team``: Ana's month verifies across its
one-file copy, two day files and a held day; Ben's breaks at line 2, an edited record. The hashes below are pinned
from that run, so a change to the canonical form or to the seal fails here.
"""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

from baton_import import audit

ANA_CHAIN = "ana@m-a1b2c3d4/2026-11"
PINNED = [
    "15da5f36ef84f76219dfc6264b9f117decdfd3e3b39dccd10d8cca2c9c2c4183",
    "90bea296df2da0369513b2f00069b9e3d4ff27482fd106a93e8c993cff8fca32",
    "d7768d486b5f46639c9e6f491cc1574a5afcc74ff714a7f14f3d51c496b3dd00",
    "383aefa8082fc9c7e271e43af3ccb87cdfc25f458f075aaeb935c1b24e6c1b7e",
    "97f63cdd42f6ae6434e5df87e0f59afc4cc9a97655357e1f16b3319fd5f6a805",
]


def units(root: Path) -> dict[str, audit.Unit]:
    return {unit.chain: unit for unit in audit.units(root)}


def test_a_month_is_one_chain_across_its_copy_its_days_and_a_held_day(handoff: Path) -> None:
    unit = units(handoff)[ANA_CHAIN]
    assert unit.first_break is None
    assert [r.record["hash"] for r in unit.records] == PINNED
    assert [(r.position, r.file.rsplit("/", 1)[-1], r.line) for r in unit.records] == [
        (1, "2026-11.jsonl", 1),
        (2, "2026-11.jsonl", 3),
        (3, "2026-11-20.jsonl", 1),
        (4, "2026-11-20.jsonl", 2),
        (5, "2026-11-22.jsonl", 1),
    ]


def test_a_line_outside_the_chain_is_sealed_into_the_next_link(handoff: Path) -> None:
    second = units(handoff)[ANA_CHAIN].records[1]
    v1_line = b'{"ts":1794000001,"action":"guard.edit","user":"ana"}\n'
    assert second.link.kind == "seal"
    assert second.link.tail == v1_line
    assert second.record["prev"] == hashlib.sha256(PINNED[0].encode() + v1_line).hexdigest()


def test_the_day_after_a_held_day_links_to_the_head_the_held_record_names(handoff: Path) -> None:
    after_held = units(handoff)[ANA_CHAIN].records[4]
    held = json.loads((handoff / "audit/ana@m-a1b2c3d4/2026-11/2026-11-21.held.json").read_text())
    assert after_held.link.kind == "seal"
    assert after_held.link.after == held["head"]
    assert after_held.record["prev"] == held["head"]


def test_an_edited_record_breaks_the_chain_and_nothing_after_it_is_imported(handoff: Path) -> None:
    """AC-118: The devkit audit chain is checked on import."""
    unit = units(handoff)["ben@m-e5f6g7h8/2026-11"]
    assert unit.first_break == audit.ChainBreak(
        "audit/ben@m-e5f6g7h8/2026-11.jsonl", 2, "edited", "the record does not match its hash"
    )
    assert [r.record["id"] for r in unit.records] == ["01AUD0000000000000000000B1"]


def test_a_removed_record_breaks_the_link_of_the_one_after_it(handoff: Path) -> None:
    path = handoff / "audit/ana@m-a1b2c3d4/2026-11/2026-11-20.jsonl"
    path.write_bytes(path.read_bytes().split(b"\n", 1)[1])
    unit = units(handoff)[ANA_CHAIN]
    assert unit.first_break == audit.ChainBreak(
        "audit/ana@m-a1b2c3d4/2026-11/2026-11-20.jsonl", 1, "unlinked", "the record does not link to the one before it"
    )
    assert len(unit.records) == 2


def test_a_record_cleaned_before_it_was_published_is_kept_without_its_hash_check(handoff: Path) -> None:
    path = handoff / "audit/ana@m-a1b2c3d4/2026-11/2026-11-20.jsonl"
    first, second = path.read_bytes().splitlines()
    cleaned = json.loads(first)
    cleaned["detail"], cleaned["cleaned"] = "", True
    path.write_bytes(json.dumps(cleaned, separators=(",", ":")).encode() + b"\n" + second + b"\n")
    unit = units(handoff)[ANA_CHAIN]
    assert unit.first_break is None
    assert len(unit.records) == 5


def test_a_record_split_across_two_day_files_is_read_whole(handoff: Path) -> None:
    folder = handoff / "audit/ana@m-a1b2c3d4/2026-11"
    data = (folder / "2026-11-20.jsonl").read_bytes()
    cut = data.index(b"\n") + 20
    (folder / "2026-11-20.jsonl").write_bytes(data[:cut])
    (folder / "2026-11-20b.jsonl").write_bytes(b"")
    (folder / "2026-11-20.jsonl").rename(folder / "2026-11-19.jsonl")
    (folder / "2026-11-20b.jsonl").rename(folder / "2026-11-20.jsonl")
    (folder / "2026-11-20.jsonl").write_bytes(data[cut:])
    unit = units(handoff)[ANA_CHAIN]
    assert unit.first_break is None
    assert [r.record["hash"] for r in unit.records] == PINNED


def test_canonical_form_keeps_text_as_utf8_and_sorts_keys() -> None:
    record = {"v": 2, "b": "café ✓", "a": 1, "hash": "ignored"}
    assert audit.canonical(record) == '{"a":1,"b":"café ✓","v":2}'.encode()


def test_an_unchecked_link_carries_the_lines_that_show_why(handoff: Path) -> None:
    path = handoff / "audit/ana@m-a1b2c3d4/2026-11.jsonl"
    first, _v1_line, second = path.read_bytes().splitlines(keepends=True)
    stand_in = b'{"v":1,"id":"V1' + b"C" * 24 + b'","cleaned":true}\n'
    path.write_bytes(first + stand_in + second)
    link = units(handoff)[ANA_CHAIN].records[1].link
    assert link.wire() == {
        "kind": "unchecked",
        "note": "a line sealed before it was cleaned before it was published",
        "tail_b64": base64.b64encode(stand_in).decode(),
    }
