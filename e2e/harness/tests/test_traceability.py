"""docs/testing/strategy.md and the tests agree: each mapped test exists and proves its id, and nothing is unmapped."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from e2e.harness.paths import REPO_ROOT

STRATEGY = REPO_ROOT / "docs" / "testing" / "strategy.md"
# Organization sign-in keeps its own map of AC-373 to AC-411, every level (unit, integration, console, end to end).
SIGN_IN_MAP = REPO_ROOT / "e2e" / "org_sign_in" / "acceptance.md"
SIGN_IN_CRITERIA = frozenset(f"AC-{number}" for number in range(373, 412))
ABUSE_CASES = REPO_ROOT / "docs" / "security" / "abuse-cases.md"
# The strategy's own map of AC-452 to AC-468, criteria without [e2e] that unit and integration tests prove first.
LOWER_LEVEL_SECTION = "## Run, session, briefing and import criteria"
LOWER_LEVEL_CRITERIA = frozenset(f"AC-{number}" for number in range(452, 469))
# Its map of AC-469 to AC-514, the rules that had no criterion (D783); AC-479 and AC-513 are [e2e], in the map above.
RULES_SECTION = "## Criteria for rules that had none"
RULES_CRITERIA = frozenset(f"AC-{number}" for number in range(469, 515)) - {"AC-479", "AC-513"}
# Its map of AC-515 to AC-521, a decision's deadline and an open import's identity map (requirements v56, D867).
DEADLINE_AND_MAP_SECTION = "## Decision deadline and import map criteria"
DEADLINE_AND_MAP_CRITERIA = frozenset(f"AC-{number}" for number in range(515, 522))
# Every other v1 criterion without [e2e], one row each as the open criteria are proved (D903).
OTHER_SECTION = "## Other v1 criteria"
OTHER_STATES = frozenset({"proved", "in part", "release check"})
SECTIONS = (
    (LOWER_LEVEL_SECTION, LOWER_LEVEL_CRITERIA),
    (RULES_SECTION, RULES_CRITERIA),
    (DEADLINE_AND_MAP_SECTION, DEADLINE_AND_MAP_CRITERIA),
)
# Criteria without [e2e] that the scenarios prove too; the strategy names them in one sentence.
ALSO_COVERED = frozenset({"AC-13", "AC-19", "AC-24", "AC-423", "AC-444", "AC-445", "AC-447", "AC-449", "AC-451"})
# Every v1 criterion, named or open (D903): the requirements live outside the repository, so CI reads this list.
V1_CRITERIA = REPO_ROOT / "e2e" / "harness" / "v1_criteria.txt"
# The test files that may name a criterion: the server's and the CLI's tests, the end-to-end suite, the console's specs.
# Only test files count: a helper's docstring (e2e/harness/postgres.py) names no proof.
TEST_FILES = (
    "packages/*/tests/**/test_*.py",
    "e2e/**/test_*.py",
    "console/projects/**/*.spec.ts",
    "console/e2e/**/*.spec.ts",
)
# A map row in any other state keeps its criterion open: the maps' proved states are these.
MAP_PROVED = frozenset({"written", "proved"})
# An id a test names, unless the test says it proves it only in part: "AC-12 (in part: the export)".
_ID = re.compile(r"\bAC-(\d+)\b(?! \(in part)")
_ROW = re.compile(r"^\| (A[CB]-\d+) \|(.*)$")
_REFERENCE = re.compile(r"`(e2e/[^`:]+\.py)::(\w+)`")
# Any test the sign-in map names: a file, with ``::name`` for a Python test function.
_ANY_TEST = re.compile(r"`((?:packages|console|e2e)/[^`:]+)(?:::(\w+))?`")
# A console spec file the lower-level map names, with the quoted titles of its tests after it: `file` ("a"; "b").
_SPEC_TITLES = re.compile(r"`(console/[^`]+\.spec\.ts)` \(((?:\"[^\"]+\"(?:; )?)+)\)")


def mapped(document: Path = STRATEGY) -> dict[str, list[tuple[str, str]]]:
    rows: dict[str, list[tuple[str, str]]] = {}
    for line in document.read_text(encoding="utf-8").splitlines():
        found = _ROW.match(line)
        if found:
            rows.setdefault(found.group(1), []).extend(_REFERENCE.findall(found.group(2)))
    return rows


def criteria_of(path: Path) -> dict[str, set[str]]:
    """Test function name to the ids its ``criteria`` marker names."""
    marked: dict[str, set[str]] = {}
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test_"):
            ids: set[str] = set()
            for decorator in node.decorator_list:
                if isinstance(decorator, ast.Call) and ast.unparse(decorator.func).endswith("mark.criteria"):
                    ids |= {
                        arg.value
                        for arg in decorator.args
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                    }
            marked[node.name] = ids
    return marked


def test_every_mapped_test_exists_and_names_its_id() -> None:
    problems = []
    for identifier, references in [*mapped().items(), *mapped(SIGN_IN_MAP).items()]:
        for file, name in references:
            tests = criteria_of(REPO_ROOT / file) if (REPO_ROOT / file).is_file() else {}
            if identifier not in tests.get(name, set()):
                problems.append(f"{identifier}: {file}::{name}")
    assert problems == []


def test_every_id_a_test_proves_is_in_the_map() -> None:
    rows = mapped()
    for identifier, references in mapped(SIGN_IN_MAP).items():
        rows.setdefault(identifier, []).extend(references)
    unmapped = [
        f"{path.relative_to(REPO_ROOT)}::{name} {identifier}"
        for path in sorted((REPO_ROOT / "e2e").rglob("test_*.py"))
        for name, ids in criteria_of(path).items()
        for identifier in ids
        if (str(path.relative_to(REPO_ROOT)), name) not in rows.get(identifier, []) and identifier not in ALSO_COVERED
    ]
    assert unmapped == []


def test_every_end_to_end_abuse_case_has_a_row() -> None:
    cases = set()
    for line in ABUSE_CASES.read_text(encoding="utf-8").splitlines():
        found = re.match(r"\| (AB-\d+)(?: \(overview \d\))? \| .*? \| .*? \| (.*?) \| .*? \|$", line)
        if found and "e2e" in found.group(2):
            cases.add(found.group(1))
    assert sorted(cases - set(mapped())) == []


def test_the_map_lists_as_many_end_to_end_criteria_as_it_says() -> None:
    """The map's opening names its count ("The 43 criteria marked `[e2e]`"); a row added or lost must change it."""
    stated = re.search(r"^The (\d+) criteria marked `\[e2e\]`", STRATEGY.read_text(encoding="utf-8"), re.MULTILINE)
    assert stated is not None
    lower = LOWER_LEVEL_CRITERIA | RULES_CRITERIA | DEADLINE_AND_MAP_CRITERIA | set(other_rows())
    end_to_end = [key for key in mapped() if key.startswith("AC-") and key not in lower]
    assert len(end_to_end) == int(stated.group(1))


