# devkit: allow-stub-words (these tests feed the gate the markers it looks for)
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tools.ci_unfinished_work import Finding, is_scanned, main, scan, scan_text


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(root), *arguments], check=True, capture_output=True)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "--quiet")
    (tmp_path / ".gitignore").write_text("ignored/\n", encoding="utf-8")
    package = tmp_path / "packages" / "server" / "src"
    package.mkdir(parents=True)
    (package / "claims.py").write_text("def claim() -> int:\n    return 1\n", encoding="utf-8")
    _git(tmp_path, "add", "--all")
    return tmp_path


def test_a_todo_in_a_package_is_reported() -> None:
    found = scan_text("packages/server/src/claims.py", "x = 1\n# TODO: check the lease\n")

    assert found == [Finding("packages/server/src/claims.py", 2, "todo", "# TODO: check the lease")]


def test_a_todo_that_names_its_work_item_or_issue_is_allowed() -> None:
    text = "# TODO(T-ii8q3qgxekut): check the lease\n# FIXME #142: the lease\n"

    assert scan_text("packages/server/src/claims.py", text) == []


def test_raise_not_implemented_error_is_reported() -> None:
    text = "def release() -> None:\n    raise NotImplementedError\n"

    assert [finding.rule for finding in scan_text("packages/cli/src/hook.py", text)] == ["not-implemented"]


def test_an_abstract_hook_may_raise_not_implemented_error() -> None:
    text = (
        'class Port:\n    """An abstract port."""\n    def release(self) -> None:\n        raise NotImplementedError\n'
    )

    assert scan_text("packages/cli/src/hook.py", text) == []


def test_a_placeholder_comment_is_reported() -> None:
    text = "const a = 1;\n// placeholder until the API lands\n"

    assert [finding.line for finding in scan_text("console/projects/console/src/app.ts", text)] == [2]


def test_a_function_whose_body_is_only_an_ellipsis_is_reported() -> None:
    text = "def release() -> None:\n    ...\n"

    assert scan_text("packages/sdk/src/client.py", text) == [
        Finding("packages/sdk/src/client.py", 2, "empty-body", "def release() -> None:")
    ]


def test_a_protocol_method_may_have_an_ellipsis_body() -> None:
    text = "class Store(Protocol):\n    def get(self) -> int:\n        ...\n"

    assert scan_text("packages/sdk/src/client.py", text) == []


def test_a_file_that_defines_the_markers_is_not_scanned() -> None:
    assert scan_text("tools/rules.py", "# devkit: allow-stub-words\nRULE = 'TODO'\n") == []


@pytest.mark.parametrize(
    "path",
    [
        "packages/server/tests/unit/test_claims.py",
        "e2e/harness/world.py",
        "packages/server/tests/conftest.py",
        "console/projects/console/src/app.spec.ts",
        "docs/architecture/overview.md",
        "README.md",
        "console/node_modules/eslint/lib/api.js",
        "brand/exports/baton-symbol-color-128.png",
    ],
)
def test_tests_docs_dependencies_and_binaries_are_left_out(path: str) -> None:
    assert not is_scanned(path)


@pytest.mark.parametrize(
    "path",
    ["packages/server/src/baton_server/app.py", "tools/check_mcp_tools.py", "deploy/docker/Dockerfile", "ci.yml"],
)
def test_delivered_code_and_configuration_are_scanned(path: str) -> None:
    assert is_scanned(path)


def test_new_files_git_does_not_ignore_are_scanned_and_ignored_ones_are_not(repository: Path) -> None:
    (repository / "packages" / "server" / "src" / "leases.py").write_text("# FIXME: expiry\n", encoding="utf-8")
    (repository / "ignored").mkdir()
    (repository / "ignored" / "notes.py").write_text("# TODO: later\n", encoding="utf-8")

    assert scan(repository, []) == [Finding("packages/server/src/leases.py", 1, "todo", "# FIXME: expiry")]


def test_the_gate_fails_on_a_finding_and_passes_on_a_clean_tree(
    repository: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("tools.ci_unfinished_work.ROOT", repository)
    assert main([]) == 0

    (repository / "packages" / "server" / "src" / "claims.py").write_text("raise NotImplementedError\n", "utf-8")

    assert main([]) == 1
    assert "packages/server/src/claims.py:1: not-implemented" in capsys.readouterr().out
