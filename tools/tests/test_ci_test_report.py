from __future__ import annotations

from pathlib import Path

import pytest

from tools.ci_test_report import Failed, failures, main, markdown, node_id

REPORT = """\
<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" errors="1" failures="2" skipped="1" tests="5">
  <testcase classname="pkg.tests.test_claims" name="test_grant" time="0.01"/>
  <testcase classname="pkg.tests.test_claims" name="test_expiry[lease]" time="0.01">
    <failure message="AssertionError: assert 1 == 2 | lease">long trace</failure>
  </testcase>
  <testcase classname="pkg.tests.test_claims.TestRelease" name="test_release" time="0.01">
    <failure message="">
E   ValueError: the lease ended
    </failure>
  </testcase>
  <testcase classname="pkg.tests.test_claims" name="test_setup" time="0.01">
    <error message="failed on setup with &quot;KeyError&quot;">trace</error>
  </testcase>
  <testcase classname="pkg.tests.test_claims" name="test_later" time="0.0">
    <skipped message="not yet"/>
  </testcase>
</testsuite></testsuites>
"""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "pkg" / "tests").mkdir(parents=True)
    (tmp_path / "pkg" / "tests" / "test_claims.py").write_text("", encoding="utf-8")
    return tmp_path


def test_node_ids_name_the_module_file_and_the_class(root: Path) -> None:
    assert node_id("pkg.tests.test_claims", "test_grant", root) == "pkg/tests/test_claims.py::test_grant"
    assert node_id("pkg.tests.test_claims.TestRelease", "test_release", root) == (
        "pkg/tests/test_claims.py::TestRelease::test_release"
    )


def test_failures_and_errors_are_read_and_passes_and_skips_are_not(root: Path) -> None:
    report = root / "junit.xml"
    report.write_text(REPORT, encoding="utf-8")

    assert failures(report, root) == [
        Failed("pkg/tests/test_claims.py::test_expiry[lease]", "failure", "AssertionError: assert 1 == 2 \\| lease"),
        Failed("pkg/tests/test_claims.py::TestRelease::test_release", "failure", "E   ValueError: the lease ended"),
        Failed("pkg/tests/test_claims.py::test_setup", "error", 'failed on setup with "KeyError"'),
    ]


def test_the_summary_gives_the_command_that_runs_only_the_failed_tests() -> None:
    failed = [Failed("a/test_x.py::test_one[p q]", "failure", "boom"), Failed("a/test_x.py::test_two", "error", "")]

    text = markdown(failed, 2)

    assert "uv run --frozen pytest 'a/test_x.py::test_one[p q]' a/test_x.py::test_two\n" in text
    assert text.startswith("### 2 failed test(s)")


def test_a_report_without_failures_says_so(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "junit.xml").write_text(
        '<testsuites><testsuite><testcase classname="m" name="t"/></testsuite></testsuites>', encoding="utf-8"
    )

    assert main([str(tmp_path)]) == 0
    assert capsys.readouterr().out == "No test failed or errored in the 1 test report(s) of this job.\n"
