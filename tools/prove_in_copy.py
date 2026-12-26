"""Prove that tests can fail: run them in a copy of the repository, unchanged, then once per change to the code.

``dev test prove`` compares with git, so it finds no test in a tree whose files are not committed yet. This command
needs no git. It builds a copy in the repository's own layout, one top-level entry at a time:

- copied: ``packages/``, ``contracts/``, ``pyproject.toml``, ``uv.lock``, ``conftest.py``, ``.python-version``, and
  every top-level folder or file that a test or a change names; a link inside them that leads out of the copy, such
  as an absolute one or a relative one into ``docs/``, is refused before anything runs;
- left out: ``.git``, the environments (``.venv``, ``node_modules``), the caches, and ``.hypothesis``, ``.runtime``
  and ``reports``, which tests write;
- linked: every other top-level entry (``docs/``, ``console/``, ``README.md`` …). Tests must only read them: a test
  that writes through a link writes the real tree.

With ``--from-head`` the copy is instead the tree of the ``HEAD`` commit (``git archive``), whole, and each change
starts from ``HEAD``'s version of its file: what a reviewer proves is what is committed, never the uncommitted edits
other lanes make in the same tree (D819). Without it, a mutant of a file that differs from ``HEAD`` warns, naming
``--from-head``; a lane keeps the working tree to prove the tests it has not committed yet.

It runs the selected tests in the copy with ``uv run --frozen pytest``, which gives the copy its own environment, and
the copy's ``packages/*/src`` first on ``PYTHONPATH``; then again once per change:

- ``--without FILE``: the copy lacks FILE, a new file of the change.
- ``--baseline FILE=SAVED``: the copy holds the before-copy of FILE that the lane saved; ``FILE=HEAD`` takes git's.
- ``--mutant FILE:LINE:OLD=>NEW``: OLD, which line LINE of FILE holds once, becomes NEW. When the line does not hold
  it once, as after an edit above it, nothing runs: the refusal names every line that holds OLD and changes none
  of them (lesson L-iic5mkscywg5).

The selected tests must all pass unchanged, or it stops with "baseline fails": a test that fails anyway makes every
change look caught, and a skipped one never runs, so it stops for a skip too. A change is caught when at least one
selected test fails on an assertion or an exception in its body; an error in collection or setup never reached the
test, so it is no failure (lesson L-iib8pb33usti), and a test whose body failed counts as failed whatever its teardown
did after it (lesson L-iie1uigs29w6).
A failure on a ``SyntaxError`` or an ``ImportError`` (``ModuleNotFoundError`` too) is "caught by an import only": the
test never reached the behavior, so it counts as survived. A collection that fails on an ``ImportError`` or a
``NameError`` stops pytest before any test runs, as when a before-copy lacks a name another changed file imports:
the change is "not proven: failed on import" (lesson L-iiddiu0tbt36). A ``.py`` change that does not compile is
refused before anything runs, and a run that takes longer than ``--timeout`` is stopped and counts as an error, never
as caught.
Every change is written only inside the copy, and undone after its run as a file of the copy, even when a test made
it a link; a change whose file a test turned into a link out of the copy is refused. What Python and pytest cached of
the file is removed after the change is written and after it is undone: a cached .pyc is trusted while the size and
the mtime in whole seconds match, so a change of the same size would otherwise run another version's code. The copy
is removed at the end unless ``--keep``.

Usage: uv run python tools/prove_in_copy.py --test <file or node id> [--test …]
           [--without FILE] [--baseline FILE=SAVED|HEAD] [--mutant FILE:LINE:OLD=>NEW] [--package NAME]
           [--from-head] [--workdir DIR] [--keep] [--timeout SECONDS] [--pytest COMMAND] [--root DIR]

Paths are the repository's (``packages/cli/src/…``), or the package's (``src/…``, ``tests/…``) with ``--package`` or
when only one package holds them. Pass ``--workdir`` your lane's scratch folder; without it the copy goes to the
system's temporary folder. ``--pytest`` replaces ``uv run --frozen pytest``, the command run in the copy.

Exit codes: 0 every change is caught by a failure of a test of its behavior; 1 a change survives, times out, is
caught by an import only, or is not proven because its tests failed on an import; 2 nothing is proven (the baseline
fails, no test ran, a link leads out of the copy, a change cannot be made, or the tool failed).
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import traceback
import warnings
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO, Any, cast

ROOT = Path(__file__).resolve().parents[1]
PYTEST = "uv run --frozen pytest"
TIMEOUT = 600
"""Seconds one pytest run may take before it is stopped: integration tests start PostgreSQL first."""
COPIED = frozenset({"packages", "contracts", "pyproject.toml", "uv.lock", "conftest.py", ".python-version"})
"""Top-level entries the copy holds itself: the code, what it reads next to its source, and the files pytest and uv
read from the copy's own root."""
LEFT_OUT = frozenset({
    ".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".grimp_cache",
    ".import_linter_cache", ".hypothesis", ".runtime", "reports",
})  # fmt: skip
"""Never in the copy: git's own folder (a copy is no checkout), the environment (the copy syncs its own), the caches,
and the folders tests write (Hypothesis's examples, runtime state, test reports), which the copy makes its own."""
SKIPPED_INSIDE = shutil.ignore_patterns(
    "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".hypothesis", ".venv", "node_modules", "*.egg-info"
)
REPORT = "PROVE_IN_COPY_REPORT"
PLUGIN_NAME = "prove_in_copy_report"
PLUGIN = '''"""Each test's outcome as one JSON line in the file PROVE_IN_COPY_REPORT names (tools/prove_in_copy.py)."""

import json
import os

import pytest


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    excinfo = call.excinfo
    report.prove_in_copy_import = excinfo is not None and excinfo.errisinstance((SyntaxError, ImportError))
    return report


def _line(report):
    if not report.failed:
        return ""
    crash = getattr(report.longrepr, "reprcrash", None)
    lines = [line.strip() for line in str(crash.message if crash else report.longrepr).splitlines() if line.strip()]
    if not lines:
        return ""
    if crash:
        return lines[0]
    last = lines[-1]
    return last[1:].strip() if last.startswith("E ") else last


def _write(nodeid, when, outcome, line, on_import):
    record = {"nodeid": nodeid, "when": when, "outcome": outcome, "line": line, "import": on_import}
    with open(os.environ["PROVE_IN_COPY_REPORT"], "a", encoding="utf-8") as report:
        report.write(json.dumps(record) + "\\n")


def pytest_runtest_logreport(report):
    if report.when == "call" or not report.passed:
        on_import = bool(getattr(report, "prove_in_copy_import", False))
        _write(report.nodeid, report.when, report.outcome, _line(report), on_import)


def pytest_exception_interact(node, call, report):
    if report.when == "collect":  # pytest raises a CollectError from an ImportError; a NameError comes as itself
        error = call.excinfo.value
        raised = (error, error.__cause__)
        report.prove_in_copy_import = any(isinstance(each, (ImportError, NameError)) for each in raised)


def pytest_collectreport(report):
    if report.failed:
        _write(report.nodeid, "collect", "failed", _line(report), bool(getattr(report, "prove_in_copy_import", False)))
'''
RANK = {"passed": 0, "skipped": 1, "failed": 2, "error": 3, "timeout": 4}


