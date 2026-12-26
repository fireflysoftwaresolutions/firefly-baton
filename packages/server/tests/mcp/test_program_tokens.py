"""AC-526 (R17.10, OQ-14, R17.3, R38.13): the token an SDK or API program supplies comes from the baton commands, run
against the running server and used at ``/mcp``.

Omar, an admin with the admin token of ``baton login --admin``, creates the service account "forge" and issues it a
token for the project of 30 days; Ana, a contributor, grants "forge" a delegation for the project of 7 days with her
device token; the forge program, with its token, obtains the delegated token, starts a session at ``/mcp`` with it and
claims ``docs/fees.md``. Each token prints once and no list shows it again; the claim is recorded for Ana through
"forge"; once Ana revokes the delegation a new delegated token of it is refused with 403; and with the API and SDK
tokens surface off, Omar's next token is refused with 403 naming the surface.
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import time
from collections.abc import Callable, Coroutine, Iterator
from pathlib import Path
from typing import Any

import keyring
import pytest
from keyring.backend import KeyringBackend

from baton_cli.cli import run
from baton_cli.context import Context
from baton_cli.hook.origin import Login, remember_login
from baton_cli.hook.secrets import admin_item
from baton_protocol.ids import decode, encode
from baton_server.identity.application.confirmations import PersonConfirmationService
from baton_server.identity.domain.tokens import TokenKind
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_confirmation_page_and_limit import console_of
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import MODERN, connected, http, path_claim, text_of

pytestmark = pytest.mark.asyncio(loop_scope="module")

ADMIN = frozenset({Scope.ADMIN, Scope.READ})
"""The scopes ``baton login --admin`` gives its one-hour token."""
SCOPES = ("--scope", "read", "--scope", "claims", "--scope", "work")


class _Kept(KeyringBackend):
    """The credential store of Omar's machine, in memory for this test: never the developer's keychain."""

    priority = 1  # pyright: ignore[reportAssignmentType]

    def __init__(self) -> None:
        super().__init__()
        self.items: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.items.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.items[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.items.pop((service, username), None)


@pytest.fixture
def kept() -> Iterator[_Kept]:
    before = keyring.get_keyring()
    store = _Kept()
    keyring.set_keyring(store)
    try:
        yield store
    finally:
        keyring.set_keyring(before)


def machine(root: Path, **variables: str) -> dict[str, str]:
    """A machine's environment for the CLI: its own home and data folder, and ``variables``."""
    (root / "home").mkdir(parents=True)
    return {"HOME": str(root / "home"), "BATON_DATA_DIR": str(root / "baton-data"), **variables}


Approver = Callable[[str], Coroutine[Any, Any, None]]


async def cli(environment: dict[str, str], *arguments: str, person: Approver | None = None) -> tuple[int, str, str]:
    """``baton …`` as a person or a program runs it, in a thread, so this loop goes on serving its calls. A write the
    device token makes only with its person's confirmation (ADR 0047) waits for it: the first time the CLI waits,
    ``person`` approves the confirmation the CLI printed, as the person does in her console, and the CLI's next read
    finds it approved and sends the write again."""
    out, err = io.StringIO(), io.StringIO()
    loop, approved = asyncio.get_running_loop(), set[str]()

    def wait(seconds: float) -> None:
        printed = re.findall(r"/confirm/(pcf_[0-9a-hjkmnp-tv-z]{26})", err.getvalue())
        if person is None or not printed or printed[-1] in approved:
            time.sleep(seconds)
            return
        approved.add(printed[-1])
        asyncio.run_coroutine_threadsafe(person(printed[-1]), loop).result(timeout=30)

    context = Context(environment, out=out, err=err, cwd=environment["HOME"], sleep=wait)
    code = await asyncio.to_thread(run, list(arguments), context)
    return code, out.getvalue(), err.getvalue()


async def switch_api_tokens(database: Any, organization: Organization, *, on: bool) -> None:
    async with database.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE organizations SET surface_api_tokens = $2, version = version + 1 WHERE id = $1",
            organization.id,
            on,
        )


