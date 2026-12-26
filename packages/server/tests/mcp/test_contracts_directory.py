"""``baton.contracts.dir``: where the server reads its contract documents (the MCP catalog among them, D108).

Unset, it is the repository's ``contracts/`` folder (development and tests); an image sets it to the read-only copy
in ``/app/contracts``. A folder without one of the documents the server reads stops it at start, naming the path.
"""

from pathlib import Path

import pytest
from pyfly.core import Config

from baton_server.configuration import BatonProperties

REPOSITORY_CONTRACTS = Path(__file__).resolve().parents[4] / "contracts"
DOCUMENTS = ("openapi.yaml", "mcp-tools.json", "events.md", "schemas", "playbooks")


def bind(**contracts: object) -> BatonProperties:
    return Config({"baton": {"profile": "test", "public-url": "http://127.0.0.1:8080", "contracts": contracts}}).bind(
        BatonProperties
    )


def _copy_of_the_contracts(root: Path, without: str | None = None) -> Path:
    for name in DOCUMENTS:
        if name == without:
            continue
        target = root / name
        if (REPOSITORY_CONTRACTS / name).is_dir():
            target.mkdir()
        else:
            target.write_text("{}", encoding="utf-8")
    return root


def test_unset_it_is_the_repositorys_contracts_folder() -> None:
    assert bind().contracts_dir == REPOSITORY_CONTRACTS
    assert (bind().contracts_dir / "mcp-tools.json").is_file()


def test_a_blank_value_counts_as_unset() -> None:
    assert bind(dir="  ").contracts_dir == REPOSITORY_CONTRACTS


def test_a_set_folder_with_every_document_is_used(tmp_path: Path) -> None:
    folder = _copy_of_the_contracts(tmp_path)
    assert bind(dir=str(folder)).contracts_dir == folder


def test_a_missing_folder_stops_the_server_naming_it(tmp_path: Path) -> None:
    missing = tmp_path / "nowhere"
    with pytest.raises(ValueError, match=r"baton\.contracts\.dir .*nowhere.* is not a folder"):
        bind(dir=str(missing))


@pytest.mark.parametrize("document", DOCUMENTS)
def test_a_folder_without_a_document_stops_the_server_naming_the_document(tmp_path: Path, document: str) -> None:
    folder = _copy_of_the_contracts(tmp_path, without=document)
    with pytest.raises(ValueError, match=rf"baton\.contracts\.dir .* has no {document}"):
        bind(dir=str(folder))
