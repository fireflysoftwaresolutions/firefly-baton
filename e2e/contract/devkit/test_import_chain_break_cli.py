"""``baton import devkit`` run as a person runs it, on a machine's month whose audit chain was edited (R32.14, R14.4):
the import goes on up to the break and no further, the report names the break, and the command exits 3.

The month is built with the fixture repository's own writer of devkit's chain (``make_handoff.py``): 130 records on
19 November, the 120th edited after it was sealed, then 5 more on 20 November that link on from the 130th."""

from __future__ import annotations

import json
import re
import runpy
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from e2e.contract.devkit.support import every
from e2e.harness.paths import REPO_ROOT
from e2e.harness.world import Seat

MAKE_HANDOFF = REPO_ROOT / "packages/devkit-import/tests/fixtures/make_handoff.py"
MACHINE = "ana@m-k3l4m5n6"
EDITED_DAY = f"audit/{MACHINE}/2026-11/2026-11-19.jsonl"
LATER_DAY = f"audit/{MACHINE}/2026-11/2026-11-20.jsonl"
PREFIX = "01CHN"


def record_id(number: int) -> str:
    return f"{PREFIX}{number:021d}"


def chain_writer(made: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., tuple[list[bytes], str]]:
    """make_handoff.py's ``chain``: the script writes its whole repository to ``made`` as it runs."""
    monkeypatch.setattr(sys, "argv", [str(MAKE_HANDOFF), str(made)])
    return runpy.run_path(str(MAKE_HANDOFF))["chain"]


def handoff_with_an_edited_line_120(root: Path, chain: Callable[..., tuple[list[bytes], str]]) -> Path:
    day = [
        {"id": record_id(n), "time": f"2026-11-19T{8 + n // 60:02d}:{n % 60:02d}:00.000Z", "action": "task.edit"}
        for n in range(1, 131)
    ]
    lines, last = chain(MACHINE, day)
    edited = json.loads(lines[119])
    edited["action"] = "task.delete"
    lines[119] = (json.dumps(edited, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    next_day = [
        {"id": record_id(n), "time": f"2026-11-20T09:{n - 130:02d}:00.000Z", "action": "task.done"}
        for n in range(131, 136)
    ]
    later, _ = chain(MACHINE, next_day, start=last)
    (root / EDITED_DAY).parent.mkdir(parents=True)
    (root / EDITED_DAY).write_bytes(b"".join(lines))
    (root / LATER_DAY).write_bytes(b"".join(later))
    (root / "README.md").write_text("# Handoff\n\nAna's devkit handoff repository.\n", encoding="utf-8")
    return root


@pytest.mark.criteria("AC-361")
def test_an_import_whose_line_120_was_edited_takes_the_119_before_it_names_the_break_and_exits_3(
    ana: Seat, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-361: An import with a broken audit chain says so and exits 3."""
    root = handoff_with_an_edited_line_120(tmp_path / ".handoff", chain_writer(tmp_path / "made", monkeypatch))

    ran = ana.device.machine.baton("import", "devkit", str(root), "--map", f"{MACHINE}=me", "--yes")

    assert ran.returncode == 3, ran.stderr_text
    assert "audit chain breaks 1" in ran.stderr_text
    assert f"audit chain broken in {EDITED_DAY} at line 120\n" in ran.stdout_text
    found = re.match(r"Imported (imp_\w+) in 1 batches\.", ran.stdout_text)
    assert found, ran.stdout_text
    api = ana.acme.members["ana"].api
    report = api.call("getImport", path={"importId": found[1]}).expect(200).json()["report"]
    assert report["chain_breaks"] == [{"file": EDITED_DAY, "first_bad_line": 120, "kind": "edited"}]
    entries = every(api, "listJournalEntries", type="imported.audit_record")
    taken = sorted(e["payload"]["original_id"] for e in entries if e["payload"]["original_id"].startswith(PREFIX))
    assert taken == [record_id(n) for n in range(1, 120)]