def section_rows(heading: str) -> list[str]:
    """The rows of one of the strategy's sections, up to the next section."""
    text = STRATEGY.read_text(encoding="utf-8")
    assert heading in text
    section = text.split(heading, 1)[1].split("\n## ", 1)[0]
    return [line for line in section.splitlines() if _ROW.match(line)]


def lower_level_rows() -> list[str]:
    """The rows of the lower-level sections: AC-452 to AC-468, AC-469 to AC-514 but the two [e2e] ones, and AC-515 to
    AC-521."""
    return [line for heading, _ in SECTIONS for line in section_rows(heading)]


@pytest.mark.parametrize(("heading", "criteria"), SECTIONS, ids=["452-to-468", "469-to-514", "515-to-521"])
def test_each_lower_level_map_has_one_row_per_criterion_of_its_range(heading: str, criteria: frozenset[str]) -> None:
    rows = [found.group(1) for line in section_rows(heading) if (found := _ROW.match(line))]
    assert sorted(rows) == sorted(criteria)  # each once, none missing, none from elsewhere


def test_every_test_the_lower_level_map_names_exists() -> None:
    missing = []
    for line in lower_level_rows():
        named = _ANY_TEST.findall(line)
        if not named:
            missing.append(f"{line.split(' |', 2)[0]} names no test")
        for file, name in named:
            path = REPO_ROOT / file
            if not path.is_file() or (name and not re.search(rf"\bdef {name}\(", path.read_text(encoding="utf-8"))):
                missing.append(f"{file}::{name}" if name else file)
    assert missing == []


