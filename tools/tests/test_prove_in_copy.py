"""tools/prove_in_copy.py: a test proves something only when a change to the code under it makes it fail. These run
the tool on a tiny tree of packages, with pytest from this environment in place of ``uv run --frozen pytest``,
and check what it reports, its exit code, and that the tree it copies is never changed."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tools.prove_in_copy import main

PRICES = """\
from pathlib import Path


def total(items: list[int]) -> int:
    return sum(items)


def rounded(value: float) -> float:
    return round(value, 2)


def currency() -> str:
    return (Path(__file__).resolve().parents[4] / "contracts" / "currency.txt").read_text().strip()


def discounted(items: list[int], code: str) -> int:
    from demo.discount import rate

    return total(items) * (100 - rate(code)) // 100
"""
DISCOUNT = 'def rate(code: str) -> int:\n    return 10 if code == "WINTER" else 0\n'
TESTS = """\
from demo import prices


def test_total_adds_the_items():
    assert prices.total([2, 3]) == 5


def test_the_currency_comes_from_the_contracts():
    assert prices.currency() == "EUR"


def test_a_winter_code_takes_ten_percent_off():
    assert prices.discounted([50, 50], "WINTER") == 90
"""
NOTE_TEST = """\
import os
from pathlib import Path


def test_the_note_says_hello():
    with open(os.environ["REAL_NOTE_SEEN"], "a", encoding="utf-8") as seen:
        seen.write(repr(Path(os.environ["REAL_NOTE"]).read_text(encoding="utf-8")) + "\\n")
    assert (Path(__file__).resolve().parents[3] / "NOTE.md").read_text(encoding="utf-8") == "hello\\n"
"""
WRITER_TEST = """\
import os
from pathlib import Path


def test_it_writes_into_a_folder_of_the_root():
    folder = Path(__file__).resolve().parents[3] / os.environ["WRITTEN_FOLDER"]
    folder.mkdir(exist_ok=True)
    (folder / "written-by-a-test.txt").write_text("from the copy\\n", encoding="utf-8")
    assert (folder / "written-by-a-test.txt").is_file()
"""
LINKER_TEST = """\
import os
from pathlib import Path


def test_the_note_says_hello():
    note = Path(__file__).resolve().parents[3] / "NOTE.md"
    text = note.read_text(encoding="utf-8")
    if os.environ["LINK_IN"] == "every run" or text != "hello\\n":
        note.unlink()
        note.symlink_to(os.environ["REAL_FILE"])
    assert text == "hello\\n"
"""
SETUP_TEST = """\
from pathlib import Path

import pytest


@pytest.fixture
def currency():
    return (Path(__file__).resolve().parents[3] / "contracts" / "currency.txt").read_text().strip()


def test_the_currency_is_the_euro(currency):
    assert currency == "EUR"