class ProveError(Exception):
    """Nothing can be proven; the message says why and what to give instead."""


@dataclass(frozen=True, slots=True)
class Change:
    """One run's change: the file at ``path`` (POSIX, from the root) holds ``content``, or is not there when None."""

    label: str
    path: str
    content: bytes | None


@dataclass(frozen=True, slots=True)
class Result:
    nodeid: str
    outcome: str  # passed, failed, error, skipped, or timeout for a run that was stopped
    line: str  # the first line of the assertion or the exception, for a test that did not pass
    on_import: bool = False  # it failed on a SyntaxError or an ImportError, before any behavior


def main(argv: Sequence[str] | None = None) -> int:
    options = _parser().parse_args(argv)
    try:
        return _prove(options)
    except ProveError as error:
        print(f"prove_in_copy: {error}")
        return 2
    except Exception as error:  # a failure of the tool proves nothing: never 1, which says a change survived
        traceback.print_exc()
        print(f"prove_in_copy: nothing proven, the tool failed: {type(error).__name__}: {error}")
        return 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tools/prove_in_copy.py",
        description="Run tests in a copy of the repository, unchanged and once per change, and say whether each "
        "change makes a selected test fail.",
    )
    parser.add_argument("--test", action="append", required=True, metavar="TEST", help="a test file or node id")
    parser.add_argument("--without", action="append", default=[], metavar="FILE", help="the copy lacks FILE")
    parser.add_argument(
        "--baseline", action="append", default=[], metavar="FILE=SAVED", help="FILE as it was: a before-copy, or HEAD"
    )
    parser.add_argument(
        "--mutant", action="append", default=[], metavar="FILE:LINE:OLD=>NEW", help="OLD on line LINE becomes NEW"
    )
    parser.add_argument("--package", help="the package that package-relative paths are in, such as cli or server")
    parser.add_argument(
        "--from-head",
        action="store_true",
        help="build the copy from the HEAD commit, not the working tree, and change HEAD's version of each file",
    )
    parser.add_argument("--workdir", help="where the copy goes: your lane's scratch folder")
    parser.add_argument("--keep", action="store_true", help="keep the copy at the end")
    parser.add_argument(
        "--timeout",
        type=_seconds,
        default=TIMEOUT,
        metavar="SECONDS",
        help=f"stop a pytest run after SECONDS ({TIMEOUT}); a stopped run is an error, never a catch",
    )
    parser.add_argument("--pytest", default=PYTEST, help=f"the command that runs pytest in the copy ({PYTEST})")
    parser.add_argument("--root", default=str(ROOT), help="the repository to copy (this one)")
    return parser


