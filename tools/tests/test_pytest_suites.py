from __future__ import annotations

from pathlib import Path

import pytest

from tools.pytest_suites import has_test_files, main

PATTERNS = ["test_*.py"]


def test_a_package_without_test_files_has_no_tests(tmp_path: Path) -> None:
    (tmp_path / "src/baton_protocol").mkdir(parents=True)
    (tmp_path / "src/baton_protocol/__init__.py").write_text("", encoding="utf-8")

    assert not has_test_files(tmp_path, PATTERNS)


def test_a_test_file_anywhere_in_the_package_counts(tmp_path: Path) -> None:
    (tmp_path / "tests/unit").mkdir(parents=True)
    (tmp_path / "tests/unit/test_paths.py").write_text("", encoding="utf-8")

    assert has_test_files(tmp_path, PATTERNS)


def test_test_files_of_installed_packages_do_not_count(tmp_path: Path) -> None:
    (tmp_path / ".venv/lib/site-packages/somepackage").mkdir(parents=True)
    (tmp_path / ".venv/lib/site-packages/somepackage/test_somepackage.py").write_text("", encoding="utf-8")

    assert not has_test_files(tmp_path, PATTERNS)


def test_a_missing_path_has_no_tests(tmp_path: Path) -> None:
    assert not has_test_files(tmp_path / "tests/property", PATTERNS)


def test_suites_without_tests_pass_and_are_named(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()

    assert main([str(empty), str(tmp_path / "missing")]) == 0
    assert f"{empty}: no tests yet, skipped" in capsys.readouterr().out


def test_a_suite_whose_test_files_collect_nothing_still_fails(tmp_path: Path) -> None:
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "test_nothing.py").write_text("VALUE = 1\n", encoding="utf-8")

    assert main([str(suite), "--", "-p", "no:cacheprovider", "-q"]) == pytest.ExitCode.NO_TESTS_COLLECTED