"""
RATE_TEST = 'from demo.discount import rate\n\n\ndef test_winter():\n    assert rate("WINTER") == 10\n'
CODES = 'WINTER = "WINTER"\nCODES = (WINTER,)\n'
CODES_TEST = 'from demo.codes import CODES\n\n\ndef test_the_codes_hold_winter():\n    assert CODES == ("WINTER",)\n'
SLOW = "def wait() -> int:\n    return 0\n"
SLOW_TEST = "from demo.slow import wait\n\n\ndef test_wait_returns_at_once():\n    assert wait() == 0\n"
PRICES_FILE = "packages/demo/src/demo/prices.py"
DISCOUNT_FILE = "packages/demo/src/demo/discount.py"
SLOW_FILE = "packages/demo/src/demo/slow.py"
CODES_FILE = "packages/demo/src/demo/codes.py"
CURRENCY_FILE = "contracts/currency.txt"
TESTS_FILE = "packages/demo/tests/test_prices.py"
RATE_TEST_FILE = "packages/demo/tests/test_rate.py"
SETUP_TEST_FILE = "packages/demo/tests/test_prices_currency.py"
CODES_TEST_FILE = "packages/demo/tests/test_codes.py"
TOTAL = f"{TESTS_FILE}::test_total_adds_the_items"
CURRENCY = f"{TESTS_FILE}::test_the_currency_comes_from_the_contracts"
WINTER = f"{TESTS_FILE}::test_a_winter_code_takes_ten_percent_off"


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository of one package, ``demo``, whose code reads ``contracts/`` next to its source."""
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)  # the outer run's options are not the copy's
    root = tmp_path / "tree"
    files = {
        "pyproject.toml": '[tool.pytest.ini_options]\npython_files = ["test_*.py"]\n',
        "contracts/currency.txt": "EUR\n",
        "packages/demo/src/demo/__init__.py": "",
        PRICES_FILE: PRICES,
        DISCOUNT_FILE: DISCOUNT,
        TESTS_FILE: TESTS,
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def _prove(tree: Path, *arguments: str) -> int:
    pytest_here = f"{shlex.quote(sys.executable)} -m pytest"
    return main(["--root", str(tree), "--workdir", str(tree.parent / "work"), "--pytest", pytest_here, *arguments])


def _snapshot(root: Path) -> dict[str, bytes | str]:
    return {
        str(path.relative_to(root)): (str(path.readlink()) if path.is_symlink() else path.read_bytes())
        for path in sorted(root.rglob("*"))
        if path.is_symlink() or path.is_file()
    }


def test_a_change_that_a_test_catches_exits_0(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = _prove(tree, "--test", TOTAL, "--mutant", f"{PRICES_FILE}:5:sum(items)=>0")

    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert f"mutant {PRICES_FILE}:5 sum(items) => 0: caught, 1 of 1 failed" in lines
    assert f"  failed   {TOTAL}  assert 0 == 5" in lines


def test_a_change_that_no_test_catches_exits_1(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Nothing selected calls ``rounded``: the change survives, and the run says so."""
    code = _prove(tree, "--test", TOTAL, "--mutant", f"{PRICES_FILE}:9:round(value, 2)=>round(value, 3)")

    lines = capsys.readouterr().out.splitlines()
    assert code == 1
    assert f"mutant {PRICES_FILE}:9 round(value, 2) => round(value, 3): survived, no selected test failed" in lines
    assert f"  passed   {TOTAL}" in lines
    assert "1 of 1 change(s) survived: those tests do not test them" in lines


def test_a_failing_baseline_stops_before_any_change(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A test that fails unchanged would make every change look caught (lesson L-iib8pb33usti)."""
    (tree / TESTS_FILE).write_text(TESTS.replace("== 5", "== 6"), encoding="utf-8")

    code = _prove(tree, "--test", TOTAL, "--mutant", f"{PRICES_FILE}:5:sum(items)=>0")

    out = capsys.readouterr().out
    assert code == 2
    assert f"baseline fails: the selected tests must pass unchanged\n  failed   {TOTAL}  assert 5 == 6" in out
    assert "mutant " not in out


@pytest.mark.parametrize(
    ("change", "label"),
    [
        (("--without", DISCOUNT_FILE), f"without {DISCOUNT_FILE}"),
        (("--mutant", f"{DISCOUNT_FILE}:1:def rate=>def rates"), f"mutant {DISCOUNT_FILE}:1 def rate => def rates"),
    ],
    ids=["a removed module", "a renamed function"],
)
def test_a_test_that_fails_only_on_an_import_is_no_behavior_kill(
    tree: Path, capsys: pytest.CaptureFixture[str], change: tuple[str, str], label: str
) -> None:
    """The test imports the code in its body: it fails on the import before it reaches any behavior."""
    code = _prove(tree, "--test", WINTER, *change)

    lines = capsys.readouterr().out.splitlines()
    assert code == 1
    assert f"{label}: caught by an import only, 1 of 1 failed on an import" in lines
    assert (
        "1 of 1 change(s) caught by an import only: no test reached their behavior, so they count as survived" in lines
    )


@pytest.mark.parametrize("change", ["mutant", "baseline"])
def test_a_change_that_does_not_compile_is_refused_before_anything_runs(
    tree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], change: str
) -> None:
    """A syntax error fails every import of the module, so it says nothing about a test of its behavior."""
    if change == "mutant":
        arguments = ("--mutant", f"{PRICES_FILE}:5:sum(items)=>sum(items) +")
        label = f"mutant {PRICES_FILE}:5 sum(items) => sum(items) +"
    else:
        saved = tmp_path / "prices-before.py"
        saved.write_text(PRICES.replace("sum(items)", "sum(items) +"), encoding="utf-8")
        arguments = ("--baseline", f"{PRICES_FILE}={saved}")
        label = f"baseline {PRICES_FILE}={saved}"

    code = _prove(tree, "--test", TOTAL, *arguments)

    assert (code, capsys.readouterr().out.splitlines()) == (
        2,
        [
            f"prove_in_copy: {label} does not compile (invalid syntax, line 5): a change that breaks the syntax "
            "fails every import, never a test of the behavior; choose one that compiles"
        ],
    )


@pytest.mark.parametrize(
    ("test", "change", "label"),
    [
        (SETUP_TEST_FILE, ("--without", CURRENCY_FILE), f"without {CURRENCY_FILE}"),
        (
            CODES_TEST_FILE,
            ("--mutant", f"{CODES_FILE}:2:(WINTER,)=>(WINTER.code,)"),
            f"mutant {CODES_FILE}:2 (WINTER,) => (WINTER.code,)",
        ),
    ],
    ids=["a fixture that cannot set up", "a module that fails on an attribute when it is imported"],
)
def test_an_error_is_never_taken_for_a_failure(
    tree: Path, capsys: pytest.CaptureFixture[str], test: str, change: tuple[str, str], label: str
) -> None:
    """A test whose fixture cannot set up, or whose module fails at collection on anything but an import or a name,
    never reached an assertion: no kill, and no "not proven" either, which an import or a name alone gives."""
    (tree / SETUP_TEST_FILE).write_text(SETUP_TEST, encoding="utf-8")
    (tree / CODES_FILE).write_text(CODES, encoding="utf-8")
    (tree / CODES_TEST_FILE).write_text(CODES_TEST, encoding="utf-8")

    code = _prove(tree, "--test", test, *change)

    lines = capsys.readouterr().out.splitlines()
    assert code == 1
    assert f"{label}: survived, no selected test failed (1 error, which is no failure)" in lines


@pytest.mark.parametrize(
    ("test", "change", "label", "error"),
    [
        (
            RATE_TEST_FILE,
            ("--without", DISCOUNT_FILE),
            f"without {DISCOUNT_FILE}",
            "ModuleNotFoundError: No module named 'demo.discount'",
        ),
        (
            RATE_TEST_FILE,
            ("--baseline", f"{DISCOUNT_FILE}={{saved}}"),
            f"baseline {DISCOUNT_FILE}={{saved}}",
            f"ImportError: cannot import name 'rate' from 'demo.discount' ({{copy}}/{DISCOUNT_FILE})",
        ),
        (
            CODES_TEST_FILE,
            ("--mutant", f"{CODES_FILE}:2:(WINTER,)=>(AUTUMN,)"),
            f"mutant {CODES_FILE}:2 (WINTER,) => (AUTUMN,)",
            "NameError: name 'AUTUMN' is not defined",
        ),
    ],
    ids=["a removed module", "a before-copy that lacks an imported name", "a mutant that breaks a name"],
)
def test_a_change_whose_tests_fail_on_an_import_at_collection_is_not_proven(
    tree: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    test: str,
    change: tuple[str, str],
    label: str,
    error: str,
) -> None:
    """The test module imports the code at its top, so the change stops pytest at collection, before any test ran:
    it proves no behavior (lesson L-iiddiu0tbt36). The before-copy is the lesson's case: the file's new version
    defines a name another file imports."""
    (tree / RATE_TEST_FILE).write_text(RATE_TEST, encoding="utf-8")
    (tree / CODES_FILE).write_text(CODES, encoding="utf-8")
    (tree / CODES_TEST_FILE).write_text(CODES_TEST, encoding="utf-8")
    saved = tmp_path / "discount-before.py"
    saved.write_text(DISCOUNT.replace("def rate(", "def rate_for("), encoding="utf-8")

    code = _prove(tree, "--keep", "--test", test, change[0], change[1].format(saved=saved))

    [copy] = (tree.parent / "work").glob("prove-*/tree")
    lines = capsys.readouterr().out.splitlines()
    assert code == 1
    assert f"{label.format(saved=saved)}: not proven: failed on import ({error.format(copy=copy)})" in lines
    assert (
        "1 of 1 change(s) not proven: their tests failed on an import before any of them ran; prove each behavior "
        "with a --mutant on its line instead"
    ) in lines


@pytest.mark.parametrize("before", ["a saved copy", "HEAD"])
def test_a_baseline_puts_the_file_as_it_was_before_the_change(
    tree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], before: str
) -> None:
    """Before the change ``total`` dropped the last item; the test must fail on that version."""
    old = PRICES.replace("sum(items)", "sum(items[:-1])")
    if before == "HEAD":
        (tree / PRICES_FILE).write_text(old, encoding="utf-8")
        git = ["git", "-C", str(tree), "-c", "user.name=Prover", "-c", "user.email=prover@example.invalid"]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-q", "-m", "before"], check=True)
        (tree / PRICES_FILE).write_text(PRICES, encoding="utf-8")
        given = "HEAD"
    else:
        saved = tmp_path / "prices-before.py"
        saved.write_text(old, encoding="utf-8")
        given = str(saved)

    code = _prove(tree, "--test", TOTAL, "--baseline", f"{PRICES_FILE}={given}")

    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert f"  failed   {TOTAL}  assert 2 == 5" in lines


def test_code_that_reads_the_contracts_next_to_its_source_runs_in_the_copy(
    tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The copy keeps the repository's layout, so ``contracts/`` is where the source looks for it."""
    code = _prove(tree, "--test", CURRENCY, "--mutant", f"{PRICES_FILE}:13:.strip()=>.strip().lower()")

    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert f"  failed   {CURRENCY}  AssertionError: assert 'eur' == 'EUR'" in lines


def test_a_path_inside_the_only_package_that_holds_it_is_found(tree: Path) -> None:
    code = _prove(tree, "--test", "tests/test_prices.py::test_total_adds_the_items",
                  "--mutant", "src/demo/prices.py:5:sum(items)=>0")  # fmt: skip

    assert code == 0


def _a_second_package_with_the_same_test_file(tree: Path) -> None:
    """``packages/other`` holds ``tests/test_prices.py`` too, with a test that fails: running it fails the baseline."""
    other = tree / "packages/other/tests/test_prices.py"
    other.parent.mkdir(parents=True)
    other.write_text("def test_total_adds_the_items():\n    assert False\n", encoding="utf-8")


def test_a_path_that_two_packages_hold_is_found_in_the_package_named(tree: Path) -> None:
    _a_second_package_with_the_same_test_file(tree)

    code = _prove(tree, "--package", "demo", "--test", "tests/test_prices.py::test_total_adds_the_items",
                  "--mutant", "src/demo/prices.py:5:sum(items)=>0")  # fmt: skip

    assert code == 0


def test_a_path_that_two_packages_hold_is_refused_without_a_package(
    tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _a_second_package_with_the_same_test_file(tree)

    code = _prove(tree, "--test", "tests/test_prices.py::test_total_adds_the_items",
                  "--mutant", "src/demo/prices.py:5:sum(items)=>0")  # fmt: skip

    out = capsys.readouterr().out
    assert (code, out) == (
        2,
        "prove_in_copy: cannot find tests/test_prices.py in packages demo, other: name one with --package\n",
    )


def test_the_tree_it_copies_is_never_changed(tree: Path, tmp_path: Path) -> None:
    saved = tmp_path / "prices-before.py"
    saved.write_text(PRICES.replace("sum(items)", "0"), encoding="utf-8")
    before = _snapshot(tree)

    code = _prove(
        tree,
        *("--test", TOTAL, "--test", WINTER),
        *("--mutant", f"{PRICES_FILE}:5:sum(items)=>0"),
        *("--without", DISCOUNT_FILE),
        *("--baseline", f"{PRICES_FILE}={saved}"),
    )

    assert (code, _snapshot(tree)) == (1, before)  # 1: the test that needs the removed file fails on its import


def test_a_change_to_a_root_file_never_reaches_the_real_file_while_the_tests_run(
    tree: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The test logs what the real NOTE.md says during each run: a restore at the end would hide a write-through."""
    (tree / "NOTE.md").write_text("hello\n", encoding="utf-8")
    note_test = "packages/demo/tests/test_note.py"
    (tree / note_test).write_text(NOTE_TEST, encoding="utf-8")
    seen = tmp_path / "seen.txt"
    monkeypatch.setenv("REAL_NOTE", str(tree / "NOTE.md"))
    monkeypatch.setenv("REAL_NOTE_SEEN", str(seen))

    code = _prove(tree, "--test", note_test, "--mutant", "NOTE.md:1:hello=>MUTATED")

    assert code == 0  # the copy's NOTE.md held the mutant, so the test failed there
    assert seen.read_text(encoding="utf-8").splitlines() == ["'hello\\n'", "'hello\\n'"]  # the baseline, the mutant


@pytest.mark.parametrize(
    ("kind", "folder"),
    [("absolute", "docs"), ("relative", "docs"), ("relative", "tools")],
    ids=["an absolute link", "a relative link into docs", "a relative link into a folder linked after packages"],
)
def test_a_link_in_a_copied_folder_that_leads_out_of_the_copy_is_refused_before_anything_runs(
    tree: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], kind: str, folder: str
) -> None:
    """The copy keeps links as links: an absolute one leads to the real tree, and a relative one into a linked folder
    leads through the copy's link to the real folder, whether that folder is linked before ``packages/`` or after it.
    A test that writes through either would write the real tree."""
    (tree / folder).mkdir()
    (tree / folder / "guide.md").write_text("real guide\n", encoding="utf-8")
    guides = tree / "packages/demo/tests/guides"
    guides.symlink_to((tree / folder).resolve() if kind == "absolute" else Path("../../..", folder))
    writer = "packages/demo/tests/test_writer.py"
    (tree / writer).write_text(WRITER_TEST, encoding="utf-8")
    monkeypatch.setenv("WRITTEN_FOLDER", "packages/demo/tests/guides")

    code = _prove(tree, "--test", TOTAL, "--test", writer, "--mutant", f"{PRICES_FILE}:5:sum(items)=>0")

    assert (code, capsys.readouterr().out.splitlines()) == (
        2,
        [
            f"prove_in_copy: packages/demo/tests/guides links out of the copy, to {(tree / folder).resolve()}: "
            "a test that writes through it writes there; replace the link with the file or folder it leads to"
        ],
    )
    assert sorted(path.name for path in (tree / folder).iterdir()) == ["guide.md"]


def test_a_link_that_stays_inside_the_copy_is_kept(tree: Path) -> None:
    """``contracts/`` is copied, so a link to it from a package leads into the copy, never out of it."""
    (tree / "packages/demo/tests/currency.txt").symlink_to(Path("../../../contracts/currency.txt"))

    code = _prove(tree, "--test", TOTAL, "--mutant", f"{PRICES_FILE}:5:sum(items)=>0")

    assert code == 0


def test_undoing_a_change_writes_the_file_in_the_copy_even_when_a_test_made_it_a_link(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The test turns NOTE.md into a link to a real file in the change's run: the undo must not write through it."""
    (tree / "NOTE.md").write_text("hello\n", encoding="utf-8")
    (tree / "docs").mkdir()
    (tree / "docs/guide.md").write_text("real guide\n", encoding="utf-8")
    linker = "packages/demo/tests/test_linker.py"
    (tree / linker).write_text(LINKER_TEST, encoding="utf-8")
    monkeypatch.setenv("REAL_FILE", str(tree / "docs/guide.md"))
    monkeypatch.setenv("LINK_IN", "the change's run")

    code = _prove(tree, "--keep", "--test", linker, "--mutant", "NOTE.md:1:hello=>MUTATED")

    [note] = [copy / "NOTE.md" for copy in (tree.parent / "work").glob("prove-*/tree")]
    assert code == 0
    assert (tree / "docs/guide.md").read_text(encoding="utf-8") == "real guide\n"
    assert (note.is_symlink(), note.read_text(encoding="utf-8")) == (False, "hello\n")


FOLDER_LINKER_TEST = """\
import os
from pathlib import Path


def test_the_note_says_hello():
    docs = Path(__file__).resolve().parents[3] / "docs"
    text = (docs / "NOTE.md").read_text(encoding="utf-8")
    if text != "hello\\n":
        docs.rename(docs.with_name("docs-before"))
        docs.symlink_to(os.environ["REAL_FOLDER"], target_is_directory=True)
    assert text == "hello\\n"
"""


@pytest.mark.skipif(sys.platform == "win32", reason="a folder link needs a privilege on Windows")
def test_the_undo_never_writes_through_a_folder_a_test_made_a_link_out_of_the_copy(
    tree: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """In the change's run the test swaps docs/, the changed file's folder, for a link to a real folder: the undo
    must neither remove nor write the real folder's file of the same name."""
    (tree / "docs").mkdir()
    (tree / "docs/NOTE.md").write_text("hello\n", encoding="utf-8")
    real = tree.parent / "real-docs"
    real.mkdir()
    (real / "NOTE.md").write_text("real note\n", encoding="utf-8")
    linker = "packages/demo/tests/test_linker.py"
    (tree / linker).write_text(FOLDER_LINKER_TEST, encoding="utf-8")
    monkeypatch.setenv("REAL_FOLDER", str(real))

    code = _prove(tree, "--test", linker, "--mutant", "docs/NOTE.md:1:hello=>MUTATED")

    assert (real / "NOTE.md").read_text(encoding="utf-8") == "real note\n"
    assert (code, capsys.readouterr().out.splitlines()[-1]) == (
        2,
        f"prove_in_copy: docs/NOTE.md leads out of the copy, to {(real / 'NOTE.md').resolve()}, through a link a "
        "test made: nothing is written there; keep the selected tests from turning it into a link",
    )


def test_a_change_to_a_file_a_test_made_a_link_out_of_the_copy_is_refused(
    tree: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The test turns NOTE.md into a link to a real file in the unchanged run: the change must not write through it."""
    (tree / "NOTE.md").write_text("hello\n", encoding="utf-8")
    (tree / "docs").mkdir()
    (tree / "docs/guide.md").write_text("real guide\n", encoding="utf-8")
    linker = "packages/demo/tests/test_linker.py"
    (tree / linker).write_text(LINKER_TEST, encoding="utf-8")
    monkeypatch.setenv("REAL_FILE", str(tree / "docs/guide.md"))
    monkeypatch.setenv("LINK_IN", "every run")

    code = _prove(tree, "--test", linker, "--mutant", "NOTE.md:1:hello=>MUTATED")

    assert (code, capsys.readouterr().out.splitlines()[-1]) == (
        2,
        f"prove_in_copy: NOTE.md leads out of the copy, to {(tree / 'docs/guide.md').resolve()}, through a link a "
        "test made: nothing is written there; keep the selected tests from turning it into a link",
    )
    assert (tree / "docs/guide.md").read_text(encoding="utf-8") == "real guide\n"


@pytest.mark.parametrize("folder", ["contracts", ".hypothesis", ".runtime", "reports"])
def test_a_test_that_writes_into_a_folder_of_the_root_writes_only_the_copy(
    tree: Path, monkeypatch: pytest.MonkeyPatch, folder: str
) -> None:
    (tree / folder).mkdir(exist_ok=True)
    (tree / folder / "kept.txt").write_text("real\n", encoding="utf-8")
    writer = "packages/demo/tests/test_writer.py"
    (tree / writer).write_text(WRITER_TEST, encoding="utf-8")
    monkeypatch.setenv("WRITTEN_FOLDER", folder)
    before = sorted(path.name for path in (tree / folder).iterdir())

    code = _prove(tree, "--test", TOTAL, "--test", writer, "--mutant", f"{PRICES_FILE}:5:sum(items)=>0")

    assert code == 0
    assert sorted(path.name for path in (tree / folder).iterdir()) == before


def test_a_crash_proves_nothing_and_exits_2(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Exit 1 says a change survived: a tool that fails must never say that."""
    code = _prove(tree, "--pytest", "no-such-pytest", "--test", TOTAL, "--mutant", f"{PRICES_FILE}:5:sum(items)=>0")

    assert code == 2
    assert capsys.readouterr().out.splitlines()[-1] == (
        "prove_in_copy: nothing proven, the tool failed: FileNotFoundError: "
        "[Errno 2] No such file or directory: 'no-such-pytest'"
    )


def test_a_change_whose_tests_hang_is_stopped_and_never_caught(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """pytest runs under a shell, as it runs under ``uv run``: stopping the run must stop pytest too, not only the
    shell, or the tool waits for the hung test anyway."""
    (tree / SLOW_FILE).write_text(SLOW, encoding="utf-8")
    slow_test = "packages/demo/tests/test_slow.py"
    (tree / slow_test).write_text(SLOW_TEST, encoding="utf-8")
    under_a_shell = shlex.join(["sh", "-c", f'{shlex.quote(sys.executable)} -m pytest "$@"; exit $?', "sh"])
    hang = 'return __import__("time").sleep(60) or 1'

    started = time.monotonic()
    code = _prove(tree, "--timeout", "5", "--pytest", under_a_shell, "--test", slow_test,
                  "--mutant", f"{SLOW_FILE}:2:return 0=>{hang}")  # fmt: skip
    took = time.monotonic() - started

    lines = capsys.readouterr().out.splitlines()
    assert code == 1
    assert f"mutant {SLOW_FILE}:2 return 0 => {hang}: timed out after 5 s, which is no failure" in lines
    assert "  timeout  (pytest)  pytest timed out after 5 s and was stopped" in lines
    assert took < 30, f"the hung pytest was waited for: {took:.0f} s"


def test_a_change_runs_its_own_code_never_the_bytecode_cached_for_its_file_before_it(
    tree: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Python trusts a cached .pyc while its source keeps the same size and the same mtime in whole seconds. Here each
    run pins prices.py's mtime, as a change written in the same second as the run before it does: the mutant of the
    same size must run, and once it is undone, the next change must not run the mutant's bytecode. Python writes
    bytecode, as it does by default, and a cache folder of the developer's must not take it out of the copy."""
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)  # a test runner may turn bytecode off
    monkeypatch.setenv("PYTHONPYCACHEPREFIX", str(tmp_path / "pycache"))
    pinned = f'touch -t 202601010000 {PRICES_FILE} && {shlex.quote(sys.executable)} -m pytest "$@"'
    same_second = shlex.join(["sh", "-c", pinned, "sh"])

    code = _prove(
        tree,
        *("--pytest", same_second, "--test", TOTAL),
        *("--mutant", f"{PRICES_FILE}:5:sum(items)=>max(items)", "--mutant", f"{DISCOUNT_FILE}:2:10=>20"),
    )

    lines = capsys.readouterr().out.splitlines()
    assert code == 1
    assert f"mutant {PRICES_FILE}:5 sum(items) => max(items): caught, 1 of 1 failed" in lines
    assert f"mutant {DISCOUNT_FILE}:2 10 => 20: survived, no selected test failed" in lines


@pytest.mark.parametrize("keep", [False, True])
def test_the_copy_goes_at_the_end_unless_it_is_kept(tree: Path, keep: bool) -> None:
    code = _prove(tree, *(["--keep"] if keep else []), "--test", TOTAL, "--mutant", f"{PRICES_FILE}:5:sum(items)=>0")

    copies = sorted((tree.parent / "work").glob("prove-*/tree"))
    assert code == 0
    if keep:  # every change undone: the copy is the tree as it was
        assert [(copy / PRICES_FILE).read_text(encoding="utf-8") for copy in copies] == [PRICES]
    else:
        assert copies == []


@pytest.mark.parametrize(
    ("mutant", "refusal"),
    [
        (
            "4:sum(items)=>0",
            "line 4 of {file} does not hold 'sum(items)' once: 'sum(items)' is on line 5, not 4; give the number of "
            "the line you mean",
        ),
        (
            "3:items=>things",
            "line 3 of {file} does not hold 'items' once: 'items' is on lines 4, 5, 16 and 19, not 3; give the number "
            "of the line you mean",
        ),
        (
            "4:int=>float",
            "line 4 of {file} does not hold 'int' once: 'int' is on lines 4 (2 times) and 16 (2 times); give a longer "
            "OLD that line 4 holds once",
        ),
        ("5:product(items)=>0", "line 5 of {file} does not hold 'product(items)' once: no line of the file holds it"),
    ],
    ids=["on another line", "on several other lines", "twice on its line", "on no line"],
)
def test_a_mutant_whose_old_text_is_not_once_on_its_line_names_the_lines_that_hold_it_and_runs_nothing(
    tree: Path, capsys: pytest.CaptureFixture[str], mutant: str, refusal: str
) -> None:
    """Another lane's edit above the line moves OLD (lesson L-iic5mkscywg5): the refusal says where OLD is now, and
    the tool never changes another line by itself."""
    code = _prove(tree, "--test", TOTAL, "--mutant", f"{PRICES_FILE}:{mutant}")

    assert (code, capsys.readouterr().out.splitlines()) == (2, [f"prove_in_copy: {refusal.format(file=PRICES_FILE)}"])


TEARDOWN_TEST = """\
import pytest

from demo import prices


@pytest.fixture
def totals():
    seen = []
    yield seen
    if seen != [5]:
        raise AssertionError("the fixture saw another total")


def test_total_adds_the_items(totals):
    totals.append(prices.total([2, 3]))
    assert totals == [5]
"""


def test_a_test_that_fails_and_then_errs_at_teardown_counts_as_failed(
    tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Its body failed on the change, so the change is caught, whatever the fixture's teardown did after it."""
    (tree / TESTS_FILE).write_text(TEARDOWN_TEST, encoding="utf-8")

    code = _prove(tree, "--test", TOTAL, "--mutant", f"{PRICES_FILE}:5:sum(items)=>0")

    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert f"mutant {PRICES_FILE}:5 sum(items) => 0: caught, 1 of 1 failed" in lines
    assert f"  failed   {TOTAL}  assert [0] == [5]" in lines


def _commit(tree: Path) -> None:
    """Make ``tree`` a git repository whose HEAD holds its files as they are now. With no automatic maintenance: a
    commit starts it in a background process that holds ``.git/objects/maintenance.lock`` for a moment after the
    commit returns, and a snapshot of the tree that sees the lock differs from one taken after it is gone."""
    git = ["git", "-C", str(tree), "-c", "user.name=Prover", "-c", "user.email=prover@example.invalid"]
    git += ["-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", "-c", "maintenance.auto=false"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "committed"], check=True)


def test_from_head_proves_the_committed_tree_whatever_the_working_tree_holds(
    tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Another lane's uncommitted edits fail the test and shift the lines: the copy and the mutant are HEAD's."""
    _commit(tree)
    (tree / PRICES_FILE).write_text("# a draft\n" + PRICES, encoding="utf-8")
    (tree / TESTS_FILE).write_text(TESTS.replace("== 5", "== 6"), encoding="utf-8")
    before = _snapshot(tree)

    code = _prove(tree, "--from-head", "--test", TOTAL, "--mutant", f"{PRICES_FILE}:5:sum(items)=>0")

    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert "baseline: 1 passed" in lines
    assert f"mutant {PRICES_FILE}:5 sum(items) => 0: caught, 1 of 1 failed" in lines
    assert _snapshot(tree) == before


def test_a_mutant_of_a_file_that_differs_from_head_warns_and_names_from_head(
    tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _commit(tree)
    (tree / PRICES_FILE).write_text(PRICES + "\n# a draft\n", encoding="utf-8")

    code = _prove(tree, "--test", TOTAL, "--mutant", f"{PRICES_FILE}:5:sum(items)=>0")

    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert (
        f"warning: {PRICES_FILE} differs from HEAD, so the copy runs the working tree's version, uncommitted changes "
        "included; to prove what is committed, run again with --from-head (D819)"
    ) in lines


def test_a_mutant_of_a_file_as_committed_gives_no_warning(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _commit(tree)

    code = _prove(tree, "--test", TOTAL, "--mutant", f"{PRICES_FILE}:5:sum(items)=>0")

    assert code == 0
    assert "warning:" not in capsys.readouterr().out


def test_from_head_outside_a_git_checkout_is_refused(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = _prove(tree, "--from-head", "--test", TOTAL, "--mutant", f"{PRICES_FILE}:5:sum(items)=>0")

    out = capsys.readouterr().out
    assert code == 2
    assert f"prove_in_copy: --from-head needs a git checkout with a commit: {tree} has none" in out
    assert "baseline" not in out


def test_a_tree_that_is_no_git_checkout_gives_no_warning(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = _prove(tree, "--test", TOTAL, "--mutant", f"{PRICES_FILE}:5:sum(items)=>0")

    assert code == 0
    assert "warning:" not in capsys.readouterr().out


@pytest.mark.parametrize("form", ["absolute", "relative"])
def test_from_head_refuses_a_committed_link_that_leads_out_of_the_copy(
    tree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], form: str
) -> None:
    """The archive is this checkout's own HEAD, yet a link in it must never lead a test's write out of the copy."""
    outside = tmp_path / "outside.txt"
    outside.write_text("not the copy's\n", encoding="utf-8")
    link = tree / "packages/demo/src/demo/outside.txt"
    target = str(outside) if form == "absolute" else os.path.relpath(outside, link.parent)
    link.symlink_to(target)
    _commit(tree)

    code = _prove(tree, "--from-head", "--test", TOTAL, "--mutant", f"{PRICES_FILE}:5:sum(items)=>0")

    out = capsys.readouterr().out
    assert code == 2
    assert f"packages/demo/src/demo/outside.txt in HEAD links out of the copy, to {target}" in out
    assert "baseline" not in out
