"""Where tokens live (R14.5, R39.5, D34, D56, C-DX-02, C-DX-05, C-DX-06) and how the hook path reads them back."""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest

from baton_cli.credentials import MAX_SECRET_LENGTH, CredentialStore, CredentialStoreError, installation_id
from baton_cli.hook.secrets import INSTALLATION, admin_item, device_item, read_secret, session_item

TEST_BACKEND = "baton_cli_testing.directory_keyring.DirectoryKeyring"
ORIGIN = "https://baton.acme.dev"


@pytest.fixture
def environment(tmp_path: Path) -> dict[str, str]:
    return {
        "PYTHON_KEYRING_BACKEND": TEST_BACKEND,
        "BATON_TEST_KEYRING_DIR": str(tmp_path / "keyring"),
        "BATON_DATA_DIR": str(tmp_path / "data"),
    }


@pytest.fixture(autouse=True)
def _keyring_reads_the_test_environment(environment: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in environment.items():
        monkeypatch.setenv(name, value)


def test_each_token_has_its_own_entry_per_origin() -> None:
    items = {device_item(ORIGIN), admin_item(ORIGIN), session_item(ORIGIN, "ses_1"), device_item("https://x.example")}

    assert len({item.service for item in items}) == 4


def test_a_stored_token_is_read_back_by_the_hook_path(environment: dict[str, str]) -> None:
    store = CredentialStore(environment)

    store.set(device_item(ORIGIN), "btn_dev_secret", expires_in=None)
    store.set(session_item(ORIGIN, "ses_1"), "btn_ses_secret", expires_in=43_200)

    assert read_secret(device_item(ORIGIN), environment) == "btn_dev_secret"
    assert read_secret(session_item(ORIGIN, "ses_1"), environment) == "btn_ses_secret"
    assert read_secret(session_item(ORIGIN, "ses_2"), environment) is None


def test_tokens_are_bound_to_their_origin(environment: dict[str, str]) -> None:
    CredentialStore(environment).set(device_item(ORIGIN), "btn_dev_secret", expires_in=None)

    assert read_secret(device_item("https://attacker.test"), environment) is None


def test_deleting_a_token_removes_it_and_a_second_delete_is_harmless(environment: dict[str, str]) -> None:
    store = CredentialStore(environment)
    store.set(device_item(ORIGIN), "btn_dev_secret", expires_in=None)

    store.delete(device_item(ORIGIN))
    store.delete(device_item(ORIGIN))

    assert store.get(device_item(ORIGIN)) is None


def test_a_secret_of_1280_characters_or_more_is_refused(environment: dict[str, str]) -> None:
    with pytest.raises(CredentialStoreError, match="1280"):
        CredentialStore(environment).set(device_item(ORIGIN), "x" * MAX_SECRET_LENGTH, expires_in=None)


def test_with_baton_token_nothing_is_stored_and_the_environment_token_is_read() -> None:
    environment = {"BATON_TOKEN": "btn_svc_ci", "BATON_URL": ORIGIN}
    store = CredentialStore(environment)

    with pytest.raises(CredentialStoreError, match="BATON_TOKEN"):
        store.set(session_item(ORIGIN, "ses_1"), "btn_ses_secret", expires_in=60)
    assert store.description() == "environment (BATON_TOKEN), nothing stored"


@pytest.mark.parametrize("blank", ["  ", "\t\n"])
def test_a_blank_baton_token_is_unset_so_the_store_keeps_tokens(environment: dict[str, str], blank: str) -> None:
    """A blank BATON_TOKEN is unset, as every command reads it to choose the server: tokens are stored."""
    store = CredentialStore({**environment, "BATON_TOKEN": blank})

    store.set(session_item(ORIGIN, "ses_1"), "btn_ses_secret", expires_in=60)

    assert store.get(session_item(ORIGIN, "ses_1")) == "btn_ses_secret"
    assert store.description() == f"keyring backend {TEST_BACKEND}"


def test_with_a_blank_baton_token_the_installation_id_is_the_stored_one(environment: dict[str, str]) -> None:
    CredentialStore(environment).set(INSTALLATION, "a" * 32, expires_in=None)

    assert installation_id({**environment, "BATON_TOKEN": "  "}) == "a" * 32


def test_the_installation_id_is_random_kept_and_also_in_the_state_folder(
    environment: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    first = installation_id(environment)
    again = installation_id(environment)
    monkeypatch.setenv("BATON_TEST_KEYRING_DIR", environment["BATON_TEST_KEYRING_DIR"] + "-2")
    other = installation_id({**environment, "BATON_DATA_DIR": environment["BATON_DATA_DIR"] + "-2"})

    assert first == again
    assert len(first) == 32
    assert int(first, 16) >= 0
    assert other != first
    state = (Path(environment["BATON_DATA_DIR"]) / "installation-id").read_text(encoding="utf-8").strip()
    assert state == first


def test_the_installation_id_survives_a_cleared_credential_store(environment: dict[str, str]) -> None:
    first = installation_id(environment)
    Path(environment["BATON_TEST_KEYRING_DIR"], "keyring.json").unlink()

    assert installation_id(environment) == first


def test_with_baton_token_the_installation_id_comes_from_the_state_folder_only(environment: dict[str, str]) -> None:
    """A CI runner or a harness machine with BATON_TOKEN never adopts the id in the OS store: on a developer's Mac that
    is the real installation's, and a replay carrying its hash would pass as that installation."""
    CredentialStore(environment).set(INSTALLATION, "a" * 32, expires_in=None)  # this machine's real installation
    with_token = {**environment, "BATON_TOKEN": "btn_svc_ci"}

    made = installation_id(with_token)

    assert made != "a" * 32
    assert (Path(environment["BATON_DATA_DIR"]) / "installation-id").read_text(encoding="utf-8").strip() == made
    assert CredentialStore(environment).get(INSTALLATION) == "a" * 32  # left as it was
    assert installation_id(with_token) == made


def test_no_machine_id_is_ever_read(environment: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    real_open = open

    def spy(file: object, *args: object, **kwargs: object) -> object:
        opened.append(str(file))
        return real_open(file, *args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr("builtins.open", spy)

    installation_id(environment)

    assert not [name for name in opened if "machine-id" in name or "MachineGuid" in name]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Credential Manager only")
def test_the_windows_backend_persists_on_the_local_machine_only() -> None:
    from baton_cli.credentials import windows_backend

    assert windows_backend().persist == 2  # CRED_PERSIST_LOCAL_MACHINE, never the roaming enterprise default


# GITHUB_ACTIONS, not CI: a local run of the CI jobs sets CI too, and on a developer's machine this test would write
# their login keychain and can wait on its access prompt.
@pytest.mark.skipif(
    sys.platform not in ("win32", "darwin") or os.environ.get("GITHUB_ACTIONS") != "true",
    reason="writes to the real OS credential store: GitHub's throwaway runners only",
)
def test_the_native_reader_finds_what_keyring_wrote_in_the_os_store() -> None:
    environment = {key: value for key, value in os.environ.items() if key != "PYTHON_KEYRING_BACKEND"}
    item = session_item(ORIGIN, f"ses_test_{uuid.uuid4().hex}")
    store = CredentialStore(environment)
    store.set(item, "btn_ses_native", expires_in=60)
    try:
        assert read_secret(item, environment) == "btn_ses_native"
        if sys.platform == "win32":
            from baton_cli.hook.secrets import windows_persistence

            assert windows_persistence(item) == 2
    finally:
        store.delete(item)