def _seconds(given: str) -> int:
    if not given.isdigit() or int(given) < 1:
        raise argparse.ArgumentTypeError(f"{given!r} is no whole number of seconds above 0")
    return int(given)


def _prove(options: argparse.Namespace) -> int:
    root = Path(options.root).resolve()
    packages = sorted(path.name for path in (root / "packages").iterdir() if path.is_dir())
    if options.package is not None and options.package not in packages:
        raise ProveError(f"no package {options.package}: there are {', '.join(packages)}")
    find = _Finder(root, packages, options.package)
    tests = [find.test(given) for given in options.test]
    if options.from_head and not _has_head(root):
        raise ProveError(f"--from-head needs a git checkout with a commit: {root} has none")
    changes = [
        *(_without(find.file(given)) for given in options.without),
        *(_baseline(root, find, given) for given in options.baseline),
        *(_mutant(root, find, given, from_head=options.from_head) for given in options.mutant),
    ]
    if not changes:
        raise ProveError("give at least one change: --without, --baseline or --mutant")
    workdir = Path(options.workdir).resolve() if options.workdir else Path(tempfile.gettempdir())
    workdir.mkdir(parents=True, exist_ok=True)
    session = Path(tempfile.mkdtemp(prefix="prove-", dir=workdir))
    copy = session / "tree"
    try:
        if options.from_head:
            _build_from_head(root, copy)
        else:
            _build(root, copy, {_top(test.split("::")[0]) for test in tests} | {_top(c.path) for c in changes})
        runner = _Runner(shlex.split(options.pytest), copy, session, packages, tests, options.timeout)
        print(f"prove_in_copy: {len(tests)} test target(s), {len(changes)} change(s), the copy in {copy}")
        return _verdict(runner, changes, copy)
    finally:
        if options.keep:
            print(f"the copy stays in {copy}")
        else:
            shutil.rmtree(session, ignore_errors=True)


