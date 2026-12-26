"""The journal holds no content (R9.7), through the whole served application on PostgreSQL 17: an agent's edit of a
file that holds a marker, and its test run whose command line holds another, sent the way the hooks and the agent
send them, leave neither marker in the journal, its exports or any table of the database, while the edit's entry
holds its metadata."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest

from baton_protocol.hooks.event import Client, HookEvent, Repo
from baton_protocol.hooks.parse import Ignored, ParseContext, parse_payload
from baton_protocol.ids import decode, encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_compromised_session_token import admin_console
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")

FIXTURES = Path(__file__).resolve().parents[3] / "cli" / "tests" / "fixtures" / "hosts" / "claude-code-2.1.353"
CONTENT = "ZQX-CONTENT-7"
COMMAND = "ZQX-CMD-9"
BEFORE = f"def test_marker():\n    assert '{CONTENT}'\n"
AFTER = f"def test_marker():\n    assert '{CONTENT}' != ''\n"

# Every text, JSON, array or bytea column of every table outside the catalogs whose value holds the marker, as text or
# as the hex of its bytes (the statement each column gets is built by the server, with %I and %L).
COLUMNS_HOLDING = """
SELECT c.table_schema || '.' || c.table_name || '.' || c.column_name AS found
FROM information_schema.columns c
JOIN information_schema.tables t ON t.table_schema = c.table_schema AND t.table_name = c.table_name
WHERE t.table_type = 'BASE TABLE'
  AND c.table_schema NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
  AND c.data_type IN ('text', 'character varying', 'character', 'json', 'jsonb', 'bytea', 'ARRAY')
  AND query_to_xml(
        format(
          'SELECT 1 AS hit FROM %I.%I WHERE %I::text LIKE %L OR %I::text LIKE %L LIMIT 1',
          c.table_schema, c.table_name,
          c.column_name, '%' || $1 || '%',
          c.column_name, '%' || encode(convert_to($1, 'UTF8'), 'hex') || '%'
        ),
        false, true, ''
      )::text LIKE '%<hit>%'
"""


def hook_event(name: str, root: Path, sequence: int, **changes: Any) -> HookEvent | Ignored:
    """The canonical event the CLI's parser makes of a recorded Claude Code payload, rebound to ``root``."""
    payload: dict[str, Any] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    payload.update(cwd=str(root), **changes)
    context = ParseContext(
        root=str(root),
        repo=Repo("github.com/acme/repo", "main", None),
        client=Client(seq=sequence, idempotency_key=uuid.uuid4().hex),
    )
    parsed = parse_payload(payload, {"CLAUDECODE": "1"}, context, declared="claude-code")  # Claude Code ran the hook
    assert isinstance(parsed, HookEvent | Ignored), parsed
    return parsed


def blob_hash(text: str) -> str:
    """What ``git hash-object`` answers for a file holding ``text``, as the CLI hashes an edited file."""
    data = text.encode()
    return hashlib.sha1(b"blob %d\x00" % len(data) + data, usedforsecurity=False).hexdigest()


async def call(served: Running, method: str, path: str, headers: dict[str, str], body: Any = None) -> httpx.Response:
    async with httpx.AsyncClient(base_url=served.url) as client:
        return await client.request(method, path, json=body, headers={**headers, "Idempotency-Key": uuid.uuid4().hex})


