"""What the hook keeps as ``agent_report`` evidence for ``baton watch`` (ADR 0039 decision 3, D76).

An edit is evidence once the tool made it: PostToolUse. A PreToolUse is only the agent's intent, which the person may
deny; kept as evidence, it would name the agent for the person's own save of the file within the next 10 seconds.
That PostToolUse keeps the file is tested with the watcher that reads it, in tests/watch/test_evidence.py.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, cast

import pytest

from baton_cli.hook.cache import SessionCache
from baton_cli.hook.entry import run
from baton_cli.watch import folders
from baton_cli.watch.folders import WatchedFolder

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hosts" / "claude-code-2.1.353"
AT = 1_800_000_000.0


@pytest.fixture
def share(sandbox: dict[str, str], tmp_path: Path) -> Path:
    root = tmp_path / "Marketing share"
    (root / "drafts").mkdir(parents=True)
    folders.save(
        Path(sandbox["BATON_DATA_DIR"]),
        WatchedFolder(
            "src_01jfb0q4z6x8n2m4k6h8g0f2d4",
            os.path.realpath(root),
            "prj_01jfb0q4z6x8n2m4k6h8g0f2d4",
            "Marketing share",
            "https://baton.acme.example",
            "org_1",
            False,
        ),
    )
    return Path(os.path.realpath(root))


def _hook(sandbox: dict[str, str], event: str, fixture: str, file: Path) -> list[Any]:
    """Run the Claude Code hook for ``event`` on a Write of ``file``; what the session cache keeps as reported."""
    payload: dict[str, Any] = json.loads((FIXTURES / fixture).read_bytes())
    payload["cwd"] = str(file.parent)
    payload["tool_input"]["file_path"] = str(file)
    run(["claude-code", event], json.dumps(payload).encode(), {**sandbox, "CLAUDECODE": "1"}, now=lambda: AT,
        spawn=lambda command: None)  # fmt: skip
    reported = SessionCache.open(Path(sandbox["BATON_DATA_DIR"]), "claude-code", payload["session_id"]).data.get(
        "reported"
    )
    return list(cast(list[Any], reported)) if isinstance(reported, list) else []


def test_an_edit_the_tool_has_not_made_yet_is_no_evidence(sandbox: dict[str, str], share: Path) -> None:
    draft = share / "drafts" / "de.md"

    assert _hook(sandbox, "pre-tool", "PreToolUse.Write.json", draft) == []