def _verdict(runner: _Runner, changes: list[Change], copy: Path) -> int:
    for change in changes:  # every change can be made, before the first run
        _inside(copy, change)
    baseline = runner.run("baseline")
    if not baseline or any(result.outcome != "passed" for result in baseline):
        print("baseline fails: the selected tests must pass unchanged")
        _rows(baseline or [Result("(pytest)", "error", runner.last_words)])
        return 2
    print(f"baseline: {len(baseline)} passed")
    survived: list[str] = []
    timed_out: list[str] = []
    on_import: list[str] = []
    not_proven: list[str] = []
    for change in changes:
        target = _inside(copy, change)
        before = target.read_bytes()
        try:
            if change.content is None:
                target.unlink()
            else:
                target.write_bytes(change.content)
            _forget_bytecode(copy, target)
            results = runner.run(change.label) or [Result("(pytest)", "error", runner.last_words)]
        finally:
            _undo(copy, change, target, before)
            _forget_bytecode(copy, target)
        failed = [result for result in results if result.outcome == "failed"]
        errors = sum(result.outcome == "error" for result in results)
        imports = [result for result in results if result.outcome == "error" and result.on_import]
        if any(result.outcome == "timeout" for result in results):
            timed_out.append(change.label)
            print(f"{change.label}: timed out after {runner.timeout} s, which is no failure")
        elif failed and all(result.on_import for result in failed):
            on_import.append(change.label)
            print(f"{change.label}: caught by an import only, {len(failed)} of {len(results)} failed on an import")
        elif failed:
            print(f"{change.label}: caught, {len(failed)} of {len(results)} failed")
        elif imports:  # pytest stopped at collection: no test ran (lesson L-iiddiu0tbt36)
            not_proven.append(change.label)
            print(f"{change.label}: not proven: failed on import ({imports[0].line})")
        else:
            survived.append(change.label)
            noted = f" ({errors} error, which is no failure)" if errors == 1 else ""
            noted = f" ({errors} errors, which are no failure)" if errors > 1 else noted
            print(f"{change.label}: survived, no selected test failed{noted}")
        _rows(results)
    if survived:
        print(f"{len(survived)} of {len(changes)} change(s) survived: those tests do not test them")
    if timed_out:
        print(
            f"{len(timed_out)} of {len(changes)} change(s) timed out: give --timeout more seconds, or choose a change "
            "that does not make the code hang"
        )
    if on_import:
        print(
            f"{len(on_import)} of {len(changes)} change(s) caught by an import only: no test reached their behavior, "
            "so they count as survived"
        )
    if not_proven:
        print(
            f"{len(not_proven)} of {len(changes)} change(s) not proven: their tests failed on an import before any of "
            "them ran; prove each behavior with a --mutant on its line instead"
        )
    if survived or timed_out or on_import or not_proven:
        return 1
    print(f"every change was caught: {len(changes)} of {len(changes)}")
    return 0


def _inside(copy: Path, change: Change) -> Path:
    """The file of ``change`` in the copy; refused when a link leads it out of the copy, into a real file. The copy
    holds no such link when it is built (:func:`_links_out`), so only a test can have made one."""
    target = copy / change.path
    resolved = target.resolve()
    if not resolved.is_relative_to(copy.resolve()):
        raise _leads_out(change, resolved)
    return target


def _undo(copy: Path, change: Change, target: Path, before: bytes) -> None:
    """Put the file of ``change`` back as it was, in the copy only. A test may have made the file a link, which the
    undo replaces with the file; or its folder a link out of the copy, through which the undo removes and writes
    nothing."""
    if not target.parent.resolve().is_relative_to(copy.resolve()):
        raise _leads_out(change, target.resolve())
    target.unlink(missing_ok=True)
    target.write_bytes(before)


def _forget_bytecode(copy: Path, target: Path) -> None:
    """Remove what Python and pytest cached of ``target`` in the copy. They trust a cached .pyc while the source keeps
    its size and its mtime in whole seconds, so a change of the same size written in the same second as the run before
    it would run the code that run cached: the file as it was, or the change before it once undone."""
    cache = target.parent / "__pycache__"
    if cache.resolve().is_relative_to(copy.resolve()):  # never through a link out of the copy
        for cached in cache.glob("*.pyc"):
            if cached.name.startswith(f"{target.stem}."):  # prices.cpython-313.pyc, prices.cpython-313-pytest-9.2.0.pyc
                cached.unlink(missing_ok=True)


def _leads_out(change: Change, resolved: Path) -> ProveError:
    return ProveError(
        f"{change.path} leads out of the copy, to {resolved}, through a link a test made: nothing is written there; "
        "keep the selected tests from turning it into a link"
    )


def _rows(results: list[Result]) -> None:
    for result in results:
        print(f"  {result.outcome:<8} {result.nodeid}" + (f"  {result.line}" if result.line else ""))