async def test_an_edit_and_a_test_run_leave_no_content_and_no_command_line_anywhere(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
    tmp_path: Path,
) -> None:
    """AC-47: src/a.py holds the marker ZQX-CONTENT-7; Ana's agent runs ``pytest -k ZQX-CMD-9`` and edits the file.
    Neither marker is found in the journal, its exports, or any column of the database (journal and free-text tables
    included), and the edit's entry holds the path, the content hash, the tool name and the outcome."""
    device = {"Authorization": f"Bearer {await issue(organization)}"}
    start = {
        "host_kind": "claude-code",
        "host_session_id": "00000000-0000-4000-8000-000000000001",
        "project": encode("prj", organization.project_id),
        "repo": {"remote": f"github.com/{organization.slug}/repo", "branch": "main"},
    }
    started = await call(application, "POST", "/v1/sessions", device, start)
    assert started.status_code == 201, started.text
    session = started.json()["session"]["id"]
    agent = {"Authorization": f"Bearer {started.json()['session_token']['token']}"}
    target = tmp_path / "src" / "a.py"
    shell = {"command": f"pytest -k {COMMAND}", "description": "Run the marker test"}
    edit = {"file_path": str(target), "old_string": BEFORE, "new_string": AFTER, "replace_all": False}
    response = {"filePath": str(target), "oldString": BEFORE, "newString": AFTER, "originalFile": BEFORE}

    ran = [
        hook_event("PreToolUse.Bash.json", tmp_path, 1, tool_input=shell),
        hook_event("PostToolUse.Bash.json", tmp_path, 2, tool_input=shell),
    ]
    intent = hook_event("PreToolUse.Edit.json", tmp_path, 3, tool_input=edit)
    done = hook_event("PostToolUse.Edit.json", tmp_path, 4, tool_input=edit, tool_response=response)
    assert all(isinstance(event, Ignored) for event in ran), "a shell command sends nothing"
    assert isinstance(intent, HookEvent)
    assert isinstance(done, HookEvent)
    assert done.done is not None
    hashed = replace(done, done=replace(done.done, content_hashes={"src/a.py": blob_hash(AFTER)}))  # as the CLI hashes
    for event in (intent, hashed):
        sent = await call(application, "POST", f"/v1/sessions/{session}/events", agent, event.to_json())
        assert sent.status_code == 200, sent.text
    result = await call(
        application,
        "POST",
        "/v1/results",
        agent,
        {
            "kind": "commit",
            "details": {"repository": encode("src", organization.source_id), "sha": "a" * 40, "branch": "main"},
            "session": session,
        },
    )
    assert result.status_code in (200, 201), result.text
    check = {"kind": "tests", "command": f"pytest -k {COMMAND}", "outcome": "passed", "session": session}
    checked = await call(application, "POST", f"/v1/results/{result.json()['id']}/checks", agent, check)
    assert checked.status_code in (200, 201), checked.text

    async with baton.transaction("baton_app", organization.id) as connection:
        chains = [row["chain_id"] for row in await connection.fetch(
            "SELECT DISTINCT chain_id FROM journal_entries WHERE org_id = $1", organization.id
        )]  # fmt: skip
        (recorded,) = await connection.fetch(
            "SELECT payload FROM journal_entries WHERE org_id = $1 AND type = 'tool.recorded' AND session_id = $2",
            organization.id,
            decode(session, "ses"),
        )
    admin = await admin_console(application, baton, organization, "Omar")
    exported = ""
    for chain in chains:
        answer = await call(application, "GET", f"/v1/journal/export?chain={encode('chn', chain)}", admin)
        assert answer.status_code == 200, answer.text
        exported += answer.text
    listed = await call(application, "GET", "/v1/journal/entries?limit=500", admin)
    assert listed.status_code == 200, listed.text
    async with baton.connect() as superuser:
        found = {marker: await superuser.fetch(COLUMNS_HOLDING, marker) for marker in (CONTENT, COMMAND)}

    assert {marker: [row["found"] for row in rows] for marker, rows in found.items()} == {CONTENT: [], COMMAND: []}
    assert [marker for marker in (CONTENT, COMMAND) if marker in exported or marker in listed.text] == []
    assert "tool.recorded" in exported, "the export holds the edit"
    assert "tool.recorded" in listed.text, "the list holds the edit"
    edited = json.loads(recorded["payload"])
    assert (edited["tool"], edited["paths"], edited["content_hashes"], edited["outcome"]) == (
        "Edit",
        ["src/a.py"],
        [blob_hash(AFTER)],
        "ok",
    )
    async with baton.connect() as superuser:  # the search finds what baton does keep: the check's program name
        assert await superuser.fetch(COLUMNS_HOLDING, "pytest <2> <9>") != []