def spec_titles(row: str) -> list[tuple[str, str]]:
    """Each console spec file a row names, with each quoted test title after it."""
    return [(file, title) for file, titles in _SPEC_TITLES.findall(row) for title in re.findall(r'"([^"]+)"', titles)]


def test_every_test_title_the_lower_level_map_quotes_is_in_its_spec() -> None:
    """A renamed it(...) leaves its file in place: the map's quoted title must still be one of the file's tests."""
    quoted = [pair for line in lower_level_rows() for pair in spec_titles(line)]
    assert quoted, "the map quotes no console test title"
    missing = [
        f"{file}: {title}"
        for file, title in quoted
        if not (REPO_ROOT / file).is_file()
        or not re.search(rf"\b(?:it|test)\(\s*['\"`]{re.escape(title)}['\"`]", (REPO_ROOT / file).read_text("utf-8"))
    ]
    assert missing == []


def test_each_quoted_title_after_a_spec_file_is_read() -> None:
    row = '| AC-0 | R0 | `console/e2e/claims-map.spec.ts` ("a title no test has"; "another") | unit | proved | |'
    assert spec_titles(row) == [
        ("console/e2e/claims-map.spec.ts", "a title no test has"),
        ("console/e2e/claims-map.spec.ts", "another"),
    ]


def test_the_sign_in_map_has_one_row_per_criterion_from_373_to_411() -> None:
    rows = [
        found.group(1) for line in SIGN_IN_MAP.read_text(encoding="utf-8").splitlines() if (found := _ROW.match(line))
    ]
    assert sorted(rows) == sorted(SIGN_IN_CRITERIA)  # each once, none missing, none from elsewhere


def test_every_test_the_sign_in_map_names_exists() -> None:
    missing = []
    for line in SIGN_IN_MAP.read_text(encoding="utf-8").splitlines():
        if not _ROW.match(line):
            continue
        for file, name in _ANY_TEST.findall(line):
            path = REPO_ROOT / file
            if not path.is_file() or (name and not re.search(rf"\bdef {name}\(", path.read_text(encoding="utf-8"))):
                missing.append(f"{file}::{name}" if name else file)
    assert missing == []


def without_waiting_tests(text: str) -> str:
    """A Python test file's text without its tests marked ``waits_for``: a scenario that waits for a fix proves
    nothing yet, whatever ids it names."""
    lines = text.splitlines()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and any(
            ast.unparse(decorator).split("(")[0].endswith("mark.waits_for") for decorator in node.decorator_list
        ):
            first = min(decorator.lineno for decorator in node.decorator_list)
            for number in range(first - 1, node.end_lineno or node.lineno):
                lines[number] = ""
    return "\n".join(lines)


def named_criteria(root: Path = REPO_ROOT) -> set[str]:
    """Every AC id a test file names: in a criteria marker, a docstring, a test's title or a comment. An id tagged
    "(in part: …)" does not count, nor does one inside a test that waits for a fix, nor this file and the maps."""
    found: set[str] = set()
    for pattern in TEST_FILES:
        for path in root.glob(pattern):
            if "node_modules" in path.parts or path.name == Path(__file__).name:
                continue
            text = path.read_text(encoding="utf-8")
            found |= {
                f"AC-{number}" for number in _ID.findall(without_waiting_tests(text) if path.suffix == ".py" else text)
            }
    return found


def map_states(*documents: str) -> dict[str, set[str]]:
    """Each criterion's states in the maps' rows: the third cell of the [e2e] map's rows, the fifth of the others."""
    states: dict[str, set[str]] = {}
    for text in documents:
        for line in text.splitlines():
            if found := re.match(r"^\| (AC-\d+) \|", line):
                cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
                states.setdefault(found.group(1), set()).add(cells[2] if len(cells) == 4 else cells[4])
    return states


def held_open_by_the_maps(*documents: str) -> set[str]:
    """The criteria a map row keeps open: in part, planned, waiting, red or missing in any row."""
    texts = documents or (STRATEGY.read_text(encoding="utf-8"), SIGN_IN_MAP.read_text(encoding="utf-8"))
    return {identifier for identifier, states in map_states(*texts).items() if states - MAP_PROVED}