# Paths ----------------------------------------------------------------------------------------------------------


class _Finder:
    """Paths as given (the repository's, or a package's) as POSIX paths from the root."""

    def __init__(self, root: Path, packages: list[str], package: str | None) -> None:
        self.root = root
        self.packages = packages
        self.package = package

    def test(self, given: str) -> str:
        path, separator, rest = given.partition("::")
        return self.file(path) + separator + rest

    def file(self, given: str) -> str:
        path = Path(given)
        if path.is_absolute():
            try:
                path = path.resolve().relative_to(self.root)
            except ValueError:
                raise ProveError(f"{given} is not in {self.root}") from None
        relative = PurePosixPath(path.as_posix())
        if ".." in relative.parts:
            raise ProveError(f"{given} leaves the repository")
        if self.package is not None:
            inside = PurePosixPath("packages", self.package, relative)
            if (self.root / inside).exists():
                return inside.as_posix()
        if (self.root / relative).exists():
            return relative.as_posix()
        found = [name for name in self.packages if (self.root / "packages" / name / relative).exists()]
        if len(found) == 1:
            return PurePosixPath("packages", found[0], relative).as_posix()
        where = f"in packages {', '.join(found)}: name one with --package" if found else "anywhere"
        raise ProveError(f"cannot find {given} {where}")


def _top(path: str) -> str:
    return PurePosixPath(path).parts[0]


# Changes --------------------------------------------------------------------------------------------------------


def _without(path: str) -> Change:
    return Change(f"without {path}", path, None)


def _baseline(root: Path, find: _Finder, given: str) -> Change:
    name, separator, saved = given.partition("=")
    if not separator or not saved:
        raise ProveError(f"--baseline {given}: write FILE=SAVED, or FILE=HEAD for git's version")
    path = find.file(name)
    if saved == "HEAD":
        committed = _committed(root, path)
        if committed is None:
            raise ProveError(f"{path} is not in HEAD: save its before-copy and pass --baseline {path}=<that file>")
        return _compiled(Change(f"baseline {path}=HEAD", path, committed))
    before = Path(saved).expanduser()
    if not before.is_file():
        raise ProveError(f"--baseline {given}: {saved} is no file")
    return _compiled(Change(f"baseline {path}={saved}", path, before.read_bytes()))


def _mutant(root: Path, find: _Finder, given: str, *, from_head: bool = False) -> Change:
    name, _, rest = given.partition(":")
    number, _, edit = rest.partition(":")
    old, arrow, new = edit.partition("=>")
    if not number.isdigit() or int(number) < 1 or not arrow or not old:
        raise ProveError(f"--mutant {given}: write FILE:LINE:OLD=>NEW, with OLD on line LINE")
    path = find.file(name)
    committed = _committed(root, path)
    if from_head:
        if committed is None:
            raise ProveError(f"{path} is not in HEAD: commit it, or prove it without --from-head")
        text = committed
    else:
        text = (root / path).read_bytes()
        if committed != text and _has_head(root):
            print(
                f"warning: {path} differs from HEAD, so the copy runs the working tree's version, uncommitted "
                "changes included; to prove what is committed, run again with --from-head (D819)"
            )
    lines = text.decode("utf-8").splitlines(keepends=True)
    index = int(number) - 1
    if index >= len(lines) or lines[index].count(old) != 1:
        raise ProveError(f"line {number} of {path} does not hold {old!r} once: {_where(old, lines, int(number))}")
    lines[index] = lines[index].replace(old, new)
    return _compiled(Change(f"mutant {path}:{number} {old} => {new}", path, "".join(lines).encode("utf-8")))


def _where(old: str, lines: list[str], number: int) -> str:
    """Every line of ``lines`` that holds ``old``, for a mutant that line ``number`` does not hold once: an edit above
    the line moves it (lesson L-iic5mkscywg5). It names them and changes none: which one is meant is the caller's."""
    holding = {at: line.count(old) for at, line in enumerate(lines, start=1) if old in line}
    if not holding:
        return "no line of the file holds it"
    named = [f"{at} ({count} times)" if count > 1 else str(at) for at, count in holding.items()]
    where = f"line {named[0]}" if len(named) == 1 else f"lines {', '.join(named[:-1])} and {named[-1]}"
    if number in holding:  # it holds it more than once
        return f"{old!r} is on {where}; give a longer OLD that line {number} holds once"
    return f"{old!r} is on {where}, not {number}; give the number of the line you mean"


