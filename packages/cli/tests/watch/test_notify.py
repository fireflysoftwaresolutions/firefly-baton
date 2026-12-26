"""The desktop notification on each system (R47.3; ADR 0039 threats: the text is data, never part of a script)."""

from __future__ import annotations

import pytest

from baton_cli.watch.notify import Notifier

TEXT = 'Ana Ruiz holds "pricing/eu.xlsx"; $(rm -rf ~) `x` end tell'


class Runs:
    def __init__(self) -> None:
        self.commands: list[tuple[list[str], dict[str, str]]] = []

    def __call__(self, command: list[str], environment: dict[str, str]) -> None:
        self.commands.append((command, environment))


def test_macos_shows_it_through_osascript_with_the_text_as_an_argument() -> None:
    runs = Runs()

    Notifier("darwin", run=runs, which=lambda name: f"/usr/bin/{name}")(TEXT)

    ((command, _),) = runs.commands
    assert command[0] == "/usr/bin/osascript"
    assert command[-2:] == ["baton", TEXT]
    assert all(TEXT not in part for part in command[:-1])


def test_linux_shows_it_through_notify_send_with_the_text_as_an_argument() -> None:
    runs = Runs()

    Notifier("linux", run=runs, which=lambda name: f"/usr/bin/{name}")(TEXT)

    ((command, _),) = runs.commands
    assert command == ["/usr/bin/notify-send", "--app-name=baton", "--", "baton", TEXT]


def test_linux_shows_a_holders_name_as_text_never_as_markup() -> None:
    """notify-send hands the body to the notification server, which reads markup: KDE Plasma and dunst show an
    ``<a href>`` in it as a link, and a display name can hold one."""
    runs = Runs()
    named = 'Ana <a href="https://sign-in.example/baton">Ruiz</a> & team hold pricing/eu.xlsx (exclusive claim)'

    Notifier("linux", run=runs, which=lambda name: f"/usr/bin/{name}")(named)

    ((command, _),) = runs.commands
    assert command == [
        "/usr/bin/notify-send",
        "--app-name=baton",
        "--",
        "baton",
        'Ana &lt;a href="https://sign-in.example/baton"&gt;Ruiz&lt;/a&gt; &amp; team hold pricing/eu.xlsx'
        " (exclusive claim)",
    ]


def test_windows_shows_a_toast_whose_text_comes_from_the_environment_never_the_script() -> None:
    runs = Runs()

    Notifier("win32", run=runs, which=lambda name: f"C:\\Windows\\System32\\{name}.exe")(TEXT)

    ((command, environment),) = runs.commands
    assert command[0].endswith("powershell.exe")
    assert environment["BATON_NOTIFY_TEXT"] == TEXT
    assert all(TEXT not in part for part in command)
    assert "ToastNotificationManager" in command[-1]


def test_without_a_notification_tool_the_warning_goes_to_the_log(capsys: pytest.CaptureFixture[str]) -> None:
    runs = Runs()

    Notifier("linux", run=runs, which=lambda name: None)(TEXT)

    assert runs.commands == []
    assert TEXT in capsys.readouterr().err
