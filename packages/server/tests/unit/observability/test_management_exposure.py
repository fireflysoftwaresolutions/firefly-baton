"""The management port at start: the shipped settings start in every profile, and so does the actuator switched off;
in the prod profile a setting that puts the actuator on the application's port, shows more than health, info and
Prometheus, health details or components, or pyfly's admin dashboard refuses to start, naming the setting, whether
an environment variable or a profile file sets it, and so does a configuration without the health keys; the dev and
test profiles keep such a setting and warn."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
import yaml
from pyfly.core import Config

from baton_server.configuration import BatonProperties
from baton_server.shared.observability import management_exposure
from baton_server.shared.observability.management_exposure import (
    ManagementExposureCheck,
    WidenedManagementPortError,
)

RESOURCES = Path(__file__).resolve().parents[3] / "src" / "baton_server" / "resources"


class RecordingLog:
    """The module's logger: the warning is what an operator reads, so the test reads it too."""

    def __init__(self) -> None:
        self.warnings: list[tuple[str, dict[str, Any]]] = []

    def warning(self, event: str, **fields: Any) -> None:
        self.warnings.append((event, fields))


@pytest.fixture
def log(monkeypatch: pytest.MonkeyPatch) -> RecordingLog:
    recording = RecordingLog()
    monkeypatch.setattr(management_exposure, "_log", recording)
    return recording


@pytest.fixture(autouse=True)
def shipped_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the settings a test sets reach the check, never the shell's."""
    for name in list(os.environ):
        if name.startswith(("PYFLY_MANAGEMENT_", "PYFLY_ADMIN_", "PYFLY_SERVER_", "_PYFLY_SERVER_")):
            monkeypatch.delenv(name)


def check(profile: str, config: Config | None = None) -> ManagementExposureCheck:
    if config is None:
        config = Config.from_file(RESOURCES / "pyfly.yaml", active_profiles=[profile])
    return ManagementExposureCheck(BatonProperties.model_construct(profile=profile), config)


def shipped(name: str) -> dict[str, Any]:
    """A configuration file of the package, as YAML reads it."""
    return yaml.safe_load((RESOURCES / name).read_text(encoding="utf-8"))


def written(folder: Path, files: dict[str, dict[str, Any]]) -> Path:
    """``files`` written into ``folder``; the path of its ``pyfly.yaml``."""
    for name, content in files.items():
        (folder / name).write_text(yaml.safe_dump(content), encoding="utf-8")
    return folder / "pyfly.yaml"


@pytest.mark.parametrize("profile", ["prod", "dev", "test"])
@pytest.mark.parametrize(
    "environment",
    [
        {},
        {"PYFLY_MANAGEMENT_ENDPOINTS_WEB_EXPOSURE_INCLUDE": " prometheus, health "},
        {"PYFLY_MANAGEMENT_ENDPOINT_HEALTH_SHOW_DETAILS": "NEVER"},
        {"PYFLY_MANAGEMENT_SERVER_PORT": "-1"},
    ],
    ids=["shipped", "narrower-exposure", "never-in-capitals", "actuator-off"],
)
def test_the_shipped_management_settings_start_in_every_profile_without_a_word(
    monkeypatch: pytest.MonkeyPatch, log: RecordingLog, profile: str, environment: dict[str, str]
) -> None:
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    check(profile).check()

    assert log.warnings == []


@pytest.mark.parametrize(
    ("variable", "value", "named"),
    [
        (
            "PYFLY_MANAGEMENT_ENDPOINTS_WEB_EXPOSURE_INCLUDE",
            "*",
            "pyfly.management.endpoints.web.exposure.include adds *",
        ),
        (
            "PYFLY_MANAGEMENT_ENDPOINTS_WEB_EXPOSURE_INCLUDE",
            "health,info,prometheus,env,configprops",
            "pyfly.management.endpoints.web.exposure.include adds configprops,env",
        ),
        (
            "PYFLY_MANAGEMENT_ENDPOINT_HEALTH_SHOW_DETAILS",
            "always",
            "pyfly.management.endpoint.health.show-details always",
        ),
        (
            "PYFLY_MANAGEMENT_ENDPOINT_HEALTH_SHOW_DETAILS",
            "when-authorized",
            "pyfly.management.endpoint.health.show-details when-authorized",
        ),
        (
            "PYFLY_MANAGEMENT_ENDPOINT_HEALTH_SHOW_COMPONENTS",
            "always",
            "pyfly.management.endpoint.health.show-components always",
        ),
        ("PYFLY_ADMIN_ENABLED", "true", "pyfly.admin.enabled true"),
    ],
    ids=["expose-all", "expose-env", "health-details", "health-details-authorized", "health-components", "admin"],
)
def test_the_prod_profile_refuses_to_start_with_a_widened_management_port_and_names_the_setting(
    monkeypatch: pytest.MonkeyPatch, log: RecordingLog, variable: str, value: str, named: str
) -> None:
    monkeypatch.setenv(variable, value)

    with pytest.raises(WidenedManagementPortError) as refused:
        check("prod").check()

    message = str(refused.value)
    assert f"{named} ({variable})" in message
    assert "health,info,prometheus" in message
    assert log.warnings == []