def _has_head(root: Path) -> bool:
    """Whether ``root`` is a git checkout with a commit."""
    return _git(root, "rev-parse", "--verify", "--quiet", "HEAD") is not None


def _committed(root: Path, path: str) -> bytes | None:
    """``path`` as the HEAD commit holds it, or None when it holds none (or ``root`` is no git checkout)."""
    return _git(root, "show", f"HEAD:{path}")


def _git(root: Path, *arguments: str) -> bytes | None:
    try:
        shown = subprocess.run(["git", "-C", str(root), *arguments], capture_output=True, check=False)
    except FileNotFoundError:  # no git on this system
        return None
    return shown.stdout if shown.returncode == 0 else None


def _compiled(change: Change) -> Change:
    """``change`` when its Python compiles: a syntax error fails every import, so it would look caught by any test."""
    if change.content is None or not change.path.endswith(".py"):
        return change
    try:
        with warnings.catch_warnings():  # an invalid escape in the code is the code's business, not the proof's
            warnings.simplefilter("ignore")
            compile(change.content, change.path, "exec", dont_inherit=True)
    except SyntaxError as error:
        raise ProveError(
            f"{change.label} does not compile ({error.msg}, line {error.lineno}): a change that breaks the syntax "
            "fails every import, never a test of the behavior; choose one that compiles"
        ) from None
    return change


# The copy -------------------------------------------------------------------------------------------------------


def _build(root: Path, copy: Path, named: set[str]) -> None:
    """``copy`` in the root's layout: the top-level entries of :data:`COPIED` and those a test or a change names
    (``named``), files and folders alike, copied; those of :data:`LEFT_OUT` left out; every other one linked (copied
    where the system makes no link), so tests must only read it. A link inside a copied entry that leads out of the
    copy is refused (:func:`_links_out`)."""
    copy.mkdir()
    copied: list[Path] = []
    for entry in sorted(root.iterdir()):
        target = copy / entry.name
        if entry.name in LEFT_OUT:
            continue
        if entry.name in COPIED | named:
            _copy(entry, target)
            copied.append(target)
            continue
        try:
            target.symlink_to(entry, target_is_directory=entry.is_dir())
        except OSError:  # Windows without the privilege to link
            _copy(entry, target)
            copied.append(target)
    for target in copied:  # once every entry is there: a relative link resolves through the copy's own links
        _links_out(copy, target)


def _build_from_head(root: Path, copy: Path) -> None:
    """``copy`` as the HEAD commit's whole tree, read from ``git archive`` as it streams: nothing of the working tree,
    linked or copied. tarfile's ``data`` filter refuses a member or a link that leads out of the copy, an absolute
    link and a device file, so no test can write the real tree through one."""
    copy.mkdir()
    archive = subprocess.Popen(["git", "-C", str(root), "archive", "--format=tar", "HEAD"], stdout=subprocess.PIPE)
    stream = cast(IO[bytes], archive.stdout)  # stdout=PIPE gives one
    try:
        # The archive is this checkout's own HEAD, and the data filter refuses members and links outside the copy.
        # nosemgrep: trailofbits.python.tarfile-extractall-traversal.tarfile-extractall-traversal
        with tarfile.open(fileobj=stream, mode="r|") as tree:
            tree.extractall(copy, filter="data")
    except tarfile.FilterError as refused:  # git archive holds files and links only, so a refusal is of a link
        member = refused.tarinfo
        raise ProveError(
            f"{member.name} in HEAD links out of the copy, to {member.linkname}: a test that writes "
            "through it would write there; commit the file or folder it leads to instead, or prove without --from-head"
        ) from None
    finally:
        stream.close()
        made = archive.wait()
    if made != 0:
        raise ProveError(f"git archive HEAD failed in {root} (exit {made})")


def _copy(entry: Path, target: Path) -> None:
    if entry.is_dir():
        shutil.copytree(entry, target, symlinks=True, ignore=SKIPPED_INSIDE)
    else:
        shutil.copy2(entry, target)


