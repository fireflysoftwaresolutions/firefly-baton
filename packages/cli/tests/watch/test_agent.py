"""``baton watch install`` and ``uninstall``: the per-user agent of each system (ADR 0039 decision 1, R47.1).

The system's own tools (launchctl, systemctl, schtasks) are a double here: these tests check the definition each
system gets and the commands that load it, in the sandbox's home folder, never on this machine's real agents.
"""

from __future__ import annotations

import plistlib
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from baton_cli.context import CommandError
from baton_cli.watch.agent import install, uninstall

LAUNCHER = ["/Users/ben/.local/bin/baton"]
# The names contracts/packaging.md gives each system's agent.
LABEL = "dev.firefly.baton.watch"
TASK = "baton watch"
UNIT = "baton-watch.service"
TASK_NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


BOOTSTRAP_FAILED = (5, "Bootstrap failed: 5: Input/output error")
NO_SUCH_TASK = (1, "ERROR: The system cannot find the file specified.")
DELETE_REFUSED = (1, "ERROR: Access is denied.")


class Runs:
    """The system's tool: each command it was asked to run, and what a command naming one of ``failing`` answers."""

    def __init__(self, failing: dict[str, tuple[int, str]] | None = None) -> None:
        self.commands: list[list[str]] = []
        self._failing = failing or {}

    def __call__(self, command: list[str]) -> tuple[int, str]:
        self.commands.append(command)
        return next((answer for word, answer in self._failing.items() if word in command), (0, ""))


def _environment(tmp_path: Path) -> dict[str, str]:
    return {
        "HOME": str(tmp_path / "home"),
        "USERDOMAIN": "ACME",
        "USERNAME": "ben",
        "BATON_DATA_DIR": str(tmp_path / "data"),
    }


def test_macos_gets_a_background_launch_agent_that_runs_at_sign_in(tmp_path: Path) -> None:
    runs = Runs()

    path = install("darwin", _environment(tmp_path), launcher=LAUNCHER, uid=501, run=runs)

    agent = plistlib.loads(path.read_bytes())
    assert path == tmp_path / "home" / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    assert (agent["Label"], agent["ProgramArguments"]) == (LABEL, [*LAUNCHER, "watch", "run", "--agent"])
    assert (agent["ProcessType"], agent["RunAtLoad"], agent["KeepAlive"]) == (
        "Background",
        True,
        {"SuccessfulExit": False},
    )
    assert agent["EnvironmentVariables"] == {"BATON_DATA_DIR": str(tmp_path / "data")}
    assert runs.commands == [
        ["launchctl", "bootout", f"gui/501/{LABEL}"],  # an earlier version of it, if one is loaded
        ["launchctl", "bootstrap", "gui/501", str(path)],
    ]


def test_linux_gets_a_systemd_user_unit_enabled_now_and_at_sign_in(tmp_path: Path) -> None:
    runs = Runs()
    launcher = ["/home/ben/.local/share/uv/tools/firefly baton/bin/baton"]

    path = install("linux", _environment(tmp_path), launcher=launcher, uid=1000, run=runs)

    unit = path.read_text(encoding="utf-8")
    assert path == tmp_path / "home" / ".config" / "systemd" / "user" / UNIT
    assert 'ExecStart="/home/ben/.local/share/uv/tools/firefly baton/bin/baton" "watch" "run" "--agent"' in unit
    assert "WantedBy=default.target" in unit
    assert runs.commands == [["systemctl", "--user", "daemon-reload"], ["systemctl", "--user", "enable", "--now", UNIT]]


def test_windows_gets_a_task_at_the_members_own_logon_with_the_least_privilege(tmp_path: Path) -> None:
    runs = Runs()
    launcher = ["C:\\Users\\ben\\.local\\bin\\baton.exe"]

    path = install("win32", _environment(tmp_path), launcher=launcher, uid=None, run=runs)

    task = ET.fromstring(path.read_bytes().decode("utf-16"))  # noqa: S314 (the definition this test just wrote)
    assert task.findtext("t:Triggers/t:LogonTrigger/t:UserId", namespaces=TASK_NS) == "ACME\\ben"
    assert task.findtext("t:Principals/t:Principal/t:RunLevel", namespaces=TASK_NS) == "LeastPrivilege"
    assert task.findtext("t:Actions/t:Exec/t:Command", namespaces=TASK_NS) == launcher[0]
    arguments = task.findtext("t:Actions/t:Exec/t:Arguments", namespaces=TASK_NS)
    assert arguments == f"watch run --agent --data-dir {tmp_path / 'data'}"
    assert runs.commands == [
        ["schtasks", "/Create", "/TN", TASK, "/XML", str(path), "/F"],
        ["schtasks", "/Run", "/TN", TASK],
    ]


@pytest.mark.parametrize(
    ("platform", "commands"),
    [
        ("darwin", [["launchctl", "bootout", f"gui/501/{LABEL}"]]),
        ("linux", [["systemctl", "--user", "disable", "--now", UNIT], ["systemctl", "--user", "daemon-reload"]]),
        ("win32", [["schtasks", "/End", "/TN", TASK], ["schtasks", "/Delete", "/TN", TASK, "/F"]]),
    ],
)
def test_uninstall_stops_the_agent_and_removes_its_definition(
    tmp_path: Path, platform: str, commands: list[list[str]]
) -> None:
    path = install(platform, _environment(tmp_path), launcher=LAUNCHER, uid=501, run=Runs())
    runs = Runs()

    removed = uninstall(platform, _environment(tmp_path), uid=501, run=runs)

    assert (removed, path.exists()) == (path, False)
    assert runs.commands == commands


def test_uninstall_on_windows_removes_the_definition_of_a_task_deleted_by_hand(tmp_path: Path) -> None:
    """Someone deleted the task in Task Scheduler: only its definition is left, and uninstall removes it."""
    path = install("win32", _environment(tmp_path), launcher=LAUNCHER, uid=None, run=Runs())
    runs = Runs(failing={"/End": NO_SUCH_TASK, "/Delete": NO_SUCH_TASK, "/Query": NO_SUCH_TASK})

    removed = uninstall("win32", _environment(tmp_path), uid=None, run=runs)

    assert (removed, path.exists()) == (path, False)
    assert runs.commands[-1] == ["schtasks", "/Query", "/TN", TASK]  # asked whether it is still there


def test_uninstall_on_windows_says_so_when_the_task_stays(tmp_path: Path) -> None:
    path = install("win32", _environment(tmp_path), launcher=LAUNCHER, uid=None, run=Runs())
    runs = Runs(failing={"/Delete": DELETE_REFUSED})

    with pytest.raises(CommandError) as raised:
        uninstall("win32", _environment(tmp_path), uid=None, run=runs)

    assert "Access is denied" in str(raised.value)
    assert runs.commands == [
        ["schtasks", "/End", "/TN", TASK],
        ["schtasks", "/Delete", "/TN", TASK, "/F"],
        ["schtasks", "/Query", "/TN", TASK],  # still there: the delete really failed
    ]
    assert path.exists()  # kept, so uninstall can be run again


def test_a_refused_load_says_what_failed_and_how_to_go_on(tmp_path: Path) -> None:
    with pytest.raises(CommandError) as raised:
        install(
            "darwin",
            _environment(tmp_path),
            launcher=LAUNCHER,
            uid=501,
            run=Runs(failing={"bootstrap": BOOTSTRAP_FAILED}),
        )

    message = str(raised.value)
    assert "Bootstrap failed: 5" in message
    assert "baton watch run" in message  # it still works in a terminal meanwhile