def v1_criteria(document: Path = V1_CRITERIA) -> dict[str, str]:
    """Each v1 criterion's id and its state in the list, ``named`` or ``open``."""
    states: dict[str, str] = {}
    for line in document.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            identifier, state, _title = line.split("\t", 2)
            assert identifier not in states, f"{identifier} is listed twice"
            states[identifier] = state
    return states


def test_every_v1_criterion_a_test_names_is_marked_named_and_every_other_open() -> None:
    """The list ratchets: a criterion a test comes to name must be marked named, and one marked named must still be
    named by a test, so a renamed or deleted test cannot leave a criterion counted as covered."""
    states = v1_criteria()
    assert set(states.values()) <= {"named", "open"}
    named = named_criteria() - held_open_by_the_maps()
    wrong = {identifier: state for identifier, state in states.items() if (identifier in named) != (state == "named")}
    assert wrong == {}


def test_the_v1_list_is_in_order_and_holds_the_ids_the_maps_name() -> None:
    states = v1_criteria()
    assert list(states) == sorted(states, key=lambda identifier: int(identifier.split("-")[1]))
    mapped_ids = {identifier for identifier in [*mapped(), *mapped(SIGN_IN_MAP)] if identifier.startswith("AC-")}
    assert sorted(mapped_ids - set(states), key=lambda identifier: int(identifier.split("-")[1])) == []


def test_a_test_file_naming_an_id_counts_and_this_file_does_not(tmp_path: Path) -> None:
    root = tmp_path / "repo"  # the root sits inside the temporary folder, so nothing it globs leaves it
    (root / "packages" / "server" / "tests").mkdir(parents=True)
    tests = root / "packages" / "server" / "tests"
    (tests / "test_a.py").write_text('"""AC-7 and AC-70."""\n', encoding="utf-8")
    (tests / "test_b.py").write_text('"""AC-11 (in part: the export): AC-12."""\n', encoding="utf-8")
    (root / "e2e" / "harness" / "tests").mkdir(parents=True)
    (root / "e2e" / "harness" / "tests" / Path(__file__).name).write_text("# AC-8\n", encoding="utf-8")
    (root / "console" / "e2e").mkdir(parents=True)
    (root / "console" / "e2e" / "x.spec.ts").write_text("test('AC-9 shows', () => {});\n", encoding="utf-8")
    (root / "console" / "e2e" / "notes.md").write_text("AC-10\n", encoding="utf-8")
    (root / "e2e" / "harness" / "postgres.py").write_text('"""AC-13: a helper, not a test."""\n', encoding="utf-8")
    (tests / "fakes.py").write_text('"""AC-16: a fake, not a test."""\n', encoding="utf-8")
    waiting = '@pytest.mark.waits_for("B-1")\ndef test_w():\n    """AC-14."""\n\n\ndef test_x():\n    """AC-15."""\n'
    (root / "e2e" / "test_waits.py").write_text(waiting, encoding="utf-8")

    assert named_criteria(root) == {"AC-7", "AC-70", "AC-9", "AC-12", "AC-15"}


def test_a_map_row_that_is_not_proved_keeps_its_criterion_open() -> None:
    strategy = "\n".join(
        [
            "| AC-1 | `e2e/a.py::t` | written | Backend |",
            "| AC-2 | `e2e/a.py::t` | written, waits | Backend |",
            "| AC-3 | R1 | `packages/x.py::t` | unit | proved | |",
            "| AC-4 | R1 | `packages/x.py::t` | unit | in part | the export |",
            "| AC-5 | `e2e/a.py::t` | planned | Backend |",
        ]
    )
    sign_in = "| AC-6 | R1 | `e2e/b.py::t` | e2e | red | B-1 |\n| AC-3 | R1 | `e2e/b.py::t` | e2e | proved | |"
    assert held_open_by_the_maps(strategy, sign_in) == {"AC-2", "AC-4", "AC-5", "AC-6"}


def other_rows(text: str | None = None) -> dict[str, str]:
    """The rows of the other v1 criteria section, by criterion; a criterion listed twice fails here."""
    section = (text if text is not None else STRATEGY.read_text(encoding="utf-8")).split(OTHER_SECTION, 1)[1]
    rows: dict[str, str] = {}
    for line in section.split("\n## ", 1)[0].splitlines():
        if found := _ROW.match(line):
            assert found.group(1) not in rows, f"{found.group(1)} has two rows"
            rows[found.group(1)] = line
    return rows


