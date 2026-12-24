"""The outage buffer holds hook events only (R8.11, R54.9): a change to a work item made while baton is unreachable
changes nothing, exits 5, and leaves nothing in the buffer to replay later over a newer version of the item."""

from __future__ import annotations

import io
import time
from pathlib import Path

import pytest
from baton_cli_testing.fake_server import FakeServer

from baton_cli.cli import run
from baton_cli.context import Context
from baton_cli.credentials import CredentialStore
from baton_cli.hook.buffer import OutageBuffer
from baton_cli.hook.origin import Login, remember_login
from baton_cli.hook.secrets import device_item

ORGANIZATION = "org_01jfb0q4z6x8n2m4k6h8g0f2d4"
ITEM = "T-ihu5cyodam75"
DEVICE = "dev_01jfb0q4z6x8n2m4k6h8g0f2d4"


@pytest.mark.parametrize(
    "change",
    [
        ("task", "edit", ITEM, "--priority", "high"),
        ("task", "delegate", ITEM, "--to", "ana@acme.example", "--reason", "Ana knows the ledger"),
    ],
    ids=["edit", "delegate"],
)
def test_an_item_change_while_baton_is_unreachable_exits_5_and_buffers_nothing(
    change: tuple[str, ...], sandbox: dict[str, str], server: FakeServer, tmp_path: Path
) -> None:
    """AC-42: Ana's outage buffer holds hook events only: a change to T-1 made while baton is unreachable is refused
    with exit 5 and never enters the buffer, so no replay can write it over a newer version of T-1."""
    data = Path(sandbox["BATON_DATA_DIR"])
    remember_login(
        data, Login(origin=server.origin, organization_id=ORGANIZATION, organization_slug="acme", device_id=DEVICE)
    )
    CredentialStore(sandbox).set(device_item(server.origin), "btn_dev_secret", expires_in=None)
    server.stop()
    out, err = io.StringIO(), io.StringIO()

    code = run(list(change), Context(sandbox, out=out, err=err, cwd=str(tmp_path), sleep=lambda _: None))

    assert code == 5, err.getvalue()
    assert "unreachable" in err.getvalue()
    assert not (data / "buffer").exists()
    assert OutageBuffer(data, ORGANIZATION).pending(now=time.time()) == []
