from __future__ import annotations

from pathlib import Path

import pytest

from tools.check_openapi_yaml import CONTRACT, main, problems


def test_the_contract_loads_with_every_mapping_key_once() -> None:
    assert problems(CONTRACT.read_text(encoding="utf-8")) == []


def test_a_key_given_twice_in_a_mapping_is_refused_with_both_lines() -> None:
    text = (
        "paths:\n  /v1/meta:\n    get:\n      responses:\n"
        "        '200': {description: ok}\n        '200': {description: again}\n"
    )

    assert problems(text) == ["line 6: the key '200' is given twice (first on line 5)"]


def test_a_key_given_twice_in_a_flow_mapping_is_refused() -> None:
    assert problems("schema: {type: string, maxLength: 10, type: integer}\n") == [
        "line 1: the key 'type' is given twice (first on line 1)"
    ]


def test_the_same_key_in_two_mappings_is_allowed() -> None:
    assert problems("a: {type: string}\nb: {type: string}\n") == []


def test_a_plain_pattern_that_ends_with_a_colon_is_refused_with_the_quoting_hint() -> None:
    text = "LessonAnchors:\n  properties:\n    ref:\n      pattern: ^(doc|dataset|named):\n"

    found = problems(text)

    assert len(found) == 1
    assert found[0].startswith("line 4: mapping values are not allowed here")
    assert found[0].endswith("quote it ('...')")


def test_a_plain_description_that_holds_a_colon_and_a_space_is_refused() -> None:
    text = "startSession:\n  description: The session starts. Note: a host session id is required.\n"

    assert problems(text)[0].endswith("a plain scalar holds ': ' or ends with ':'; quote it ('...')")


def test_the_quoted_forms_load() -> None:
    assert problems("pattern: '^(doc|dataset|named):'\ndescription: 'Note: quoted'\n") == []


def test_the_command_exits_1_and_names_the_file_on_a_problem(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    broken = tmp_path / "openapi.yaml"
    broken.write_text("a: 1\na: 2\n", encoding="utf-8")

    assert main([str(broken)]) == 1
    assert capsys.readouterr().err == f"{broken}: line 2: the key 'a' is given twice (first on line 1)\n"
