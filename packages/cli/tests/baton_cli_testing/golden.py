"""Golden output: the exact text a command prints, kept in ``tests/golden/<name>.txt``.

Set ``BATON_UPDATE_GOLDEN=1`` to rewrite the files after a deliberate change of wording, then read the diff.
"""

from __future__ import annotations

import os
from pathlib import Path

GOLDEN = Path(__file__).resolve().parents[1] / "golden"


def check(name: str, text: str) -> None:
    path = GOLDEN / f"{name}.txt"
    if os.environ.get("BATON_UPDATE_GOLDEN"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    expected = path.read_text(encoding="utf-8") if path.exists() else "<no golden file: run with BATON_UPDATE_GOLDEN=1>"
    assert text == expected, f"{name}: the output differs from tests/golden/{name}.txt"
