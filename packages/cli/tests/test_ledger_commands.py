"""The ledger from the CLI: journal verification on the server and offline, the export, state verification,
findings, the citation check and schema validation (UC-14, R9.4, R44, R48, R50.8)."""

from __future__ import annotations

import errno
import io
import json
import os
import stat
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from baton_cli_testing.cli import PROJECT, Baton, git_folder, signed_in

from baton_protocol.canonical import canonical_json, checkpoint_digest, entry_hash

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

CHAIN = "chn_01jfb0q4z6x8n2m4k6h8g0f2d4"
FINDING = "res_01jfb0q4z6x8n2m4k6h8g0f2d4"


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    api.answer("resolveProject", {"project": {"id": PROJECT, "key": "acme/market-study"}, "coordinated": True})
    return signed_in(sandbox, api.origin, git_folder(tmp_path / "market-study"))


def ledger() -> Any:
    """``baton_cli.ledger``, imported when a test runs, so a CLI without it fails the test, not its collection."""
    import baton_cli.ledger

    return baton_cli.ledger


def export_lines(entries: int = 3) -> list[str]:
    """A journal export built with the hash rules of contracts/events.md."""
    lines = [
        json.dumps(
            {"format": "baton-journal-export", "v": 1, "org": "org_1", "chain": CHAIN, "from_seq": 1, "to_seq": entries}
        )
    ]
    previous = "0" * 64
    for seq in range(1, entries + 1):
        content = {"seq": seq, "type": "item.changed", "subject": f"DOC-4d2kq8m1x0a{seq}"}
        digest = entry_hash(canonical_json(content), previous)
        lines.append(json.dumps({"entry": content, "prev_hash": previous, "hash": digest}))
        previous = digest
    body = {"v": 1, "chain": CHAIN, "first_seq": 1, "last_seq": entries, "last_hash": previous, "prev_checkpoint": None}
    lines.append(json.dumps({"checkpoint": body, "digest": checkpoint_digest(body)}))
    return lines


def test_an_export_built_by_the_hash_rules_verifies_offline() -> None:
    result = ledger().verify_export(io.StringIO("\n".join(export_lines()) + "\n"))

    assert result["verified"] is True
    assert (result["entries"], result["checkpoints_checked"]) == (3, 1)


@pytest.mark.parametrize(
    ("change", "failure"),
    [
        (lambda lines: lines[:2] + lines[3:], "reordered"),
        (
            lambda lines: [lines[0], lines[1], lines[2].replace("DOC-4d2kq8m1x0a2", "DOC-4d2kq8m1x0zz"), *lines[3:]],
            "altered",
        ),
        (lambda lines: [*lines[:-1], lines[-1].replace('"last_seq": 3', '"last_seq": 2')], "checkpoint_mismatch"),
    ],
    ids=["an entry removed", "an entry changed", "a checkpoint changed"],
)
def test_a_tampered_export_fails_offline_at_the_first_bad_line(change: Any, failure: str) -> None:
    result = ledger().verify_export(io.StringIO("\n".join(change(export_lines())) + "\n"))

    assert (result["verified"], result["failure"]) == (False, failure)


def test_journal_verify_of_a_file_needs_no_server_and_exits_3_when_it_does_not_verify(
    sandbox: dict[str, str], tmp_path: Path
) -> None:
    good = tmp_path / "acme market study.jsonl"
    good.write_text("\n".join(export_lines()) + "\n", encoding="utf-8")
    bad = tmp_path / "tampered.jsonl"
    bad.write_text("\n".join(export_lines()[:2] + export_lines()[3:]) + "\n", encoding="utf-8")
    baton = Baton(sandbox, "https://baton.invalid", tmp_path)

    assert baton("journal", "verify", "--file", str(good))[0] == 0
    code, out, _ = baton("journal", "verify", "--file", str(bad))

    assert code == 3
    assert out == "NOT verified offline: reordered at line 3\n"


