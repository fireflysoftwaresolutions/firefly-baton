"""The development stack serves the emulation realms: compose mounts each realm file, and the secrets tool writes a
value for every placeholder those files hold, so Keycloak never imports a password or a client secret that is the
placeholder text itself."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from e2e.harness.paths import COMPOSE_FILE
from e2e.org_sign_in.realms import REALM_FILES, REALMS, placeholders
from tools.compose_secrets import write_secrets

IMPORT_FOLDER = "/opt/keycloak/data/import"


def _keycloak_mounts() -> dict[str, str]:
    """Container path → host path of the keycloak service's read-only bind mounts."""
    service = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))["services"]["keycloak"]
    mounts: dict[str, str] = {}
    for volume in service["volumes"]:
        source, target, *mode = volume.split(":")
        if mode == ["ro"]:
            mounts[target] = str((COMPOSE_FILE.parent / source).resolve())
    return mounts


def test_compose_mounts_every_emulation_realm_read_only_into_the_import_folder() -> None:
    mounts = _keycloak_mounts()

    for file_name in REALM_FILES.values():
        target = f"{IMPORT_FOLDER}/{file_name}"
        assert mounts.get(target) == str(REALMS / file_name), f"compose does not mount {file_name} at {target}"


def test_the_secrets_tool_fills_every_placeholder_of_the_mounted_realms(tmp_path: Path) -> None:
    write_secrets(tmp_path)
    lines = (tmp_path / "keycloak.env").read_text(encoding="utf-8").splitlines()
    keycloak = dict(line.split("=", 1) for line in lines)

    mounted = {Path(source) for target, source in _keycloak_mounts().items() if target.startswith(f"{IMPORT_FOLDER}/")}
    realm_files = mounted | {REALMS / file_name for file_name in REALM_FILES.values()}

    for path in sorted(realm_files):
        for name in placeholders(json.loads(path.read_text(encoding="utf-8"))):
            assert keycloak.get(name), f"keycloak.env has no {name}, which {path.name} needs"


def test_each_emulation_client_secret_is_its_own_strong_value(tmp_path: Path) -> None:
    write_secrets(tmp_path)
    lines = (tmp_path / "keycloak.env").read_text(encoding="utf-8").splitlines()
    keycloak = dict(line.split("=", 1) for line in lines)
    names = sorted(
        name
        for file_name in REALM_FILES.values()
        for name in placeholders(json.loads((REALMS / file_name).read_text(encoding="utf-8")))
        if name.endswith("_CLIENT_SECRET")
    )
    values = [keycloak.get(name, "") for name in names]

    assert len(names) == 5
    assert len(set(values)) == 5, "two emulation clients share a secret"
    assert all(len(value) >= 40 for value in values)
