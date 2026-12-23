"""The server's check of devkit's audit chain trusts none of the importer's claims (D339): it recomputes every hash,
checks a link only when it ties the record to one the import sent before
it (D349), accepts an ``unchecked`` link only when its own sealed lines show why, and counts a record re-sent behind
its chain's head as applied only when the organization holds it (D350). The records are the importer's, made from
audit files written for each case."""

from __future__ import annotations

import base64
import copy
import json
from pathlib import Path
from typing import Any

import pytest

from baton_import import audit
from baton_protocol.problems import ProblemType
from baton_server.integration.devkit import chain
from baton_server.shared.kernel.errors import Conflict
from packages.server.tests.unit.devkit.fakes import MACHINE, audit_records, chain_lines, fixture_records, line, v2

MONTH = f"audit/{MACHINE}/2026-11.jsonl"
DAY_20 = f"audit/{MACHINE}/2026-11/2026-11-20.jsonl"
HELD_21 = f"audit/{MACHINE}/2026-11/2026-11-21.held.json"
DAY_22 = f"audit/{MACHINE}/2026-11/2026-11-22.jsonl"
STAND_IN = {"v": 1, "id": "V1" + "A" * 24, "cleaned": True}
V1_LINE = b'{"ts":1794000001,"action":"guard.edit","user":"ana"}\n'


def check(records: list[dict[str, Any]], heads: dict[str, list[Any]] | None = None, **kw: Any) -> list[chain.Verified]:
    heads = {} if heads is None else heads
    return [chain.verify(r["source_id"], r["payload"], heads, source_file=r["source_file"], **kw) for r in records]


def flags(found: list[chain.Verified]) -> list[tuple[bool, bool]]:
    return [(v.hash_checked, v.link_checked) for v in found]


def refused(record: dict[str, Any], heads: dict[str, list[Any]] | None = None, **kw: Any) -> Conflict:
    with pytest.raises(Conflict) as caught:
        check([record], heads, **kw)
    assert caught.value.slug is ProblemType.IMPORT_CHAIN_BROKEN
    return caught.value


def test_only_links_to_a_record_the_import_sent_count_as_checked() -> None:
    audit_only = [r for r in fixture_records() if r["kind"] == "audit_record"]
    found = check(audit_only)
    by_chain = {}
    for record, verified in zip(audit_only, found, strict=True):
        by_chain.setdefault(record["payload"]["chain"], []).append((verified.hash_checked, verified.link_checked))
    # Ana's fifth record follows a held day, whose head baton never receives.
    assert by_chain == {
        "ana@m-a1b2c3d4/2026-11": [(True, True), (True, True), (True, True), (True, True), (True, False)],
        "ben@m-e5f6g7h8/2026-11": [(True, True)],
    }


def test_a_record_with_no_record_before_it_in_the_import_keeps_its_link_unchecked(tmp_path: Path) -> None:
    third = audit_records(tmp_path, {MONTH: chain_lines(3)})[2]
    assert flags(check([third])) == [(True, False)]


def test_a_forged_record_linked_as_unchecked_without_its_reason_is_refused(tmp_path: Path) -> None:
    first, second = audit_records(tmp_path, {MONTH: chain_lines(2)})
    forged_record = v2(9, "a forged link")
    forged = copy.deepcopy(second)
    forged["source_id"] = f"audit:{forged_record['hash']}"
    forged["payload"]["record"] = forged_record
    for link in (
        {"kind": "unchecked", "note": "trust me"},
        {"kind": "unchecked", "tail_b64": base64.b64encode(V1_LINE).decode()},
    ):
        forged["payload"]["link"] = link
        heads: dict[str, list[Any]] = {}
        check([first], heads)
        assert "show why" in refused(forged, heads).detail


def test_an_unchecked_link_whose_tail_holds_a_cleaned_stand_in_is_kept_unverified(tmp_path: Path) -> None:
    first = v2(1, "")
    # devkit sealed the machine's v1 line, and published a stand-in for it: the link cannot be computed.
    second = v2(2, audit.seal(first["hash"], V1_LINE))
    records = audit_records(tmp_path, {MONTH: [line(first), line(STAND_IN), line(second)]})
    assert records[1]["payload"]["link"]["kind"] == "unchecked"
    assert base64.b64decode(records[1]["payload"]["link"]["tail_b64"]) == line(STAND_IN)
    assert flags(check(records)) == [(True, True), (True, False)]


def test_an_unchecked_link_whose_tail_hides_an_audit_record_is_refused(tmp_path: Path) -> None:
    first = v2(1, "")
    second = v2(2, "the machine's seal")
    records = audit_records(tmp_path, {MONTH: [line(first), line(STAND_IN), line(second)]})
    hidden = line(STAND_IN) + line(v2(7, first["hash"]))
    records[1]["payload"]["link"]["tail_b64"] = base64.b64encode(hidden).decode()
    heads: dict[str, list[Any]] = {}
    check(records[:1], heads)
    assert "hold an audit record" in refused(records[1], heads).detail


def held_day(tmp_path: Path) -> list[dict[str, Any]]:
    """Day 20, a held day 21 that ended with lines outside the chain, and day 22 opening with a v1 line."""
    day_20 = chain_lines(2)
    head = json.loads(day_20[-1])["hash"]
    held = {"bytes": 10, "sha256": "0" * 64, "head": head, "link": "the held day's link", "tail_bytes": 5}
    after = v2(3, "the machine's seal")
    return audit_records(
        tmp_path,
        {DAY_20: day_20, HELD_21: [json.dumps(held).encode()], DAY_22: [V1_LINE, line(after)]},
    )


def test_an_unchecked_link_after_a_held_day_is_kept_unverified_only_in_a_day_file(tmp_path: Path) -> None:
    records = held_day(tmp_path)
    link = records[2]["payload"]["link"]
    assert (link["kind"], link["after_held"], base64.b64decode(link["tail_b64"])) == ("unchecked", True, V1_LINE)
    assert flags(check(records)) == [(True, True), (True, True), (True, False)]
    moved = copy.deepcopy(records[2])
    moved["source_file"] = MONTH
    heads: dict[str, list[Any]] = {}
    check(records[:2], heads)
    assert "do not show why" in refused(moved, heads).detail


def test_a_held_link_is_never_read_as_checked(tmp_path: Path) -> None:
    first, second = audit_records(tmp_path, {MONTH: chain_lines(2)})
    forged_record = v2(9, "any prev")
    forged = copy.deepcopy(second)
    forged["source_id"] = f"audit:{forged_record['hash']}"
    forged["payload"]["record"] = forged_record
    forged["payload"]["link"] = {"kind": "held", "held": "any prev"}
    assert flags(check([first, forged])) == [(True, True), (True, False)]


def test_a_record_behind_the_head_counts_only_when_the_organization_applied_it(tmp_path: Path) -> None:
    records = audit_records(tmp_path, {MONTH: chain_lines(4)})
    heads: dict[str, list[Any]] = {}
    check(records, heads)
    head = copy.deepcopy(heads)
    again = check([records[1], records[3]], heads, applied={records[1]["source_id"], records[3]["source_id"]})
    assert [v.behind for v in again] == [True, True]
    assert heads == head
    assert "out of order" in refused(records[1], heads).detail
    other = v2(2, json.loads(chain_lines(1)[0])["hash"], action="item.delete")
    swapped = copy.deepcopy(records[1])
    swapped["source_id"] = f"audit:{other['hash']}"
    swapped["payload"]["record"] = other
    assert refused(swapped, heads, applied={records[1]["source_id"]}).extensions["position"] == 2