@pytest.mark.parametrize(
    ("environment", "named"),
    [
        (
            {"PYFLY_MANAGEMENT_SERVER_PORT": "8080"},
            "pyfly.management.server.port 8080 puts the actuator on the application's port 8080",
        ),
        (
            {"PYFLY_SERVER_PORT": "9090"},
            "pyfly.management.server.port 9090 puts the actuator on the application's port 9090",
        ),
        (
            {"_PYFLY_SERVER_PORT": "9090"},
            "pyfly.management.server.port 9090 puts the actuator on the application's port 9090",
        ),
        (
            {"PYFLY_MANAGEMENT_SERVER_PORT": ""},
            "pyfly.management.server.port unset puts the actuator on the application's port 8080",
        ),
        (
            {"PYFLY_MANAGEMENT_SERVER_PORT": "-1.0"},
            "pyfly.management.server.port -1.0 puts the actuator on the application's port 8080",
        ),
    ],
    ids=["management-on-server-port", "server-on-management-port", "launched-on-management-port", "empty", "not-whole"],
)
def test_the_prod_profile_refuses_to_start_when_the_actuator_would_answer_on_the_application_port(
    monkeypatch: pytest.MonkeyPatch, log: RecordingLog, environment: dict[str, str], named: str
) -> None:
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(WidenedManagementPortError) as refused:
        check("prod").check()

    message = str(refused.value)
    assert f"{named} (PYFLY_MANAGEMENT_SERVER_PORT)" in message
    assert "pyfly.management.server.port other than pyfly.server.port (or -1, no actuator)" in message
    assert log.warnings == []


@pytest.mark.parametrize("key", ["show-details", "show-components"], ids=["no-show-details", "no-show-components"])
def test_the_prod_profile_refuses_a_configuration_without_a_health_key_which_pyfly_shows(
    tmp_path: Path, log: RecordingLog, key: str
) -> None:
    base = shipped("pyfly.yaml")
    del base["pyfly"]["management"]["endpoint"]["health"][key]
    path = written(tmp_path, {"pyfly.yaml": base, "pyfly-prod.yaml": shipped("pyfly-prod.yaml")})
    config = Config.from_file(path, active_profiles=["prod"], load_defaults=False)

    with pytest.raises(WidenedManagementPortError) as refused:
        check("prod", config).check()

    variable = "PYFLY_MANAGEMENT_ENDPOINT_HEALTH_" + key.upper().replace("-", "_")
    assert f"pyfly.management.endpoint.health.{key} when-authorized ({variable})" in str(refused.value)
    assert log.warnings == []


@pytest.mark.parametrize(
    ("setting", "named"),
    [
        (
            {"management": {"endpoints": {"web": {"exposure": {"include": "health,info,prometheus,env"}}}}},
            "pyfly.management.endpoints.web.exposure.include adds env",
        ),
        (
            {"management": {"server": {"port": 8080}}},
            "pyfly.management.server.port 8080 puts the actuator on the application's port 8080",
        ),
    ],
    ids=["exposure", "shared-port"],
)
def test_the_prod_profile_refuses_a_widened_setting_that_a_profile_file_sets(
    tmp_path: Path, log: RecordingLog, setting: dict[str, Any], named: str
) -> None:
    profile = shipped("pyfly-prod.yaml")
    profile["pyfly"] |= setting
    path = written(tmp_path, {"pyfly.yaml": shipped("pyfly.yaml"), "pyfly-prod.yaml": profile})
    config = Config.from_file(path, active_profiles=["prod"])

    with pytest.raises(WidenedManagementPortError) as refused:
        check("prod", config).check()

    assert named in str(refused.value)
    assert log.warnings == []


@pytest.mark.parametrize("profile", ["dev", "test"])
def test_the_dev_and_test_profiles_keep_a_widened_management_port_and_warn_naming_each_setting(
    monkeypatch: pytest.MonkeyPatch, log: RecordingLog, profile: str
) -> None:
    monkeypatch.setenv("PYFLY_MANAGEMENT_SERVER_PORT", "8080")
    monkeypatch.setenv("PYFLY_MANAGEMENT_ENDPOINTS_WEB_EXPOSURE_INCLUDE", "*")
    monkeypatch.setenv("PYFLY_MANAGEMENT_ENDPOINT_HEALTH_SHOW_DETAILS", "always")

    check(profile).check()

    assert len(log.warnings) == 1
    event, fields = log.warnings[0]
    assert "which the prod profile refuses" in event
    assert fields["profile"] == profile
    assert fields["settings"] == [
        "pyfly.management.server.port 8080 puts the actuator on the application's port 8080"
        " (PYFLY_MANAGEMENT_SERVER_PORT)",
        "pyfly.management.endpoints.web.exposure.include adds * (PYFLY_MANAGEMENT_ENDPOINTS_WEB_EXPOSURE_INCLUDE)",
        "pyfly.management.endpoint.health.show-details always (PYFLY_MANAGEMENT_ENDPOINT_HEALTH_SHOW_DETAILS)",
    ]
