"""Write the failed tests of JUnit reports as Markdown, with the command that re-runs exactly those tests.

GitHub's "Re-run failed jobs" repeats a whole job. This names each test that failed or errored in the job's pytest
reports, with the first line of its message, and gives the one pytest command that runs only them, so they are
reproduced and fixed locally before the next push. The workflow runs it into the job summary when a job failed.

Usage: uv run python tools/ci_test_report.py REPORT_OR_FOLDER [...] >> "$GITHUB_STEP_SUMMARY"
"""

from __future__ import annotations

import shlex
import sys
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MESSAGE_LENGTH = 160


@dataclass(frozen=True)
class Failed:
    node_id: str
    outcome: str
    message: str


def node_id(classname: str, name: str, root: Path) -> str:
    """The pytest node id of a JUnit test case: the longest dotted prefix of ``classname`` that is a file under
    ``root`` is the module, and what follows it the class (pytest writes ``path/to/test_x.py::Class::name`` as
    ``path.to.test_x.Class`` and ``name``)."""
    parts = classname.split(".") if classname else []
    for end in range(len(parts), 0, -1):
        module = Path(*parts[:end]).with_suffix(".py")
        if (root / module).is_file():
            return "::".join([module.as_posix(), *parts[end:], name])
    return "::".join([*parts, name]) if parts else name


def _first_line(text: str) -> str:
    line = next((candidate.strip() for candidate in text.splitlines() if candidate.strip()), "")
    line = line.replace("|", "\\|").replace("`", "'")
    return line if len(line) <= MESSAGE_LENGTH else line[: MESSAGE_LENGTH - 1] + "…"


def failures(report: Path, root: Path) -> list[Failed]:
    """The failed and errored test cases of one JUnit XML report that pytest wrote."""
    # The report is one this job's own pytest run wrote, not outside input; Python's expat resolves no external
    # entity and stops entity expansion bombs.
    tree = ElementTree.parse(report)  # noqa: S314  # nosemgrep: python.lang.security.use-defused-xml-parse.use-defused-xml-parse
    found: list[Failed] = []
    for case in tree.iter("testcase"):
        for outcome in ("failure", "error"):
            element = case.find(outcome)
            if element is not None:
                message = element.get("message") or element.text or ""
                identifier = node_id(case.get("classname", ""), case.get("name", ""), root)
                found.append(Failed(identifier, outcome, _first_line(message)))
                break
    return found


def reports(arguments: list[str]) -> list[Path]:
    found: list[Path] = []
    for argument in arguments:
        path = Path(argument)
        found += sorted(path.rglob("*.xml")) if path.is_dir() else [path] if path.is_file() else []
    return found


def markdown(failed: list[Failed], report_count: int) -> str:
    if not failed:
        return f"No test failed or errored in the {report_count} test report(s) of this job.\n"
    rows = "\n".join(f"| `{case.node_id}` | {case.outcome} | {case.message} |" for case in failed)
    command = shlex.join(["uv", "run", "--frozen", "pytest", *dict.fromkeys(case.node_id for case in failed)])
    return (
        f"### {len(failed)} failed test(s)\n\n| Test | Outcome | Message |\n| --- | --- | --- |\n{rows}\n\n"
        f"Run only these locally:\n\n```bash\n{command}\n```\n"
    )


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    found = reports(arguments)
    failed = [case for report in found for case in failures(report, ROOT)]
    sys.stdout.write(markdown(failed, len(found)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
