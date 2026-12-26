"""The host parsers and renderers against the recorded payloads in tests/fixtures/hosts (contracts/hooks.md).

Each fixture directory holds a host version's payloads, a ``context.json`` (the repository root, the hook's
environment, the files that exist, the repository and client fields the CLI would add) and, beside each payload,
``<name>.event.json`` (what the parser must produce) and ``<name>.answer.<decision>.json`` (the exact stdout for the
answer in ``answers/<decision>.json``).
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, cast

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from baton_protocol.hooks import Client, HookEvent, Repo
from baton_protocol.hooks.detect import detect_host, payload_signals
from baton_protocol.hooks.parse import DeclaredHost, Ignored, ParseContext, ParseResult, Unparsable, parse_payload
from baton_protocol.hooks.render import render

HOSTS = Path(__file__).resolve().parents[1] / "fixtures" / "hosts"


def _payload_files() -> Iterator[Path]:
    for path in sorted(HOSTS.glob("*/*.json")):
        if path.parent.name == "answers" or path.name == "context.json":
            continue
        if path.name.endswith(".event.json") or ".answer." in path.name:
            continue
        yield path


PAYLOADS = [pytest.param(path, id=f"{path.parent.name}/{path.stem}") for path in _payload_files()]


def _context(directory: Path) -> dict[str, Any]:
    return json.loads((directory / "context.json").read_text(encoding="utf-8"))


def _parse_context(context: Mapping[str, Any]) -> ParseContext:
    existing = frozenset(context["existing"])
    return ParseContext(
        root=context["root"],
        repo=Repo(**context["repo"]),
        client=Client(**context["client"]),
        case_insensitive=context["case_insensitive"],
        exists=existing.__contains__,
    )


def _parse(payload: object, context: Mapping[str, Any]) -> ParseResult:
    declared = cast(DeclaredHost, context["declared"])
    return parse_payload(payload, context["environment"], _parse_context(context), declared=declared)


def _expectation(result: ParseResult) -> dict[str, object]:
    if isinstance(result, HookEvent):
        return result.to_json()
    if isinstance(result, Ignored):
        return {"ignored": result.reason}
    return {"unparsable": result.reason, "keys": list(result.keys)}


def _load(path: Path) -> Any:
    return json.loads(path.read_bytes().decode("utf-8"))


@pytest.mark.parametrize("path", PAYLOADS)
def test_each_recorded_payload_parses_to_its_expected_event(path: Path) -> None:
    """AC-481, AC-482: each recorded host payload parses to its recorded event."""
    context = _context(path.parent)
    payload = _load(path)
    expected = _load(path.with_name(path.stem + ".event.json"))

    if isinstance(payload, list):
        produced: object = [_expectation(_parse(item, context)) for item in cast(list[object], payload)]
    else:
        produced = _expectation(_parse(payload, context))

    assert produced == expected


@pytest.mark.parametrize("path", PAYLOADS)
def test_each_recorded_payload_is_detected_as_its_own_host(path: Path) -> None:
    context = _context(path.parent)
    payloads = _load(path)
    for payload in payloads if isinstance(payloads, list) else [payloads]:
        detection = detect_host(payload, context["environment"])

        assert detection.kind == context["declared"]


@pytest.mark.parametrize("path", PAYLOADS)
def test_a_payload_with_its_own_shape_is_never_taken_for_the_other_host(path: Path) -> None:
    context = _context(path.parent)
    payloads = _load(path)
    other = {"claude-code": {"CODEX_THREAD_ID": "t"}, "codex": {"CLAUDECODE": "1"}}[context["declared"]]
    for payload in payloads if isinstance(payloads, list) else [payloads]:
        shaped = bool(payload_signals(payload))

        detected = detect_host(payload, other).kind

        assert detected == (
            "unknown" if shaped else ("codex" if context["declared"] == "claude-code" else "claude-code")
        )
        # Without a host variable only Codex's shape names its host: Claude Code's needs CLAUDECODE=1, because VS Code
        # hands Copilot's payloads to Claude Code hook files in Claude Code's shape.
        assert detect_host(payload, {}).kind == ("codex" if shaped and context["declared"] == "codex" else "unknown")


ANSWERS = [
    pytest.param(path, id=f"{path.parent.name}/{path.name}")
    for path in sorted(HOSTS.glob("*/*.answer.*.json"))
    if path.parent.name != "answers"
]


@pytest.mark.parametrize("path", ANSWERS)
def test_each_answer_renders_to_its_recorded_stdout(path: Path) -> None:
    """AC-482: Adapters are tested on recorded payloads, and an unknown shape lets the action through."""
    payload_name, decision = path.name.split(".answer.")
    decision = decision.removesuffix(".json")
    context = _context(path.parent)
    event = _parse(_load(path.with_name(payload_name + ".json")), context)
    answer = _load(HOSTS / "answers" / f"{decision}.json")
    assert isinstance(event, HookEvent)

    stdout = render(context["declared"], event.event, answer["decision"], answer["text"]) + "\n"

    assert stdout == path.read_text(encoding="utf-8")


def test_every_payload_with_an_edit_or_context_event_has_its_answers_recorded() -> None:
    missing: list[str] = []
    for path in _payload_files():
        payload = _load(path)
        if isinstance(payload, list):
            continue
        result = _parse(payload, _context(path.parent))
        if isinstance(result, HookEvent) and result.host.kind != "unknown":
            decisions = ("deny", "warn", "allow") if result.event == "edit.intent" else ("allow",)
            if result.event in ("session.start", "turn.start", "edit.intent", "edit.done"):
                missing += [
                    f"{path.parent.name}/{path.stem}.answer.{decision}.json"
                    for decision in decisions
                    if not path.with_name(f"{path.stem}.answer.{decision}.json").exists()
                ]

    assert missing == []


ALLOWED_PAYLOAD_FIELDS = (
    "session_id",
    "hook_event_name",
    "tool_name",
    "tool_use_id",
    "turn_id",
    "agent_id",
    "agent_type",
    "source",
    "permission_mode",
    "model",
)


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in cast(dict[str, object], value).values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in cast(list[object], value):
            yield from _strings(item)


@pytest.mark.parametrize("path", PAYLOADS)
def test_only_allowlisted_payload_fields_reach_the_event(path: Path) -> None:
    context = _context(path.parent)
    payloads = _load(path)
    for payload in payloads if isinstance(payloads, list) else [payloads]:
        result = _parse(payload, context)
        if not isinstance(result, HookEvent):
            continue
        wire = result.to_json()
        allowed = {str(payload[key]) for key in ALLOWED_PAYLOAD_FIELDS if key in payload}
        allowed |= {entry.path for entry in result.paths} | {entry.op for entry in result.paths}
        allowed |= set(result.unknown_keys)
        allowed |= set(_strings(context["repo"])) | set(_strings(context["client"]))
        allowed |= {result.event, result.host.kind, result.host.detected_by}
        allowed |= {"ok", "error"} | ({result.tool.kind} if result.tool else set())

        leaked = [text for text in _strings(wire) if text not in allowed]

        assert leaked == []


def test_a_write_never_carries_its_content_anywhere_in_the_event() -> None:
    directory = HOSTS / "claude-code-2.1.353"
    payload = _load(directory / "PostToolUse.Write.json")
    marker = "CONTENT-MARKER-the-file-body-7f3a"
    payload["tool_input"]["content"] = marker
    payload["tool_response"]["content"] = marker
    payload["prompt"] = marker

    result = _parse(payload, _context(directory))

    assert isinstance(result, HookEvent)
    assert marker not in json.dumps(result.to_json())


FULL_PAYLOADS = [path for path in _payload_files() if path.parent.name in ("claude-code-2.1.353", "codex-cli-0.177.4")]


@settings(max_examples=300, deadline=None)
@given(data=st.data())
def test_removing_any_keys_never_crashes_the_parser(data: st.DataObject) -> None:
    path = data.draw(st.sampled_from(FULL_PAYLOADS))
    payload: dict[str, object] = _load(path)
    removed = data.draw(st.sets(st.sampled_from(sorted(payload))))
    context = _context(path.parent)
    reduced = {key: value for key, value in payload.items() if key not in removed}

    result = _parse(reduced, context)

    assert isinstance(result, HookEvent | Ignored | Unparsable)
    if isinstance(result, HookEvent) and detect_host(reduced, context["environment"]).kind == "unknown":
        assert result.host.kind == "unknown"
        assert result.paths == ()


@pytest.mark.parametrize(
    "file_path",
    [
        "C:\\Users\\dev\\repo\\src\\a.cs",
        "C:/Users/dev/repo/src/a.cs",
        "c:\\users\\DEV\\repo\\src\\a.cs",
        "\\\\?\\C:\\Users\\dev\\repo\\src\\a.cs",
    ],
)
def test_windows_path_forms_give_one_wire_path(file_path: str) -> None:
    directory = HOSTS / "claude-code-windows"
    payload = _load(directory / "PreToolUse.Edit.json")
    payload["tool_input"]["file_path"] = file_path
    context = {**_context(directory), "root": "C:/Users/dev/repo"}

    result = _parse(payload, context)

    assert isinstance(result, HookEvent)
    assert [entry.path for entry in result.paths] == ["src/a.cs"]


def test_a_mapped_drive_in_lower_case_is_inside_its_root() -> None:
    directory = HOSTS / "claude-code-windows"
    payload = _load(directory / "PreToolUse.Edit.json")
    payload["tool_input"]["file_path"] = "n:\\src\\api\\handlers\\Users.cs"
    context = {**_context(directory), "root": "N:/src/api"}

    result = _parse(payload, context)

    assert isinstance(result, HookEvent)
    assert [entry.path for entry in result.paths] == ["handlers/Users.cs"]


def test_a_path_on_another_drive_is_counted_outside_and_not_sent() -> None:
    """AC-174: A file on another drive is not checked."""
    directory = HOSTS / "claude-code-windows"
    payload = _load(directory / "PreToolUse.Edit.json")
    payload["tool_input"]["file_path"] = "D:\\other\\file.txt"

    result = _parse(payload, _context(directory))

    assert isinstance(result, HookEvent)
    assert result.paths == ()
    assert result.outside_count == 1