def _links_out(copy: Path, top: Path) -> None:
    """Refuse a link in ``top``, a copied entry, that leads out of ``copy``. The copy keeps links as links: an
    absolute one leads to the real tree, a relative one can lead through a linked top-level entry to it, and a test
    that writes through either writes there."""
    inside = copy.resolve()
    for folder, folders, files in os.walk(top):  # never into a linked folder: each link is checked, not followed
        folders.sort()
        for name in sorted([*folders, *files]):
            path = Path(folder, name)
            if not path.is_symlink():
                continue
            resolved = path.resolve()
            if not resolved.is_relative_to(inside):
                raise ProveError(
                    f"{path.relative_to(copy).as_posix()} links out of the copy, to {resolved}: a test that writes "
                    "through it writes there; replace the link with the file or folder it leads to"
                )


class _Runner:
    """The selected tests in the copy, run with the report plugin; each run's results, test by test."""

    def __init__(
        self, command: list[str], copy: Path, session: Path, packages: list[str], tests: list[str], timeout: int
    ) -> None:
        self.command = command
        self.copy = copy
        self.session = session
        self.tests = tests
        self.timeout = timeout
        self.runs = 0
        self.last_words = ""
        plugin = session / "plugin"
        plugin.mkdir()
        (plugin / f"{PLUGIN_NAME}.py").write_text(PLUGIN, encoding="utf-8")
        sources = [
            str(copy / "packages" / name / "src") for name in packages if (copy / "packages" / name / "src").is_dir()
        ]
        environment = {
            name: value
            for name, value in os.environ.items()
            # the copy's environment, never the real one; its bytecode in the copy, where _forget_bytecode finds it
            if name not in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "PYTHONPYCACHEPREFIX")
        }
        given = environment.get("PYTHONPATH")
        environment["PYTHONPATH"] = os.pathsep.join([*sources, str(plugin), *([given] if given else [])])
        self.environment = environment

    def run(self, label: str) -> list[Result]:
        self.runs += 1
        report = self.session / f"run-{self.runs}.jsonl"
        command = [*self.command, "-p", PLUGIN_NAME, "-p", "no:cacheprovider", "-q", *self.tests]
        process = subprocess.Popen(  # its own process group: a timeout stops pytest under ``uv run`` too
            command,
            cwd=self.copy,
            env={**self.environment, REPORT: str(report)},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        stopped = False
        try:
            out, err = process.communicate(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            stopped = True
            _stop(process)
            out, err = process.communicate()
        except BaseException:  # an interrupt: never leave pytest running in a copy that is being removed
            _stop(process)
            process.wait()
            raise
        said = [line for line in (out + err).splitlines() if line.strip()]
        self.last_words = f"{label}: pytest exited {process.returncode}: {said[-1] if said else 'with no output'}"
        results = _results(report)
        if stopped:
            results.append(Result("(pytest)", "timeout", f"pytest timed out after {self.timeout} s and was stopped"))
        return results


def _stop(process: subprocess.Popen[str]) -> None:
    """Stop ``process`` and every process it started, such as pytest under ``uv run``."""
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except ProcessLookupError:  # it ended on its own
        pass


def _results(report: Path) -> list[Result]:
    """Each test's outcome, worst first: an error in collection, setup or teardown is an error, never a failure; but
    a test whose body failed is failed, whatever its teardown did after it."""
    found: dict[str, Result] = {}
    if not report.exists():
        return []
    for raw in report.read_text(encoding="utf-8").splitlines():
        record = cast(dict[str, Any], json.loads(raw))
        nodeid, when, outcome, line = (str(record[key]) for key in ("nodeid", "when", "outcome", "line"))
        if when != "call" and outcome == "failed":
            outcome = "error"
        known = found.get(nodeid)
        if known is not None and known.outcome == "failed":  # only its call reports a failure: the teardown is later
            continue
        if known is None or RANK[outcome] > RANK[known.outcome]:
            found[nodeid] = Result(nodeid, outcome, line, bool(record.get("import", False)))
    return list(found.values())


if __name__ == "__main__":
    sys.exit(main())
