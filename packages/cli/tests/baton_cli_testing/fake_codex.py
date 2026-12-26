"""A ``codex`` executable for the doctor tests: it answers ``codex app-server``'s ``initialize`` and ``hooks/list``.

``hooks/list`` lists every entry of ``$CODEX_HOME/hooks.json`` with the trust state written in ``trust.txt`` beside
the executable (``trusted``, ``untrusted`` or ``modified``), the way Codex 0.177.4 answers. No test starts the real
Codex of the machine it runs on.
"""

from __future__ import annotations

import sys
from pathlib import Path

SCRIPT = r"""
import json, os, sys
from pathlib import Path

here = Path(__file__).resolve().parent
status = (here / "trust.txt").read_text(encoding="utf-8").strip()
for line in sys.stdin:
    message = json.loads(line)
    if message.get("id") == 1:
        print(json.dumps({"id": 1, "result": {"codexHome": os.environ.get("CODEX_HOME")}}), flush=True)
    elif message.get("id") == 2:
        try:
            table = json.loads((Path(os.environ["CODEX_HOME"]) / "hooks.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            table = {}
        hooks = [
            {"command": entry["command"], "trustStatus": status, "source": "user"}
            for groups in table.get("hooks", {}).values()
            for group in groups
            for entry in group.get("hooks", [])
        ]
        print(json.dumps({"method": "remoteControl/status/changed", "params": {}}), flush=True)
        folder = {"cwd": message["params"]["cwds"][0], "hooks": hooks}
        print(json.dumps({"id": 2, "result": {"data": [folder]}}), flush=True)
"""


def install(folder: Path, trust: str) -> Path:
    """Write the fake ``codex`` into ``folder`` answering ``trust`` for every hook; return the folder."""
    folder.mkdir(parents=True, exist_ok=True)
    program = folder / "codex"
    program.write_text(f"#!{sys.executable}\n{SCRIPT}", encoding="utf-8")
    program.chmod(0o755)
    (folder / "trust.txt").write_text(trust, encoding="utf-8")
    return folder