def test_journal_verify_on_the_server_reports_the_first_break_and_exits_3(baton: Baton, api: ApiServer) -> None:
    api.answer("verifyJournal", {"chain": CHAIN, "verified": False, "failure": "altered", "at_seq": 1204})

    code, out, _ = baton("journal", "verify")

    assert code == 3
    assert api.calls("verifyJournal")[0].body == {"project": PROJECT}
    assert out == "NOT verified: altered at entry 1204\n"


def test_the_export_writes_every_line_to_the_file_named(baton: Baton, api: ApiServer, tmp_path: Path) -> None:
    api.answer("listChains", {"items": [{"id": CHAIN, "kind": "project", "project": PROJECT}]})
    api.answer("exportJournal", "\n".join(export_lines()) + "\n", raw=True)
    target = tmp_path / "out" / "acme.jsonl"
    target.parent.mkdir()

    code, _, err = baton("export", "--output", str(target))

    assert code == 0
    assert target.read_text(encoding="utf-8").splitlines() == export_lines()
    assert f"chain={CHAIN}" in api.calls("exportJournal")[0].path
    assert "baton journal verify --file" in err


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
@pytest.mark.parametrize("before", [None, 0o644], ids=["a new file", "a file there before that others can read"])
def test_the_export_file_is_the_owners_alone_under_the_usual_umask(
    baton: Baton, api: ApiServer, tmp_path: Path, before: int | None
) -> None:
    """An export can hold reasons members wrote: under umask 022, which makes files others can read, it is 0600, and
    a longer file at that name is replaced whole."""
    api.answer("listChains", {"items": [{"id": CHAIN, "kind": "project", "project": PROJECT}]})
    api.answer("exportJournal", "\n".join(export_lines()) + "\n", raw=True)
    target = tmp_path / "acme.jsonl"
    if before is not None:
        target.write_text("an older export, longer than this one\n" * 100, encoding="utf-8")
        target.chmod(before)
    usual = os.umask(0o022)
    try:
        code, _, _ = baton("export", "--output", str(target))
    finally:
        os.umask(usual)

    assert code == 0
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert target.read_text(encoding="utf-8").splitlines() == export_lines()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
@pytest.mark.parametrize(
    "refusal",
    [errno.EPERM, errno.ENOTSUP, errno.EINVAL],
    ids=["a file of another owner", "a file system without modes", "a file system that refuses the mode"],
)
def test_an_export_over_a_file_that_cannot_be_made_the_owners_alone_leaves_it_as_it_was(
    baton: Baton, api: ApiServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refusal: int
) -> None:
    """A file the user can write but does not own refuses fchmod with EPERM, and a network or FUSE file system with
    ENOTSUP or EINVAL: the export stops before it empties the file, and says so in place of a traceback."""
    api.answer("listChains", {"items": [{"id": CHAIN, "kind": "project", "project": PROJECT}]})
    api.answer("exportJournal", "\n".join(export_lines()) + "\n", raw=True)
    target = tmp_path / "shared.jsonl"
    target.write_text("a colleague's export\n", encoding="utf-8")

    def refused(descriptor: int, mode: int) -> None:
        raise OSError(refusal, os.strerror(refusal))

    monkeypatch.setattr(os, "fchmod", refused)

    code, _, err = baton("export", "--output", str(target))

    assert (code, target.read_text(encoding="utf-8")) == (2, "a colleague's export\n")
    assert err == (
        f"baton: cannot make {target} readable by you only ({os.strerror(refusal)}), so it is left as it was: "
        "write the export to a file of your own\n"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file descriptors")
@pytest.mark.parametrize(
    ("stream", "output"),
    [(1, "/dev/stdout"), (1, "the log"), (2, "/dev/stderr"), (2, "the log")],
    ids=["/dev/stdout", "the file stdout appends to", "/dev/stderr", "the file stderr appends to"],
)
def test_an_export_to_the_file_a_standard_stream_appends_to_keeps_what_it_holds(
    baton: Baton, api: ApiServer, tmp_path: Path, stream: int, output: str
) -> None:
    """`baton journal export --output /dev/stdout >> export.log` appends, as the shell's redirect says, and so does
    `--output /dev/stderr 2>> export.log`: the export neither empties the log nor changes its mode, whichever name it
    is given."""
    api.answer("listChains", {"items": [{"id": CHAIN, "kind": "project", "project": PROJECT}]})
    api.answer("exportJournal", "\n".join(export_lines()) + "\n", raw=True)
    log = tmp_path / "export.log"
    log.write_text("earlier log line\n", encoding="utf-8")
    log.chmod(0o644)
    target = output if output.startswith("/dev/") else str(log)
    kept = os.dup(stream)
    with log.open("a", encoding="utf-8") as appended:
        os.dup2(appended.fileno(), stream)
        try:
            code, _, _ = baton("export", "--output", target)
        finally:
            os.dup2(kept, stream)
            os.close(kept)

    assert code == 0
    assert log.read_text(encoding="utf-8").splitlines() == ["earlier log line", *export_lines()]
    assert stat.S_IMODE(log.stat().st_mode) == 0o644


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file descriptors")
@pytest.mark.parametrize("closed", [1, 2], ids=["stdout closed", "stderr closed"])
def test_an_export_with_a_standard_stream_closed_still_makes_the_file_the_owners_alone(
    baton: Baton, api: ApiServer, tmp_path: Path, closed: int
) -> None:
    """With `>&-` or `2>&-` the export's file gets that stream's number: it is still no stream's file, so it is made
    0600 and replaced whole."""
    api.answer("listChains", {"items": [{"id": CHAIN, "kind": "project", "project": PROJECT}]})
    api.answer("exportJournal", "\n".join(export_lines()) + "\n", raw=True)
    target = tmp_path / "acme.jsonl"
    target.write_text("an older export, longer than this one\n" * 100, encoding="utf-8")
    target.chmod(0o644)
    kept = os.dup(closed)
    os.close(closed)
    try:
        code, _, _ = baton("export", "--output", str(target))
    finally:
        os.dup2(kept, closed)
        os.close(kept)

    assert code == 0
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert target.read_text(encoding="utf-8").splitlines() == export_lines()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file descriptors")
def test_an_export_with_stdin_and_stdout_closed_still_appends_through_stderr(
    baton: Baton, api: ApiServer, tmp_path: Path
) -> None:
    """`baton export --chain … --output export.log <&- >&- 2>> export.log`: the export's file takes descriptor 0, so
    closed stdout is no stream to compare and the export goes on to stderr, which writes that same file, and
    appends through it as the redirect says."""
    api.answer("exportJournal", "\n".join(export_lines()) + "\n", raw=True)
    log = tmp_path / "export.log"
    log.write_text("earlier log line\n", encoding="utf-8")
    log.chmod(0o644)
    kept = {stream: os.dup(stream) for stream in (0, 1, 2)}
    with log.open("a", encoding="utf-8") as appended:
        os.dup2(appended.fileno(), 2)
        os.close(0)
        os.close(1)
        try:
            code, _, _ = baton("export", "--chain", CHAIN, "--output", str(log))
        finally:
            for stream, copy in kept.items():
                os.dup2(copy, stream)
                os.close(copy)

    assert code == 0
    assert log.read_text(encoding="utf-8").splitlines() == ["earlier log line", *export_lines()]
    assert stat.S_IMODE(log.stat().st_mode) == 0o644


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX pipes")
def test_an_export_to_the_null_device_never_reaches_stdout_where_devices_share_one_identity(
    baton: Baton, api: ApiServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows' fstat gives NUL and the console the same device and inode (0): `baton export --output NUL` must
    still write to NUL, never to stdout. Here stdout is a pipe, and fstat reports every file that is not a regular
    file the way Windows does."""
    api.answer("listChains", {"items": [{"id": CHAIN, "kind": "project", "project": PROJECT}]})
    api.answer("exportJournal", "\n".join(export_lines()) + "\n", raw=True)
    real_fstat = os.fstat

    def windows_fstat(descriptor: int) -> os.stat_result:
        found = real_fstat(descriptor)
        if stat.S_ISREG(found.st_mode):
            return found
        fields = list(found[:10])
        fields[1] = fields[2] = 0  # st_ino, st_dev
        return os.stat_result(fields)

    monkeypatch.setattr(os, "fstat", windows_fstat)
    reader, writer = os.pipe()
    kept = os.dup(1)
    os.dup2(writer, 1)
    os.close(writer)
    try:
        code, _, _ = baton("export", "--output", os.devnull)
    finally:
        os.dup2(kept, 1)
        os.close(kept)
    with os.fdopen(reader, "rb") as piped:
        shown = piped.read()

    assert (code, shown) == (0, b"")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_an_empty_export_over_a_file_leaves_it_empty(baton: Baton, api: ApiServer, tmp_path: Path) -> None:
    """The file holds what the export holds, nothing of what was there before, even when the range is empty."""
    api.answer("listChains", {"items": [{"id": CHAIN, "kind": "project", "project": PROJECT}]})
    api.answer("exportJournal", "", raw=True)
    target = tmp_path / "acme.jsonl"
    target.write_text("an older export\n", encoding="utf-8")

    code, _, _ = baton("export", "--output", str(target))

    assert (code, target.read_bytes()) == (0, b"")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX devices")
def test_an_export_to_a_device_leaves_the_device_as_it_is(baton: Baton, api: ApiServer) -> None:
    """/dev/null is no file of the user's: it is neither made 0600 nor emptied, and the export still succeeds."""
    api.answer("listChains", {"items": [{"id": CHAIN, "kind": "project", "project": PROJECT}]})
    api.answer("exportJournal", "\n".join(export_lines()) + "\n", raw=True)
    before = os.stat(os.devnull).st_mode

    code, _, _ = baton("export", "--output", os.devnull)

    assert (code, os.stat(os.devnull).st_mode) == (0, before)


def test_verify_state_exits_0_only_when_state_and_journal_agree(baton: Baton, api: ApiServer) -> None:
    api.answer(
        "verifyState",
        {
            "agree": False,
            "position": 1204330,
            "checked": {"claims": 10},
            "difference": {
                "family": "claims",
                "subject": "clm_01jfb0q4z6x8n2m4k6h8g0f2d4",
                "field": "state",
                "journal_position": 1204300,
            },
        },
    )

    code, out, _ = baton("verify", "state", "--families", "claims,work_items")

    assert code == 3
    assert api.calls("verifyState")[0].body == {"families": ["claims", "work_items"]}
    assert out.startswith("state DISAGREES with the journal: claims clm_01jfb0q4z6x8n2m4k6h8g0f2d4 state")


def test_a_finding_is_recorded_with_one_quote_per_citation(baton: Baton, api: ApiServer) -> None:
    api.answer("recordFinding", {"result": {"id": FINDING}})

    code, out, _ = baton(
        "finding",
        "record",
        "--statement",
        "Germany pays up to 70% of a heat pump in 2026",
        "--cite",
        "https://example.org/beg-2026",
        "--quote",
        "bis zu 70 Prozent",
        "--retrieved",
        "2026-12-20T10:00:00Z",
    )

    assert code == 0
    assert api.calls("recordFinding")[0].body == {
        "statement": "Germany pays up to 70% of a heat pump in 2026",
        "citations": [
            {
                "uri": "https://example.org/beg-2026",
                "retrieved_at": "2026-12-20T10:00:00Z",
                "selector": {"type": "TextQuoteSelector", "exact": "bis zu 70 Prozent"},
            }
        ],
        "project": PROJECT,
    }
    assert out == f"Recorded finding {FINDING} with 1 citations.\n"


def citation(number: int, uri: str, quote: str | None, **extra: Any) -> dict[str, Any]:
    return {
        "id": f"cit_01jfb0q4z6x8n2m4k6h8g0f2d{number}",
        "uri": uri,
        "quote": {"type": "TextQuoteSelector", "exact": quote} if quote else None,
        **extra,
    }


def test_the_citation_check_fetches_each_source_and_records_one_outcome_per_citation(
    baton: Baton, api: ApiServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    pages = {
        "https://example.org/beg-2026": (
            200,
            "text/html; charset=utf-8",
            b"<p>F\xc3\xb6rderung: bis&nbsp;zu\n70 Prozent</p><script>x</script>",
        ),
        "https://example.org/moved": (200, "text/plain", b"the page now says something else"),
        "https://example.org/gone": (410, "text/plain", b""),
        "https://example.org/same": (304, "", b""),
    }
    sent_headers: dict[str, dict[str, str]] = {}

    def fetch(uri: str, headers: dict[str, str]) -> tuple[int, str, bytes]:
        sent_headers[uri] = headers
        return pages[uri]

    monkeypatch.setattr(ledger(), "_fetch", fetch)
    api.answer(
        "getFinding",
        {
            "citations": [
                citation(1, "https://example.org/beg-2026", "Bis zu 70 Prozent"),
                citation(2, "https://example.org/moved", "up to 70 percent"),
                citation(3, "https://example.org/gone", "up to 70 percent"),
                citation(4, "https://example.org/same", "a quote", etag='"v7"'),
                citation(5, "https://example.org/erased", None),
            ]
        },
    )
    api.answer("recordCheck", {"outcome": "failed"})

    code, out, _ = baton("citation", "check", FINDING)

    body = api.calls("recordCheck")[0].body
    assert code == 3
    assert (body["kind"], body["outcome"]) == ("fact_check", "failed")
    assert [(c["citation"][-1], c["outcome"], c["http_status"]) for c in body["evidence"]["citations"]] == [
        ("1", "unchanged", 200),
        ("2", "changed", 200),
        ("3", "gone", 410),
        ("4", "unchanged", 304),
    ]
    assert sent_headers["https://example.org/same"]["If-None-Match"] == '"v7"'
    assert "https://example.org/erased" not in sent_headers
    assert out.startswith("fact check failed: 2 unchanged, 1 changed, 1 gone")


def test_a_citation_check_with_nothing_to_fetch_records_nothing(baton: Baton, api: ApiServer) -> None:
    api.answer("getFinding", {"citations": [citation(1, "https://example.org/erased", None)]})

    code, _, err = baton("citation", "check", FINDING)

    assert code == 2
    assert "no citation this device can check" in err
    assert api.calls("recordCheck") == []


def test_schema_validate_exits_2_and_lists_the_errors_of_an_invalid_document(
    baton: Baton, api: ApiServer, tmp_path: Path
) -> None:
    document = tmp_path / "item.json"
    document.write_text(json.dumps({"title": "EU heat pumps"}), encoding="utf-8")
    api.answer(
        "validateAgainstSchema", {"valid": False, "errors": [{"pointer": "/fields/region", "message": "is required"}]}
    )

    code, out, _ = baton("schema", "validate", "org:item-type/research@2", str(document))

    assert code == 2
    assert api.calls("validateAgainstSchema")[0].body == {
        "schema": "org:item-type/research@2",
        "instance": {"title": "EU heat pumps"},
    }
    assert out == "item.json is NOT valid against org:item-type/research@2:\n  /fields/region: is required\n"


def test_trace_prints_one_line_per_edge_of_the_page(baton: Baton, api: ApiServer) -> None:
    edge = {
        "id": "tre_01jfb0q4z6x8n2m4k6h8g0f2d4",
        "from": "item:T-ihu5cyodam75",
        "relation": "baton:implements",
        "to": "plan:P-ii8hy6i0cnzb#R4.3",
        "plan": None,
        "depth": 1,
        "created_at": "2026-12-24T08:00:00Z",
    }
    api.answer("walkTrace", {"edges": [edge], "nodes": [], "next_cursor": None})

    code, out, err = baton("trace", "item:T-ihu5cyodam75")

    assert (code, err) == (0, "")
    assert [json.loads(line) for line in out.splitlines()] == [edge]
    assert api.violations == []
