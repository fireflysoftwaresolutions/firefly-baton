"""``baton.console.dir``: the built console the server serves under ``/``. A folder without a build stops the start
naming the key; blank turns the console off; unset, only the dev profile serves the repository's own build, so the
test and prod profiles never depend on whether someone ran ``ng build`` in the checkout."""

from pathlib import Path

import pytest
from pyfly.core import Config

from baton_server import configuration
from baton_server.configuration import BatonProperties


def built(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text("<!doctype html>", encoding="utf-8")
    return folder


def bind(profile: str = "test", **console: str) -> BatonProperties:
    settings: dict[str, object] = {"profile": profile, "public-url": "http://127.0.0.1:8080"}
    if console:
        settings["console"] = console
    return Config({"baton": settings}).bind(BatonProperties)


@pytest.fixture(autouse=True)
def _no_settings_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYFLY_BATON_PUBLIC_URL", raising=False)
    monkeypatch.delenv("PYFLY_BATON_CONSOLE_DIR", raising=False)


@pytest.fixture
def repository_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = built(tmp_path / "console" / "dist" / "console" / "browser")
    monkeypatch.setattr(configuration, "REPOSITORY_CONSOLE", folder)
    return folder


def test_a_configured_build_is_served(tmp_path: Path) -> None:
    folder = built(tmp_path / "browser")

    assert bind(dir=str(folder)).console_dir == folder


def test_a_folder_without_a_built_console_stops_the_start_naming_the_key(tmp_path: Path) -> None:
    (tmp_path / "browser").mkdir()

    with pytest.raises(ValueError, match=r"baton\.console\.dir .*browser has no index\.html"):
        bind(dir=str(tmp_path / "browser"))


def test_a_blank_folder_turns_the_console_off(repository_build: Path) -> None:
    assert bind("dev", dir="").console_dir is None
    assert bind("dev", dir="  ").console_dir is None


def test_unset_the_dev_profile_serves_the_repositorys_build(repository_build: Path) -> None:
    assert bind("dev").console_dir == repository_build


def test_unset_the_dev_profile_serves_nothing_before_the_console_is_built(
    repository_build: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(configuration, "REPOSITORY_CONSOLE", repository_build.parent / "missing")

    assert bind("dev").console_dir is None


def test_unset_the_test_profile_serves_no_console(repository_build: Path) -> None:
    assert bind("test").console_dir is None


def test_the_images_environment_variable_sets_the_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = built(tmp_path / "app" / "console")
    monkeypatch.setenv("PYFLY_BATON_CONSOLE_DIR", str(folder))

    assert bind().console_dir == folder

    monkeypatch.setenv("PYFLY_BATON_CONSOLE_DIR", "")
    assert bind().console_dir is None