async def test_an_sdk_programs_token_comes_from_the_baton_commands_and_acts_for_its_member_at_mcp(
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    baton: Any,
    kept: _Kept,
    tmp_path: Path,
) -> None:
    await switch_api_tokens(baton, organization, on=True)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE members SET display_name = 'Omar' WHERE org_id = $1 AND id = $2",
            organization.id,
            organization.member_id,
        )
    ana = await add_member(baton, organization, "Ana")
    project = encode("prj", organization.project_id)
    omar = machine(tmp_path / "omar", PYTHON_KEYRING_BACKEND="in-memory")
    remember_login(
        Path(omar["BATON_DATA_DIR"]),
        Login(
            origin=application.url,
            organization_id=encode("org", organization.id),
            organization_slug=organization.slug,
            device_id=encode("dev", organization.device_id),
        ),
    )
    item = admin_item(application.url)
    kept.set_password(item.service, item.username, await issue(organization, kind=TokenKind.ADMIN, scopes=ADMIN))
    ana_token = await issue(organization, member=ana)
    confirmations = application.bean(PersonConfirmationService)

    async def ana_approves(pcf: str) -> None:
        """Ana approves, in her console, what her device CLI asked her to confirm."""
        console = console_of(organization, ana.member_id)
        await application.in_unit(
            organization.id, ana.member_id, lambda: confirmations.approve(console, decode(pcf, "pcf"))
        )

    ana_laptop = machine(tmp_path / "ana", BATON_URL=application.url, BATON_TOKEN=ana_token)

    created = await cli(omar, "service-account", "create", "forge", "--json")
    forge = json.loads(created[1])["id"]
    issued = await cli(omar, "service-account", "token", forge, *SCOPES, "--project", project, "--days", "30")
    service_token = issued[1].strip()
    granted = await cli(
        ana_laptop,
        "delegation",
        "grant",
        forge,
        *SCOPES,
        "--project",
        project,
        "--days",
        "7",
        "--json",
        person=ana_approves,
    )
    delegation = json.loads(granted[1])["id"]
    program = machine(tmp_path / "forge", BATON_URL=application.url, BATON_TOKEN=service_token)
    obtained = await cli(program, "delegation", "token", delegation)
    delegated = obtained[1].strip()
    assert [created[0], issued[0], granted[0], obtained[0]] == [0, 0, 0, 0], (created, issued, granted, obtained)
    assert delegated.startswith("btn_del_"), obtained
    async with connected(application.url, delegated, MODERN) as client:
        opened = await client.call_tool("baton_session", {})
        session = (opened.structured_content or {})["session"]["id"]
        claimed = await client.call_tool(
            "baton_claim", {**path_claim(organization, "docs/fees.md"), "session": session}
        )
    everyones = await cli(omar, "token", "ls", "--admin", "--json")
    hers = await cli(ana_laptop, "token", "ls")
    delegations = await cli(ana_laptop, "delegation", "ls", "--json")
    journal_reader = await issue(organization, member=ana, scopes=frozenset({Scope.READ, Scope.JOURNAL_READ}))
    async with http(journal_reader) as reader:
        entries = (
            await reader.get(
                f"{application.url}/v1/journal/entries", params={"project": project, "type": "claim.granted"}
            )
        ).json()["items"]
    revoked = await cli(ana_laptop, "delegation", "revoke", delegation, person=ana_approves)
    after_revocation = await cli(program, "delegation", "token", delegation, "--json")
    await switch_api_tokens(baton, organization, on=False)
    surface_off = await cli(omar, "service-account", "token", forge, *SCOPES, "--days", "30", "--json")

    secrets = (service_token, delegated)
    assert [issued[1], obtained[1]] == [f"{service_token}\n", f"{delegated}\n"]
    assert not any(secret in issued[2] + obtained[2] for secret in secrets)
    for listing in (everyones, hers, delegations):
        assert listing[0] == 0, listing
        assert not any(secret in listing[1] for secret in secrets), listing[1]
    (delegated_id,) = re.findall(r"tok_[0-9a-hjkmnp-tv-z]{26}", obtained[2])
    (row,) = [re.split(r" {2,}", line) for line in hers[1].splitlines() if line.startswith(delegated_id)]
    assert row[1:3] == ["delegated", "claims, read, work"]
    assert not claimed.is_error, text_of(claimed)
    claim = (claimed.structured_content or {})["claim"]
    assert claim["holder"]["member"]["id"] == encode("mbr", ana.member_id)
    assert (claim["holder"]["session"]["id"], claim["holder"].get("device")) == (session, None)
    (recorded,) = [entry for entry in entries if entry["subject"]["id"] == claim["id"]]
    by = recorded["attribution"]
    assert (by["member"]["id"], by["on_behalf_of"]["id"]) == (encode("mbr", ana.member_id),) * 2
    assert (by["service_account"]["id"], by["service_account"]["name"]) == (forge, "forge")
    assert revoked[0] == 0, revoked
    assert after_revocation[0] == 2
    assert (json.loads(after_revocation[1])["status"], after_revocation[2]) == (
        403,
        "baton: Forbidden: The delegation ended.\n",
    )
    refused = json.loads(surface_off[1])
    assert (surface_off[0], refused["status"], refused["type"].rsplit("/", 1)[1]) == (2, 403, "surface-disabled")
    assert refused["detail"].startswith("API and SDK tokens are turned off")
