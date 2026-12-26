from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tools.ci_brand_check import drift, main, snapshot

# A stand-in for brand/tools/build.mjs, run with this Python instead of Node: it writes tokens.css next to tools/,
# with the text BUILD_OUTPUT gives it.
BUILD = """\
from pathlib import Path
brand = Path(__file__).resolve().parents[1]
brand.joinpath("tokens.css").write_text({output!r}, encoding="utf-8")
{extra}
print("Built 1 file.")
"""


def _brand(tmp_path: Path, *, committed: str, output: str, extra: str = "") -> Path:
    brand = tmp_path / "brand"
    (brand / "tools" / "node_modules" / "fontkit").mkdir(parents=True)
    (brand / "tools" / "build.mjs").write_text(BUILD.format(output=output, extra=extra), encoding="utf-8")
    (brand / "tokens.json").write_text('{"version": "0.3.0"}\n', encoding="utf-8")
    (brand / "tokens.css").write_text(committed, encoding="utf-8")
    return brand


def _check(brand: Path) -> int:
    return main(["--brand", str(brand), "--node", sys.executable])


def test_committed_files_that_match_the_build_pass(tmp_path: Path) -> None:
    brand = _brand(tmp_path, committed=":root {}\n", output=":root {}\n")

    assert _check(brand) == 0


def test_a_committed_file_older_than_the_build_fails_and_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    brand = _brand(tmp_path, committed=":root {}\n", output=":root { --ink: #111; }\n")

    assert _check(brand) == 1
    assert capsys.readouterr().out == "changed by the build: tokens.css\n"


def test_a_file_the_build_creates_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    extra = 'brand.joinpath("icons").mkdir(); brand.joinpath("icons", "sprite.svg").write_text("<svg/>")'
    brand = _brand(tmp_path, committed=":root {}\n", output=":root {}\n", extra=extra)

    assert _check(brand) == 1
    assert capsys.readouterr().out == "created by the build: icons/sprite.svg\n"


def test_the_check_never_writes_the_repository(tmp_path: Path) -> None:
    brand = _brand(tmp_path, committed=":root {}\n", output=":root { --ink: #111; }\n")

    _check(brand)

    assert (brand / "tokens.css").read_text(encoding="utf-8") == ":root {}\n"


def test_a_failing_build_fails_the_check(tmp_path: Path) -> None:
    brand = _brand(tmp_path, committed=":root {}\n", output=":root {}\n", extra="raise SystemExit(3)")

    assert _check(brand) == 1


def test_without_installed_dependencies_the_check_says_to_install_them(tmp_path: Path) -> None:
    brand = _brand(tmp_path, committed=":root {}\n", output=":root {}\n")
    (brand / "tools" / "node_modules" / "fontkit").rmdir()
    (brand / "tools" / "node_modules").rmdir()

    assert _check(brand) == 2


def test_drift_names_removed_created_and_changed_files_in_path_order() -> None:
    committed = {"a.svg": "1", "b.svg": "2", "c.svg": "3"}
    built = {"a.svg": "1", "b.svg": "9", "d.svg": "4"}

    assert drift(committed, built) == [
        "changed by the build: b.svg",
        "removed by the build: c.svg",
        "created by the build: d.svg",
    ]


def test_snapshot_leaves_out_node_modules(tmp_path: Path) -> None:
    (tmp_path / "tools" / "node_modules").mkdir(parents=True)
    (tmp_path / "tools" / "node_modules" / "index.js").write_text("x", encoding="utf-8")
    (tmp_path / "tokens.json").write_text("{}", encoding="utf-8")

    assert list(snapshot(tmp_path)) == ["tokens.json"]
