"""``baton doctor``'s lines for the folder watcher (ADR 0039 decision 7, OQ-56)."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

from baton_cli.cli import run
from baton_cli.context import Context
from baton_cli.watch import folders
from baton_cli.watch.folders import WatchedFolder
from baton_cli.watch.health import checks
from baton_cli.watch.limits import Mode

SOURCE = "src_01jfb0q4z6x8n2m4k6h8g0f2d4"


def _map(data: Path, root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    project, origin = "prj_01jfb0q4z6x8n2m4k6h8g0f2d4", "https://baton.acme.example"
    folders.save(
        data, WatchedFolder(SOURCE, os.path.realpath(root), project, "Marketing share", origin, "org_1", False)
    )


def _doctor(sandbox: dict[str, str], cwd: Path) -> dict[str, tuple[str, str]]:
    out = io.StringIO()
    run(["doctor", "--json"], Context(dict(sandbox), out=out, err=io.StringIO(), cwd=str(cwd)))
    return {check["name"]: (check["state"], check["detail"]) for check in json.loads(out.getvalue())["checks"]}


def test_on_linux_a_folder_past_the_watch_limit_names_the_limit_the_count_and_the_command(
    sandbox: dict[str, str], tmp_path: Path
) -> None:
    data = Path(sandbox["BATON_DATA_DIR"])
    _map(data, tmp_path / "Marketing")
    swept = Mode(
        "polling", "62000 directories need more than 80% of the 50000 free inotify watches", 62000, 65536, 15536
    )

    found = checks(data, sandbox, platform="linux", decide_mode=lambda root: swept, has_watchfiles=lambda: True)

    (line,) = [detail for state, name, detail in found if name == "watch limit"]
    assert "62000 directories" in line
    assert "65536 inotify watches" in line
    assert "sysctl fs.inotify.max_user_watches=524288 and keep it in /etc/sysctl.d/" in line


def test_doctor_says_nothing_about_the_watcher_on_a_device_that_watches_nothing(
    sandbox: dict[str, str], tmp_path: Path
) -> None:
    assert [name for name in _doctor(sandbox, tmp_path) if name.startswith("watch")] == []


def test_doctor_says_a_mapped_folder_is_watched_only_while_baton_watch_run_runs(
    sandbox: dict[str, str], tmp_path: Path
) -> None:
    _map(Path(sandbox["BATON_DATA_DIR"]), tmp_path / "Marketing")

    state, detail = _doctor(sandbox, tmp_path)["watch"]

    assert (state, "baton watch install" in detail) == ("warn", True)


def test_a_mapped_folder_without_watchfiles_fails_with_the_paste_command(
    sandbox: dict[str, str], tmp_path: Path
) -> None:
    """Every install of the release includes what baton watch needs: installing baton again brings it back."""
    data = Path(sandbox["BATON_DATA_DIR"])
    _map(data, tmp_path / "Marketing")

    found = checks(data, sandbox, platform="linux", has_watchfiles=lambda: False)

    assert [(state, detail) for state, name, detail in found if name == "watch"] == [
        (
            "fail",
            "Marketing share mapped, but baton watch's watchfiles is missing, which every install of the release "
            "includes: install baton again with curl --proto '=https' --tlsv1.2 -fsSL "
            "https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.sh | sh "
            "(Windows PowerShell: irm "
            "https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.ps1 | iex)",
        )
    ]
