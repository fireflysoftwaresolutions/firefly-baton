"""AC-77 (R17.3): baton keeps a token only as its hash, so no column of the database holds a token's secret."""

from __future__ import annotations

from pathlib import Path

import pytest

from e2e.harness.api import Api
from e2e.harness.postgres import BatonDatabase
from e2e.harness.waiting import eventually
from e2e.harness.world import REVOCATION_SECONDS, Acme, Device

DEVICES = 10
SESSIONS_PER_DEVICE = 3

# Every text, JSON, array or bytea column of every table outside the catalogs whose value holds the secret, as text or
# as the hex of its bytes. The statement each column gets is built by the server (format with %I and %L).
COLUMNS_HOLDING = """
SELECT c.table_schema || '.' || c.table_name || '.' || c.column_name AS found
FROM information_schema.columns c
JOIN information_schema.tables t ON t.table_schema = c.table_schema AND t.table_name = c.table_name
WHERE t.table_type = 'BASE TABLE'
  AND c.table_schema NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
  AND c.data_type IN ('text', 'character varying', 'character', 'json', 'jsonb', 'bytea', 'ARRAY')
  AND query_to_xml(
        format(
          'SELECT 1 AS hit FROM %I.%I WHERE %I::text LIKE %L OR %I::text LIKE %L LIMIT 1',
          c.table_schema, c.table_name,
          c.column_name, '%' || $1 || '%',
          c.column_name, '%' || encode(convert_to($1, 'UTF8'), 'hex') || '%'
        ),
        false, true, ''
      )::text LIKE '%<hit>%'
"""


def secret_of(token: str) -> str:
    """The random part of a token (btn_<kind>_<secret>_<check>): what a copy kept anywhere would have to hold."""
    return token.split("_")[2]


@pytest.mark.criteria("AC-77")
def test_no_column_of_the_database_holds_a_device_or_session_tokens_secret(
    acme: Acme, baton_database: BatonDatabase, tmp_path: Path
) -> None:
    """AC-77: 10 device tokens and 30 session tokens issued, then every column of the database searched for each
    token's secret and its first and last 16 characters, as text and as hex: none is found, while the same search
    finds a value baton does keep."""
    devices: list[Device] = []
    try:
        for number in range(DEVICES):
            owner = ("ana", "ben")[number % 2]
            devices.append(acme.device(owner, f"{owner}-vault-{number}", platform="linux", root=tmp_path / str(number)))
        tokens = [device.login.token for device in devices]
        for device in devices:
            api = device.api(acme.server_url)
            for number in range(SESSIONS_PER_DEVICE):
                body = {"host_kind": "codex", "host_session_id": f"{device.name}-{number}", "hooks": "active"}
                tokens.append(str(api.call("startSession", body=body).expect(201).json()["session_token"]["token"]))
        assert len(set(tokens)) == DEVICES * (1 + SESSIONS_PER_DEVICE)

        # The whole secret, and its first and last 16 characters: a stored slice of it would give it away too.
        pieces = {
            piece for token in tokens for piece in (secret_of(token), secret_of(token)[:16], secret_of(token)[-16:])
        }
        found = {piece[:8]: baton_database.fetch(COLUMNS_HOLDING, piece) for piece in pieces}

        assert {prefix: rows for prefix, rows in found.items() if rows} == {}
        # The search itself finds what is stored: the last device's name is kept in its row.
        assert baton_database.fetch(COLUMNS_HOLDING, devices[-1].name) != []
    finally:
        for device in devices:
            revoke_device(acme, device)


def revoke_device(acme: Acme, device: Device) -> None:
    """The owner revokes the device: its sessions end and the shared world keeps none of them (R17.4)."""
    owner = device.owner.api
    owner.call("revokeDevice", path={"deviceId": device.login.device_id}, body={"reason": "end of the scenario"})
    gone = Api(acme.server_url, token=device.login.token)
    eventually(
        lambda: True if gone.call("getMe").status == 401 else None,
        timeout=REVOCATION_SECONDS,
        what=f"the token of {device.name} to fail",
    )
