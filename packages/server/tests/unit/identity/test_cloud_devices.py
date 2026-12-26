"""A member's cloud device (contracts/hooks.md "Cloud sessions"; R38.8, D30): a cloud session started on the
member's connector token runs on the member's cloud device for its host, created at the first cloud start and
reused after, and every token bound to it, the session token the start returns included, reports with trust
``cloud_reported``.

Ben's research agent runs in Claude Code on the web; his data cleaning runs in Codex cloud."""

import dataclasses
import uuid

from baton_server.identity.application.cloud import CloudDevices
from baton_server.identity.domain.devices import Device, DeviceKind
from baton_server.identity.domain.tokens import TokenKind, generate_token, new_token
from baton_server.shared.kernel.attribution import DeviceLabel, TrustLevel
from baton_server.shared.kernel.principal import Principal, PrincipalKind, Scope, Surface
from packages.server.tests.unit.identity.test_identity_services import ANA, ORG, World
from packages.server.tests.unit.shared.clock import START

CONNECTOR_DEVICE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000c0c0c")
CONNECTOR = Principal(
    org_id=ORG,
    kind=PrincipalKind.MEMBER,
    scopes=frozenset({Scope.READ, Scope.CLAIMS}),
    trust=TrustLevel.MCP_CONNECTOR,
    surface=Surface.CLAUDE_CONNECTORS,
    member_id=ANA,
    device_id=CONNECTOR_DEVICE,
    device_label=DeviceLabel.CONNECTOR,
    token_kind=TokenKind.CONNECTOR.value,
)


def cloud_devices(world: World) -> CloudDevices:
    return CloudDevices(world.devices, world.journal, world.clock)


async def test_the_first_cloud_start_creates_the_members_cloud_device_of_its_host() -> None:
    world = World()

    acting = await cloud_devices(world).principal(CONNECTOR, host_kind="claude-code")

    (device,) = world.state.devices.values()
    assert (device.kind, device.platform, device.runner_platform, device.member_id) == (
        DeviceKind.CLOUD,
        "cloud",
        "claude-code-web",
        ANA,
    )
    assert device.name == "cloud · Claude Code on the web"
    assert (acting.device_id, acting.trust, acting.device_label) == (device.id, TrustLevel.CLOUD_REPORTED, None)
    assert (acting.member_id, acting.surface, acting.token_kind) == (ANA, Surface.CLAUDE_CONNECTORS, "connector")
    (registered,) = [e for entries in world.journal_store.entries_by_chain.values() for e in entries]
    assert (registered.type, registered.subject_id, registered.attribution.trust) == (
        "device.registered",
        str(device.id),
        TrustLevel.CLOUD_REPORTED,
    )
    assert registered.attribution.device_id == device.id


async def test_a_later_cloud_start_reuses_the_device_and_another_host_has_its_own() -> None:
    world = World()
    devices = cloud_devices(world)
    first = await devices.principal(CONNECTOR, host_kind="claude-code")

    again = await devices.principal(CONNECTOR, host_kind="claude-code")
    codex = await devices.principal(CONNECTOR, host_kind="codex")

    assert again.device_id == first.device_id
    assert codex.device_id != first.device_id
    assert codex.device_id is not None
    assert world.state.devices[codex.device_id].name == "cloud · Codex cloud"
    assert world.state.devices[codex.device_id].runner_platform == "codex-cloud"
    assert len(world.state.devices) == 2


async def test_a_session_token_on_a_cloud_device_reports_with_cloud_trust() -> None:
    world = World()
    cloud, _ = Device.register_cloud(org_id=ORG, device_id=uuid.uuid4(), member_id=ANA, host_kind="codex", now=START)
    world.state.devices[cloud.id] = cloud
    secret = generate_token(TokenKind.SESSION)
    token = new_token(
        org_id=ORG,
        token_id=uuid.uuid4(),
        secret=secret,
        scopes=frozenset({Scope.READ, Scope.CLAIMS}),
        now=START,
        subject_member_id=ANA,
        device_id=cloud.id,
        session_id=uuid.uuid4(),
    )
    world.state.tokens = {token.id: token}

    principal = await world.authenticator.authenticate_bearer(secret.plaintext, "r1")

    assert (principal.trust, principal.device_id, principal.session_id) == (
        TrustLevel.CLOUD_REPORTED,
        cloud.id,
        token.session_id,
    )


async def test_a_session_token_on_a_laptop_reports_as_its_hook() -> None:
    world = World()
    laptop = Device(org_id=ORG, id=uuid.uuid4(), kind=DeviceKind.LOCAL, name="ana-mbp", created_at=START, member_id=ANA)
    world.state.devices[laptop.id] = laptop
    secret = generate_token(TokenKind.SESSION)
    token = new_token(
        org_id=ORG,
        token_id=uuid.uuid4(),
        secret=secret,
        scopes=frozenset({Scope.READ}),
        now=START,
        subject_member_id=ANA,
        device_id=laptop.id,
        session_id=uuid.uuid4(),
    )
    world.state.tokens = {token.id: token}

    principal = await world.authenticator.authenticate_bearer(secret.plaintext, "r1")

    assert principal.trust is TrustLevel.DEVICE_HOOK
    assert dataclasses.replace(principal, trust=TrustLevel.DEVICE_HOOK) == principal