def other_row_problems(rows: dict[str, str], states: dict[str, str], root: Path = REPO_ROOT) -> list[str]:
    """What is wrong with the other criteria's rows: a state outside the three, a proved or in part row that names no
    test, a named test that does not exist or does not name its criterion, a proved row whose criterion the v1 list
    keeps open, or a row in id order no more."""
    problems = []
    if list(rows) != sorted(rows, key=lambda identifier: int(identifier.split("-")[1])):
        problems.append("rows out of id order")
    for identifier, line in rows.items():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        state = cells[4] if len(cells) > 4 else ""
        if state not in OTHER_STATES:
            problems.append(f"{identifier}: state {state!r}")
            continue
        named = _ANY_TEST.findall(line)
        if state != "release check" and not named:
            problems.append(f"{identifier}: names no test")
        for file, name in named:
            path = root / file
            text = path.read_text(encoding="utf-8") if path.is_file() else ""
            if not text or (name and not re.search(rf"\bdef {name}\(", text)):
                problems.append(f"{identifier}: {file}::{name} does not exist" if name else f"{identifier}: {file}")
            elif not re.search(rf"\b{identifier}\b", text):
                problems.append(f"{identifier}: {file} does not name it")
        for file, title in spec_titles(line):
            text = (root / file).read_text(encoding="utf-8") if (root / file).is_file() else ""
            if not re.search(rf"\b(?:it|test)\(\s*['\"`]{re.escape(title)}['\"`]", text):
                problems.append(f"{identifier}: {file} has no test {title!r}")
        if state == "proved" and states.get(identifier) != "named":
            problems.append(f"{identifier}: proved, but the v1 list marks it {states.get(identifier)}")
    return problems


def test_each_other_criterion_has_one_true_row_in_no_other_map() -> None:
    rows = other_rows()
    elsewhere = {
        *(
            identifier
            for heading, _ in SECTIONS
            for line in section_rows(heading)
            if (found := _ROW.match(line))
            for identifier in [found.group(1)]
        ),
        *mapped(SIGN_IN_MAP),
    }
    end_to_end = {key for key in mapped() if key not in set(rows)} - LOWER_LEVEL_CRITERIA - RULES_CRITERIA
    assert sorted(set(rows) & (elsewhere | end_to_end)) == []
    assert other_row_problems(rows, v1_criteria()) == []


def test_an_other_criteria_row_fails_for_each_way_it_can_be_wrong(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    tests = root / "packages" / "server" / "tests"
    tests.mkdir(parents=True)
    (tests / "test_a.py").write_text('def test_one():\n    """AC-7: proves it."""\n', encoding="utf-8")
    good = "| AC-7 | R1.1 | `packages/server/tests/test_a.py::test_one` | unit | proved | |"
    text = f"{OTHER_SECTION}\n\n| Criterion |\n{good}\n"
    assert other_row_problems(other_rows(text), {"AC-7": "named"}, root) == []

    gone = good.replace("test_one", "test_two")
    other = "| AC-8 | R1.1 | `packages/server/tests/test_a.py::test_one` | unit | proved | |"
    process = "| AC-9 | R1.1 | | release | release check | The release checklist |"
    assert other_row_problems(other_rows(f"{OTHER_SECTION}\n{gone}\n"), {"AC-7": "named"}, root) == [
        "AC-7: packages/server/tests/test_a.py::test_two does not exist"
    ]
    assert other_row_problems(other_rows(f"{OTHER_SECTION}\n{other}\n"), {"AC-8": "named"}, root) == [
        "AC-8: packages/server/tests/test_a.py does not name it"
    ]
    assert other_row_problems(other_rows(text), {"AC-7": "open"}, root) == [
        "AC-7: proved, but the v1 list marks it open"
    ]
    assert other_row_problems(other_rows(f"{OTHER_SECTION}\n{process}\n{good}\n"), {"AC-7": "named"}, root) == [
        "rows out of id order"
    ]
    assert other_row_problems(other_rows(f"{OTHER_SECTION}\n{good.replace('proved', 'done')}\n"), {}, root) == [
        "AC-7: state 'done'"
    ]
